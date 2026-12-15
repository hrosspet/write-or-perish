"""PDF import: /api/import/analyze + /api/import/confirm, the extraction
child process and its clean-up heuristics, and the old-.doc message.

PDFs are built in the tests with pypdf's writer (a Helvetica text layer
per page), so no fixture files are needed. Encryption is ON (KMS faked)
to check that imported text, own entries and a saved Reference alike,
is encrypted at rest.
"""

import io
import os
import sys
import zipfile
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")

sys.modules.setdefault("celery", MagicMock())
sys.modules.setdefault("celery.utils", MagicMock())
sys.modules.setdefault("celery.utils.log", MagicMock())
sys.modules.setdefault("celery.result", MagicMock())
sys.modules.setdefault("ffmpeg", MagicMock())

import pytest  # noqa: E402
from flask import Flask  # noqa: E402
from pypdf import PdfWriter  # noqa: E402
from pypdf.generic import (  # noqa: E402
    DecodedStreamObject, DictionaryObject, NameObject,
)

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login          # noqa: E402
from backend.extensions import db as _db         # noqa: E402
from backend.models import ExternalItem, Node, User  # noqa: E402
import backend.models as _real_backend_models    # noqa: E402
from backend.utils import encryption, pdf_import  # noqa: E402
from backend.utils import pdf_extract_worker as worker  # noqa: E402


def _make_app():
    from flask_login import LoginManager

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    _db.init_app(app)
    login_manager = LoginManager(app)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    from backend.routes.import_data import import_bp
    from backend.routes.external import external_bp
    from backend.routes.search import search_bp
    app.register_blueprint(import_bp, url_prefix="/api")
    app.register_blueprint(external_bp, url_prefix="/api/external")
    app.register_blueprint(search_bp, url_prefix="/api")
    return app


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_DISABLED", "false")
    monkeypatch.setenv("GCP_KMS_KEY_NAME",
                       "projects/t/locations/l/keyRings/r/cryptoKeys/k")
    monkeypatch.setattr(encryption, "_wrap_dek", lambda dek: b"wrapped:" + dek)
    monkeypatch.setattr(encryption, "_unwrap_dek",
                        lambda w: w[len(b"wrapped:"):])
    _affected = lambda k: (  # noqa: E731
        k == "flask_login"
        or k.startswith("backend.routes")
        or k == "backend.models"
    )
    saved = {k: sys.modules[k] for k in list(sys.modules) if _affected(k)}
    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    for _k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[_k]

    app = _make_app()
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()

    for k in [k for k in list(sys.modules) if _affected(k)]:
        if k not in saved:
            del sys.modules[k]
    for k, mod in saved.items():
        sys.modules[k] = mod


@pytest.fixture
def client(app):
    u = User(username="alice", approved=True, plan="alpha")
    _db.session.add(u)
    _db.session.flush()
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["_user_id"] = str(u.id)
        sess["_fresh"] = True
    return c


# --- PDF fixtures ------------------------------------------------------------

def _pdf(pages, outline=None, meta=None, password=None):
    """PDF bytes with one text line per list item on each page.

    outline: [(title, page_index, [(child_title, page_index), ...])].
    password: encrypt with this user password ("" = opens without one).
    """
    w = PdfWriter()
    font = w._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    }))
    for lines in pages:
        page = w.add_blank_page(width=612, height=792)
        ops = ["BT", "/F1 10 Tf", "13 TL", "60 750 Td"]
        for line in lines:
            esc = (line.replace("\\", "\\\\").replace("(", "\\(")
                   .replace(")", "\\)"))
            ops.append(f"({esc}) Tj T*")
        ops.append("ET")
        stream = DecodedStreamObject()
        stream.set_data("\n".join(ops).encode("latin-1"))
        page[NameObject("/Contents")] = w._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
    for title, page_index, children in outline or []:
        parent = w.add_outline_item(title, page_index)
        for child_title, child_page in children or []:
            w.add_outline_item(child_title, child_page, parent=parent)
    if meta:
        w.add_metadata(meta)
    if password is not None:
        w.encrypt(user_password=password, owner_password="owner-pw",
                  algorithm="AES-128")
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


# A full body line (~70 characters) and a short line that ends a paragraph.
FULL = "the quick brown fox jumps over the lazy dog and keeps on running far"


def _body(word, n=4):
    return [f"{word} {FULL}"] * n + [f"{word} ends here."]


META = {"/Title": "A Study of Things", "/Author": "Jane Doe",
        "/CreationDate": "D:20200102030405Z",
        "/ModDate": "D:20210304050607Z"}


def _paper():
    pages = [
        ["A Study of Things", "Introduction"] + _body("intro"),
        ["intro continued here."] + ["Method"] + _body("method"),
        ["Results"] + _body("results"),
    ]
    outline = [("Introduction", 0, []), ("Method", 1, []),
               ("Results", 2, [])]
    return _pdf(pages, outline=outline, meta=META)


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def _analyze(client, name, data):
    return client.post("/api/import/analyze",
                       data={"zip_file": (io.BytesIO(data), name)},
                       content_type="multipart/form-data")


def _confirm(client, files, **kw):
    body = {"files": files, "import_type": "single_thread",
            "privacy_level": "private", "ai_usage": "none", **kw}
    return client.post("/api/import/confirm", json=body)


# --- Analyze + confirm: own writing ------------------------------------------

def test_outline_becomes_chapters(client):
    r = _analyze(client, "Paper.pdf", _paper())
    assert r.status_code == 200, r.get_json()
    f = r.get_json()["files"][0]
    assert f["source_format"] == "pdf"
    assert f["pages"] == 3 and f["chapters"] == 3
    assert f["modified_at"] == "2021-03-04T05:06:07"
    content = f["content"]
    assert content.startswith("A Study of Things\n\n## Introduction\n\n")
    # The chapter starts at its heading line, mid-page: the line before
    # it stays with the previous chapter; the heading line is not repeated.
    intro = content.split("## Method")[0]
    assert "intro continued here." in intro
    assert content.count("Method") == 1
    assert "## Results" in content

    r = _confirm(client, [f], whose_writing="mine")
    assert r.status_code == 201
    nodes = Node.query.order_by(Node.id).all()
    assert len(nodes) == 4  # title page text (with the file name) + 3
    assert nodes[0].get_content().startswith("# Paper\n\nA Study of Things")
    assert nodes[1].get_content().startswith("## Introduction")
    assert nodes[2].get_content().startswith("## Method\n\nmethod the quick")
    assert nodes[3].get_content().startswith("## Results")
    for a, b in zip(nodes, nodes[1:]):
        assert b.parent_id == a.id
    assert all(n.origin == "pdf" for n in nodes)
    assert all(n.user_id == n.human_owner_id for n in nodes)
    assert nodes[1].created_at.year == 2021
    assert ExternalItem.query.count() == 0


def test_own_entries_encrypted_at_rest(client):
    f = _analyze(client, "Paper.pdf", _paper()).get_json()["files"][0]
    _confirm(client, [f], whose_writing="mine")
    raw = _db.session.execute(
        _db.text("SELECT content FROM node")).scalars().all()
    assert raw and all(
        x.startswith(encryption.ENCRYPTED_PREFIX_V2) for x in raw)
    assert all("quick brown" not in x for x in raw)


def test_single_top_level_entry_uses_its_children(client):
    pages = [["Intro"] + _body("a"), ["Body"] + _body("b")]
    outline = [("The Whole Book", 0, [("Intro", 0), ("Body", 1)])]
    f = _analyze(client, "Book.pdf",
                 _pdf(pages, outline=outline)).get_json()["files"][0]
    assert f["chapters"] == 2
    assert f["content"].startswith("## Intro\n\n")
    assert "## Body" in f["content"]


def test_no_outline_is_one_entry(client):
    pages = [_body("one"), _body("two")]
    f = _analyze(client, "Notes.pdf", _pdf(pages)).get_json()["files"][0]
    assert f["chapters"] == 0
    assert "#" not in f["content"]
    _confirm(client, [f], whose_writing="mine")
    nodes = Node.query.all()
    assert len(nodes) == 1
    assert nodes[0].get_content().startswith(
        "# Notes\n\none the quick brown fox")


def test_no_outline_long_text_splits_by_size(client):
    pages = [[f"{FULL} {i}" for i in range(40)] for _ in range(45)]
    f = _analyze(client, "Long.pdf", _pdf(pages)).get_json()["files"][0]
    assert len(f["content"]) > 100_000
    _confirm(client, [f], whose_writing="mine")
    nodes = Node.query.order_by(Node.id).all()
    assert len(nodes) >= 2
    for a, b in zip(nodes, nodes[1:]):
        assert b.parent_id == a.id


def test_one_outline_entry_is_not_used(client):
    pages = [["Only"] + _body("a"), _body("b")]
    f = _analyze(client, "One.pdf", _pdf(
        pages, outline=[("Only", 0, [])])).get_json()["files"][0]
    assert f["chapters"] == 0
    assert "## " not in f["content"]


def test_missing_dates_fall_back(client):
    f = _analyze(client, "x.pdf", _pdf([_body("a")])).get_json()["files"][0]
    assert f["modified_at"][:4] >= "2026"
    assert f["reference"]["date"] is None
    meta = {"/CreationDate": "D:20190101000000Z"}
    f = _analyze(client, "x.pdf",
                 _pdf([_body("a")], meta=meta)).get_json()["files"][0]
    assert f["modified_at"] == "2019-01-01T00:00:00"


# --- Clean-up ------------------------------------------------------------------

def test_headers_footers_and_page_numbers_removed(client):
    pages = [["Journal of Things, Vol. 3"] + _body(f"p{i}")
             + ["Draft, do not cite", str(i + 1)] for i in range(4)]
    f = _analyze(client, "j.pdf", _pdf(pages)).get_json()["files"][0]
    c = f["content"]
    assert "Journal of Things" not in c
    assert "Draft, do not cite" not in c
    for n in "1234":
        assert f"\n\n{n}\n\n" not in f"\n\n{c}\n\n"
    assert "p0 the quick" in c and "p3 ends here." in c


def test_strip_page_furniture_variants():
    words = ["alpha", "beta", "gamma", "delta", "epsilon"]
    pages = [
        ["Running Title 1", f"{w} one", f"{w} two", f"Page {i} of 5"]
        for i, w in enumerate(words, 1)
    ]
    out = worker.strip_page_furniture(pages)
    assert out == [[f"{w} one", f"{w} two"] for w in words]
    # Lone numbers that don't follow the page sequence stay, and so does
    # everything in a short document (below the page minimum)
    kept = [["- 4 -", "text", "iv"], ["12", "text 12", "keep me"]]
    assert worker.strip_page_furniture(kept) == kept
    out = worker.strip_page_furniture([["Same", "a"], ["Same", "b"]])
    assert out == [["Same", "a"], ["Same", "b"]]


def test_page_numbers_go_only_when_they_follow_the_pages():
    # Pages 0-5 numbered "- 3 -" ... "- 8 -" at the bottom, roman "iii"
    # style on top elsewhere; a program's output "42" and a diagram label
    # "x" and "0" at page edges are content and stay.
    pages = [[f"body {w} one", f"body {w} two", f"- {i + 3} -"]
             for i, w in enumerate("abcdef")]
    pages[2] = ["0", "body c one", ">>> int(speed)", "42", "- 5 -"]
    pages[4] = ["x", "body e one", "body e two", "- 7 -"]
    out = worker.strip_page_furniture(pages)
    assert all(not any(line.startswith("- ") for line in p) for p in out)
    assert out[2] == ["0", "body c one", ">>> int(speed)", "42"]
    assert out[4] == ["x", "body e one", "body e two"]
    assert worker.page_number_value("Page 12 of 30") == 12
    assert worker.page_number_value("xiv") == 14
    assert worker.page_number_value("- 9 -") == 9
    assert worker.page_number_value("42 apples") is None
    # Roman numbers in the front matter, arabic in the body: each run is
    # its own sequence
    pages = ([[f"pre {w}", f"text {w}", r]
              for w, r in zip("abc", ["i", "ii", "iii"])]
             + [[f"main {w}", f"text {w}", str(n)]
                for n, w in enumerate("defghij", 1)])
    out = worker.strip_page_furniture(pages)
    # 1..7 follow the pages and go; i..iii are 3 pages of 10 and stay
    assert [p[-1] for p in out[3:]] == [f"text {w}" for w in "defghij"]
    assert [p[-1] for p in out[:3]] == ["i", "ii", "iii"]


def test_dehyphenation_and_reflow():
    lines = [
        "In this paper we describe, at some length, a worked exam-",
        "ple of reflowing the lines that were broken up by the PDF",
        "into one paragraph of running text again, as it was written.",
        "Short last line.",
        "",
        "A well-known word keeps its hyphen, a word broken over in-",
        "to the next line is joined, and a hyphen before a Capital-",
        "Letter is kept as it was in the line, since it is a name.",
        "• a bullet starts a new paragraph",
        "#hashtag line",
    ]
    out = worker.reflow(lines, worker.median_line_length(lines))
    paragraphs = out.split("\n\n")
    assert paragraphs[0] == (
        "In this paper we describe, at some length, a worked example of "
        "reflowing the lines that were broken up by the PDF into one "
        "paragraph of running text again, as it was written. Short last "
        "line.")
    assert "A well-known word keeps its hyphen" in paragraphs[1]
    assert "broken over into the next line" in paragraphs[1]
    assert "Capital-Letter" in paragraphs[1]
    assert paragraphs[2] == "- a bullet starts a new paragraph"
    assert paragraphs[3] == "\\#hashtag line"


def test_dehyphenation_across_pages(client):
    pages = [[FULL] * 3 + ["and this long sentence is cut right across the page bre-"],
             ["ak and goes on to its end here."]]
    f = _analyze(client, "h.pdf", _pdf(pages)).get_json()["files"][0]
    assert "page break and goes on" in f["content"]


def test_outline_chapters_rules():
    class E:
        def __init__(self, title, page):
            self.title, self.page = title, page

    page_of = lambda e: e.page  # noqa: E731
    assert worker.outline_chapters(
        [E("A", 0), E("B", 2)], page_of, 3) == [(0, "A"), (2, "B")]
    # all on one page, a single entry, or pages out of range: not usable
    assert worker.outline_chapters([E("A", 0), E("B", 0)], page_of, 3) == []
    assert worker.outline_chapters([E("A", 0)], page_of, 3) == []
    assert worker.outline_chapters([E("A", 0), E("B", 9)], page_of, 3) == []
    # sorted by page, nested children of a multi-entry top level ignored
    assert worker.outline_chapters(
        [E("B", 2), [E("B1", 2)], E("A", 0)], page_of, 3) == [
            (0, "A"), (2, "B")]


# --- Errors and limits ---------------------------------------------------------

def test_scanned_pdf_message(client):
    r = _analyze(client, "scan.pdf", _pdf([[], [], ["7"]]))
    assert r.status_code == 400
    assert r.get_json()["error"] == pdf_import.MSG_SCANNED


def test_encrypted_with_empty_password_opens(client):
    r = _analyze(client, "restricted.pdf",
                 _pdf([_body("secret")], password=""))
    assert r.status_code == 200
    assert "secret the quick" in r.get_json()["files"][0]["content"]


def test_encrypted_with_password_message(client):
    r = _analyze(client, "locked.pdf", _pdf([_body("secret")], password="pw"))
    assert r.status_code == 400
    assert r.get_json()["error"] == pdf_import.MSG_PASSWORD


def test_damaged_pdf_message(client):
    r = _analyze(client, "broken.pdf", b"%PDF-1.4\nnot really a pdf")
    assert r.status_code == 400
    assert r.get_json()["error"] == pdf_import.MSG_DAMAGED


def test_page_cap(client, monkeypatch):
    monkeypatch.setattr(pdf_import, "PDF_MAX_PAGES", 2)
    r = _analyze(client, "big.pdf", _pdf([_body("a")] * 3))
    assert r.status_code == 400
    assert r.get_json()["error"] == (
        "This PDF has 3 pages; Loore imports PDFs of up to 2 pages. Split "
        "it into smaller PDFs and upload them one by one.")


def test_text_cap(client, monkeypatch):
    monkeypatch.setattr(pdf_import, "PDF_MAX_TEXT_CHARS", 100)
    r = _analyze(client, "big.pdf", _pdf([_body("a")]))
    assert r.status_code == 400
    assert r.get_json()["error"].startswith(
        "This PDF has more text than Loore imports at once")


def _script(tmp_path, body):
    path = tmp_path / "worker.py"
    path.write_text(body)
    return str(path)


def test_wall_clock_timeout(client, monkeypatch, tmp_path):
    monkeypatch.setattr(pdf_import, "WORKER_PATH", _script(
        tmp_path, "import time\ntime.sleep(30)\n"))
    monkeypatch.setattr(pdf_import, "PDF_WALL_SECONDS", 0.5)
    r = _analyze(client, "slow.pdf", _pdf([_body("a")]))
    assert r.status_code == 400
    assert r.get_json()["error"] == pdf_import.MSG_TOO_SLOW


def test_cpu_limit(client, monkeypatch, tmp_path):
    # The real worker's set_limits on a child that never stops computing
    src = os.path.abspath(worker.__file__)
    monkeypatch.setattr(pdf_import, "WORKER_PATH", _script(tmp_path, (
        "import runpy, sys\n"
        f"w = runpy.run_path({src!r})\n"
        "w['set_limits'](int(sys.argv[2]), int(sys.argv[3]))\n"
        "while True:\n    pass\n")))
    monkeypatch.setattr(pdf_import, "PDF_CPU_SECONDS", 1)
    r = _analyze(client, "spin.pdf", _pdf([_body("a")]))
    assert r.status_code == 400
    assert r.get_json()["error"] == pdf_import.MSG_TOO_SLOW


@pytest.mark.skipif(not sys.platform.startswith("linux"),
                    reason="only Linux enforces RLIMIT_AS")
def test_memory_limit(client, monkeypatch):
    monkeypatch.setattr(pdf_import, "PDF_MEMORY_BYTES", 32 * 1024 * 1024)
    r = _analyze(client, "a.pdf", _pdf([_body("a")]))
    assert r.status_code == 400
    assert r.get_json()["error"] == pdf_import.MSG_TOO_BIG


_MEMORY = {"error": "memory", "type": "ImportError"}
_UNREADABLE = {"error": "unreadable", "type": "ImportError"}


@pytest.mark.parametrize("exc, expected", [
    (MemoryError(), {"error": "memory", "type": "MemoryError"}),
    # Past the address-space limit a module can fail to load before any
    # allocation raises MemoryError. The messages seen in Linux containers:
    (ImportError("/usr/local/lib/python3.12/lib-dynload/unicodedata.cpython-"
                 "312-aarch64-linux-gnu.so: failed to map segment from shared "
                 "object"), _MEMORY),
    (ImportError("/usr/local/lib/python3.9/lib-dynload/_contextvars.cpython-"
                 "39-aarch64-linux-gnu.so: failed to map segment from shared "
                 "object"), _MEMORY),
    # ... and the same with the errno text the loader may add.
    (ImportError("/x/_struct.so: failed to map segment from shared object: "
                 "Cannot allocate memory"), _MEMORY),
    # A broken install is not the file's size: unreadable, as before.
    (ImportError("libfoo.so.1: cannot open shared object file: No such file "
                 "or directory"), _UNREADABLE),
    (ImportError("cannot import name 'PdfReader' from 'pypdf'"), _UNREADABLE),
    (ImportError("libgomp.so.1: cannot allocate memory in static TLS block"),
     _UNREADABLE),
    (ModuleNotFoundError("No module named 'pypdf'"),
     {"error": "unreadable", "type": "ModuleNotFoundError"}),
])
def test_worker_reports_the_memory_limit(monkeypatch, capsysbinary, exc,
                                         expected):
    """The worker's own classification, on every platform: the Linux-only
    test_memory_limit reaches it through whichever error the limit raises
    first on that build."""
    import json
    import logging

    def extract(*_):
        raise exc
    monkeypatch.setattr(worker, "set_limits", lambda *_: None)
    monkeypatch.setattr(worker, "extract", extract)
    was_disabled = logging.root.manager.disable
    try:
        assert worker.main(["w", "a.pdf", "1", "1", "1", "1"]) == 0
    finally:
        logging.disable(was_disabled)  # main() silences logging, as a child
    assert json.loads(capsysbinary.readouterr().out) == expected


@pytest.mark.parametrize("output, message, logged_line", [
    ('{"error": "memory", "type": "ImportError"}', "MSG_TOO_BIG",
     "PDF extraction reached the memory limit: ImportError"),
    ('{"error": "unreadable", "type": "ImportError"}', "MSG_DAMAGED",
     "PDF extraction failed: ImportError"),
])
def test_import_failures_are_logged_with_their_type(
        client, monkeypatch, tmp_path, caplog, output, message, logged_line):
    """Both outcomes of an ImportError in the worker reach the log at
    WARNING, with the type only: never the file's name or content."""
    import logging
    monkeypatch.setattr(pdf_import, "WORKER_PATH", _script(
        tmp_path, f"import sys\nsys.stdout.write({output!r})\n"))
    with caplog.at_level(logging.WARNING, logger=pdf_import.logger.name):
        r = _analyze(client, "Private Name.pdf", _pdf([_body("secret")]))
    assert r.status_code == 400
    assert r.get_json()["error"] == getattr(pdf_import, message)
    lines = [rec.getMessage() for rec in caplog.records
             if rec.name == pdf_import.logger.name
             and rec.levelno == logging.WARNING]
    assert lines == [logged_line]


def test_worker_failure_logs_type_only(client, monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(pdf_import, "WORKER_PATH", _script(tmp_path, (
        "import sys\n"
        "sys.stdout.write('{\"error\": \"unreadable\", "
        "\"type\": \"secret words here\"}')\n")))
    r = _analyze(client, "Private Name.pdf", _pdf([_body("a")]))
    assert r.status_code == 400
    assert r.get_json()["error"] == pdf_import.MSG_DAMAGED
    logged = " ".join(rec.getMessage() for rec in caplog.records)
    assert "secret" not in logged and "Private Name" not in logged
    assert "unknown" in logged


def test_unexpected_error_is_json_500(client, monkeypatch, caplog):
    def boom(_):
        raise KeyError("Private Name.pdf")
    monkeypatch.setattr(pdf_import, "_run_worker", boom)
    r = _analyze(client, "Private Name.pdf", _pdf([_body("a")]))
    assert r.status_code == 500
    assert r.get_json()["error"] == pdf_import.PDF_UNEXPECTED_ERROR
    logged = " ".join(rec.getMessage() for rec in caplog.records)
    assert "Private Name" not in logged and "KeyError" in logged


# --- Whose writing ---------------------------------------------------------------

def test_confirm_requires_whose_writing(client):
    f = _analyze(client, "Paper.pdf", _paper()).get_json()["files"][0]
    for whose in (None, "", "maybe"):
        r = _confirm(client, [f], whose_writing=whose)
        assert r.status_code == 400
    assert Node.query.count() == 0 and ExternalItem.query.count() == 0


def test_someone_elses_writing_saved_as_reference(client):
    # With "External references" off (the column's default): the PDF
    # upload, which the PDF part of References' "Save a reference" dialog
    # makes, saves a reference whatever the switch says.
    assert User.query.one().external_content_enabled is False
    f = _analyze(client, "2101.00001v2.pdf", _paper()).get_json()["files"][0]
    assert f["reference"] == {
        "title": "A Study of Things", "author": "Jane Doe",
        "date": "2020-01-02T03:04:05", "truncated": False,
        # one entry's worth less the title and author kept with the text
        "char_cap": 100_000 - len("# A Study of Things\n\n*By Jane Doe*\n\n"),
    }
    r = _confirm(client, [f], whose_writing="someone_else")
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["saved_as"] == "reference" and body["created"] == 1
    assert Node.query.count() == 0
    items = ExternalItem.query.all()
    assert len(items) == 1
    item = items[0]
    assert body["reference_id"] == item.id
    assert item.source == "document"
    assert item.posted_at.isoformat() == "2020-01-02T03:04:05"
    assert item.url is None and item.public_source is False
    # Title and author are inside the encrypted text, not in columns
    assert item.title is None and item.author_handle is None
    row = _db.session.execute(_db.text(
        "SELECT title, author_handle, content, external_id "
        "FROM external_item")).one()
    assert row.title is None and row.author_handle is None
    assert row.content.startswith(encryption.ENCRYPTED_PREFIX_V2)
    for secret in ("quick brown", "A Study of Things", "Jane Doe"):
        assert secret not in row.content
    assert item.get_content() == (
        "# A Study of Things\n\n*By Jane Doe*\n\n" + f["content"])
    assert "## Method" in item.get_content()

    # Saving the same PDF again is a no-op
    r = _confirm(client, [f], whose_writing="someone_else")
    assert r.status_code == 200
    assert r.get_json()["skipped"] == 1
    assert ExternalItem.query.count() == 1


def test_reference_dedup_key_is_keyed_per_user(client):
    import hashlib
    import hmac
    f = _analyze(client, "p.pdf", _paper()).get_json()["files"][0]
    _confirm(client, [f], whose_writing="someone_else")
    item = ExternalItem.query.one()
    text = f["content"].strip()
    assert item.external_id != hashlib.sha256(text.encode()).hexdigest()

    def key(user_id):
        msg = f"pdf-reference\x00{user_id}\x00{text}".encode()
        return hmac.new(b"test-secret", msg, hashlib.sha256).hexdigest()

    assert item.external_id == key(item.user_id)
    assert len(item.external_id) == 64
    assert key(item.user_id + 1) != item.external_id


def test_reference_shows_title_and_author_from_its_text(client):
    f = _analyze(client, "p.pdf", _paper()).get_json()["files"][0]
    item_id = _confirm(client, [f], whose_writing="someone_else") \
        .get_json()["reference_id"]

    listed = client.get("/api/external/items").get_json()["items"][0]
    assert listed["title"] == "A Study of Things"
    assert listed["author_handle"] == "Jane Doe"
    assert listed["preview"].startswith("A Study of Things\n\n## Introduction")
    page = client.get(f"/api/external/items/{item_id}").get_json()
    assert page["title"] == "A Study of Things"
    assert page["content"] == f["content"]

    # Keyword search is the admins' tool.
    User.query.filter_by(username="alice").one().is_admin = True
    _db.session.commit()
    found = client.get("/api/search?scope=external&q=method").get_json()
    assert found["results"][0]["title"] == "A Study of Things"
    assert found["results"][0]["author_handle"] == "Jane Doe"

    from backend.utils.quotes import get_ext_quote_data
    item = ExternalItem.query.get(item_id)
    quote = get_ext_quote_data([item_id], item.user_id)[item_id]
    assert quote["title"] == "A Study of Things"
    assert quote["author_handle"] == "Jane Doe"
    assert quote["content"] == f["content"]

    # An edit of the title or the text keeps both inside the text
    r = client.put(f"/api/external/items/{item_id}",
                   json={"title": "Renamed", "content": "New body."})
    assert r.status_code == 200
    assert r.get_json()["title"] == "Renamed"
    assert r.get_json()["content"] == "New body."
    item = ExternalItem.query.get(item_id)
    assert item.title is None and item.author_handle is None
    assert item.get_content() == "# Renamed\n\n*By Jane Doe*\n\nNew body."


def test_document_reference_header_round_trip():
    from backend.utils import document_reference as dr
    text = dr.compose("A *Title*\nsplit", "Ann *Lee*", "Body\n\nmore")
    assert text == "# A *Title* split\n\n*By Ann Lee*\n\nBody\n\nmore"
    assert dr.split(text) == ("A *Title* split", "Ann Lee", "Body\n\nmore")
    assert dr.split(dr.compose("T", None, "*By nobody* body")) == (
        "T", None, "*By nobody* body")
    assert dr.split("plain text") == (None, None, "plain text")
    # Without a title the byline stays
    assert dr.compose("", "Ann", "b") == "*By Ann*\n\nb"
    assert dr.split("*By Ann*\n\nb") == (None, "Ann", "b")
    assert dr.body_room("T", "Ann", 100) == 100 - len("# T\n\n*By Ann*\n\n")
    assert dr.body_room("", "", 100) == 100


def test_clearing_a_reference_title_keeps_its_author(client):
    f = _analyze(client, "p.pdf", _paper()).get_json()["files"][0]
    item_id = _confirm(client, [f], whose_writing="someone_else") \
        .get_json()["reference_id"]
    r = client.put(f"/api/external/items/{item_id}", json={"title": ""})
    assert r.status_code == 200
    assert r.get_json()["title"] is None
    assert r.get_json()["author_handle"] == "Jane Doe"
    r = client.put(f"/api/external/items/{item_id}", json={"title": "Back"})
    assert r.get_json()["author_handle"] == "Jane Doe"
    assert ExternalItem.query.get(item_id).get_content().startswith(
        "# Back\n\n*By Jane Doe*\n\nA Study of Things")


def test_confirm_note_and_save_use_the_same_cap(client):
    # 99,800 characters with a 300-character title and a 100-character
    # author: over the room the header leaves, under the bare 100k.
    from backend.routes.import_data import _pdf_file_entry
    pdf = {"markdown": "word " * 19_960, "pages": 1, "chapters": 0,
           "title": "T" * 300, "author": "A" * 100,
           "created": None, "modified": None}
    entry = _pdf_file_entry("Long.pdf", pdf)
    assert entry["reference"]["truncated"] is True
    assert entry["reference"]["char_cap"] < 99_800
    r = _confirm(client, [entry], whose_writing="someone_else")
    assert r.get_json()["truncated"] is True
    assert len(ExternalItem.query.one().get_content()) <= 100_000
    pdf["markdown"] = "word " * 1_000
    assert _pdf_file_entry("Short.pdf", pdf)["reference"]["truncated"] is False


# --- Size of the result ---------------------------------------------------------

def _outline_pdf(n, title="中" * 200):
    """2 text pages and n top-level bookmarks sharing one title object,
    built by hand (fast for large n)."""
    text = (b"BT /F1 10 Tf 72 700 Td (This is a page with enough plain "
            b"text to pass the scanned check.) Tj ET")
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R /Outlines 8 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        5: b"<< /Length %d >>\nstream\n" % len(text) + text + b"\nendstream",
        7: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        8: b"<< /Type /Outlines /First 10 0 R /Last %d 0 R /Count %d >>"
           % (9 + n, n),
        9: b"<FEFF" + title.encode("utf-16-be").hex().upper().encode() + b">",
    }
    objs[6] = objs[5]
    for num, content in ((3, 5), (4, 6)):
        objs[num] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                     b"/Contents %d 0 R /Resources << /Font << /F1 7 0 R >> "
                     b">> >>" % content)
    for i in range(n):
        num = 10 + i
        links = (b" /Prev %d 0 R" % (num - 1) if i else b"") + (
            b" /Next %d 0 R" % (num + 1) if i < n - 1 else b"")
        objs[num] = (b"<< /Title 9 0 R /Parent 8 0 R /Dest [%d 0 R /Fit]%s >>"
                     % (3 + i % 2, links))
    buf = bytearray(b"%PDF-1.7\n")
    offsets = {}
    for num in range(1, max(objs) + 1):
        offsets[num] = len(buf)
        buf += b"%d 0 obj\n" % num + objs[num] + b"\nendobj\n"
    xref = len(buf)
    buf += b"xref\n0 %d\n0000000000 65535 f \n" % (max(objs) + 1)
    for num in range(1, max(objs) + 1):
        buf += b"%010d 00000 n \n" % offsets[num]
    buf += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (max(objs) + 1, xref))
    return bytes(buf)


def test_huge_outline_is_ignored(client, monkeypatch):
    monkeypatch.setattr(pdf_import, "PDF_MAX_OUTPUT_BYTES", 64 * 1024)
    for n in (worker.MAX_CHAPTERS + 1, worker.MAX_OUTLINE_ENTRIES + 1):
        r = _analyze(client, "o.pdf", _outline_pdf(n))
        assert r.status_code == 200, r.get_json()
        f = r.get_json()["files"][0]
        assert f["chapters"] == 0 and "## " not in f["content"]
        assert len(f["content"]) < 1000
    # Under both caps the bookmarks are chapters
    f = _analyze(client, "o.pdf", _outline_pdf(4, "Part")).get_json()["files"][0]
    assert f["chapters"] >= 1


def test_outline_walk_stops_at_the_cap():
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(_outline_pdf(30, "T")))
    assert worker.outline_within_limit(reader, 30) is True
    assert worker.outline_within_limit(reader, 29) is False


def test_chapter_cap():
    class E:
        def __init__(self, page):
            self.title, self.page = f"T{page}", page

    page_of = lambda e: e.page  # noqa: E731
    n = worker.MAX_CHAPTERS
    assert len(worker.outline_chapters(
        [E(i) for i in range(n)], page_of, n + 1)) == n
    assert worker.outline_chapters(
        [E(i) for i in range(n + 1)], page_of, n + 1) == []


def test_markdown_is_held_to_the_text_cap(client, monkeypatch):
    # Bookmark titles the pages don't contain become headings: the page
    # text fits the cap, the Markdown made from it would not.
    pages = [[f"page {i} has enough plain text to pass the check"]
             for i in range(40)]
    outline = [(f"T{i} " + "x" * 190, i, []) for i in range(40)]
    data = _pdf(pages, outline=outline)
    monkeypatch.setattr(pdf_import, "PDF_MAX_TEXT_CHARS", 5000)
    r = _analyze(client, "t.pdf", data)
    assert r.status_code == 400
    assert r.get_json()["error"].startswith(
        "This PDF has more text than Loore imports at once")


def test_child_output_is_read_up_to_a_cap(client, monkeypatch, tmp_path):
    monkeypatch.setattr(pdf_import, "PDF_MAX_OUTPUT_BYTES", 200)
    r = _analyze(client, "a.pdf", _pdf([_body("a")] * 3))
    assert r.status_code == 400
    assert r.get_json()["error"] == pdf_import.MSG_TOO_BIG
    # A child that never stops writing is stopped at the cap
    monkeypatch.setattr(pdf_import, "PDF_MAX_OUTPUT_BYTES", 1024 * 1024)
    monkeypatch.setattr(pdf_import, "WORKER_PATH", _script(tmp_path, (
        "import sys\nwhile True:\n    sys.stdout.write('x' * 65536)\n")))
    r = _analyze(client, "flood.pdf", _pdf([_body("a")]))
    assert r.status_code == 400
    assert r.get_json()["error"] == pdf_import.MSG_TOO_BIG


def test_mine_never_makes_more_entries_than_the_chapter_cap(client):
    # A confirm request carries its own text; a PDF's is split into at
    # most MAX_CHAPTERS chapters, else by size.
    content = "\n\n".join(f"## C{i}\n\ntext {i}"
                          for i in range(worker.MAX_CHAPTERS + 5))
    f = {"name": "x.pdf", "filename_without_ext": "x", "content": content,
         "source_format": "pdf", "modified_at": "2020-01-01T00:00:00"}
    assert _confirm(client, [f], whose_writing="mine").status_code == 201
    assert Node.query.count() == 1


# --- Chapter starts --------------------------------------------------------------

def test_numbered_headings_match_unnumbered_bookmarks(client):
    # LaTeX bookmarks leave the section number out: "Introduction" for
    # the page's "1 Introduction"; two chapters can start on one page.
    pages = [
        ["Attention Is All You Need", "1 Introduction"] + _body("intro")
        + ["2 Background"] + _body("bg"),
        ["bg continued here."] + ["3 Model Architecture"] + _body("model")
        + ["3.1 Encoder and Decoder Stacks"] + _body("enc"),
        ["more encoder text."] + ["A.1 Extra Results"] + _body("extra"),
    ]
    outline = [("Introduction", 0, []), ("Background", 0, []),
               ("Model Architecture", 1, [("Encoder and Decoder Stacks", 1)]),
               ("Extra Results", 2, [])]
    f = _analyze(client, "paper.pdf",
                 _pdf(pages, outline=outline)).get_json()["files"][0]
    c = f["content"]
    assert f["chapters"] == 4
    assert c.startswith("Attention Is All You Need\n\n## Introduction\n\nintro")
    assert "## Background\n\nbg the quick" in c
    assert "bg continued here.\n\n## Model Architecture\n\nmodel" in c
    assert "more encoder text.\n\n## Extra Results\n\nextra" in c
    for label in ("1 Introduction", "2 Background", "3 Model Architecture",
                  "A.1 Extra Results"):
        assert label not in c
    assert "3.1 Encoder and Decoder Stacks" in c  # a sub-section stays text


def test_chapter_without_text_shares_the_next_heading(client):
    pages = [["Intro"] + _body("a"), ["Part One"], ["Chapter 1"] + _body("c1"),
             ["Chapter 2"] + _body("c2"), ["Afterword"]]
    outline = [("Intro", 0, []), ("Part One", 1, []), ("Chapter 1", 2, []),
               ("Chapter 2", 3, []), ("Afterword", 4, [])]
    f = _analyze(client, "book.pdf",
                 _pdf(pages, outline=outline)).get_json()["files"][0]
    assert f["chapters"] == 3
    assert "## Part One — Chapter 1\n\nc1 the quick" in f["content"]
    assert f["content"].endswith("c2 ends here.\n\nAfterword")
    _confirm(client, [f], whose_writing="mine")
    nodes = Node.query.order_by(Node.id).all()
    assert len(nodes) == 3
    for n in nodes:
        lines = [x for x in n.get_content().split("\n") if x.strip()]
        assert len(lines) > 1 and not lines[-1].startswith("#")


def test_temp_file_removed_after_success_and_timeout(client, monkeypatch,
                                                     tmp_path):
    made = []
    real = pdf_import.tempfile.NamedTemporaryFile

    def recording(*a, **kw):
        f = real(*a, **kw)
        made.append(f.name)
        return f

    monkeypatch.setattr(pdf_import.tempfile, "NamedTemporaryFile", recording)
    assert _analyze(client, "a.pdf", _pdf([_body("a")])).status_code == 200
    monkeypatch.setattr(pdf_import, "WORKER_PATH", _script(
        tmp_path, "import time\ntime.sleep(30)\n"))
    monkeypatch.setattr(pdf_import, "PDF_WALL_SECONDS", 0.5)
    assert _analyze(client, "b.pdf", _pdf([_body("b")])).status_code == 400
    assert len(made) == 2
    assert not any(os.path.exists(p) for p in made)


def test_reference_text_capped_at_one_entry(client):
    content = "word " * 30_000  # 150k characters
    f = {"name": "Book.pdf", "filename_without_ext": "Book",
         "content": content, "source_format": "pdf",
         "modified_at": "2020-01-01T00:00:00", "reference": {}}
    r = _confirm(client, [f], whose_writing="someone_else")
    assert r.status_code == 201
    assert r.get_json()["truncated"] is True
    item = ExternalItem.query.one()
    assert len(item.get_content()) <= 100_000
    assert item.title is None
    assert item.get_content().startswith("# Book\n\nword word")


def test_reference_title_skips_editor_placeholders():
    assert pdf_import.reference_title(
        "Microsoft Word - draft3.docx", "paper") == "paper"
    assert pdf_import.reference_title("untitled", "paper") == "paper"
    assert pdf_import.reference_title("thesis.tex", "paper") == "paper"
    assert pdf_import.reference_title(None, "paper") == "paper"
    assert pdf_import.reference_title("On Things", "paper") == "On Things"


# --- .doc and zips ---------------------------------------------------------------

def test_old_doc_single_upload_message(client):
    r = _analyze(client, "Old Report.doc", b"\xd0\xcf\x11\xe0 binary")
    assert r.status_code == 400
    assert r.get_json()["error"] == (
        "Old Word (.doc) files can't be imported. Open it in Word or Google "
        "Docs, save it as .docx, and upload that.")


def test_doc_and_pdf_inside_zip_are_listed_errors(client):
    z = _zip({"a.md": "# A\nmd text", "old/b.DOC": b"\xd0\xcf",
              "c.pdf": _paper()})
    r = _analyze(client, "export.zip", z)
    assert r.status_code == 200
    body = r.get_json()
    assert [f["name"] for f in body["files"]] == ["a.md"]
    errors = {e["name"]: e["error"] for e in body["errors"]}
    assert errors["b.DOC"] == pdf_import.MSG_OLD_DOC
    assert errors["c.pdf"] == (
        "PDFs inside a zip aren't imported yet. Upload each PDF on its own.")


def test_zip_with_only_a_pdf_names_it(client):
    r = _analyze(client, "export.zip", _zip({"c.pdf": _paper()}))
    assert r.status_code == 400
    assert "c.pdf: PDFs inside a zip aren't imported yet" in (
        r.get_json()["error"])


def test_zip_of_many_pdfs_says_it_once(client):
    pdf = _paper()
    names = [f"p{i}.pdf" for i in range(5)]
    z = _zip({**{n: pdf for n in names}, "old.doc": b"\xd0\xcf"})
    r = _analyze(client, "export.zip", z)
    assert r.status_code == 400
    error = r.get_json()["error"]
    assert error.count(pdf_import.MSG_PDF_IN_ZIP) == 1
    assert error.count(pdf_import.MSG_OLD_DOC) == 1
    assert "p0.pdf, p1.pdf, p2.pdf and 2 more: " in error
    assert "old.doc: " in error


def test_other_extensions_still_rejected(client):
    r = _analyze(client, "notes.rtf", b"hello")
    assert r.status_code == 400
    assert r.get_json()["error"] == \
        "File must be a .zip, .md, .txt, .docx or .pdf file"
