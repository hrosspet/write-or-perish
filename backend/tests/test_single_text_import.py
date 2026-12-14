"""One Markdown or text file on its own (the Beta walk of 2026-12-12: the
button says "Import Markdown, Word (.docx) or PDF" and the server refused
a single .md). /api/import/analyze takes one .md or .txt file and answers
the entry a zip holding only that file gives; confirm imports it the same
way (one document, the account's privacy and the AI usage chosen, the
same limit on notes text). Its time is the one the client sends for the
file (``last_modified``), else the upload's.
"""
import io
from datetime import datetime

from backend.tests.test_docx_import import (  # noqa: F401 (fixtures)
    _analyze, _confirm, _zip, app, client,
)
from backend.extensions import db as _db
from backend.models import Node


def _post(client, name, data, last_modified=None):
    form = {"zip_file": (io.BytesIO(data), name)}
    if last_modified is not None:
        form["last_modified"] = str(last_modified)
    return client.post("/api/import/analyze", data=form,
                       content_type="multipart/form-data")


def test_one_md_file_is_the_entry_of_a_zip_holding_only_it(client):
    text = "# Walk notes\n\nThe river was high today.\n"
    single = _post(client, "walk-notes.md", text.encode(),
                   last_modified=1765450800000)   # 2025-12-11 11:00 UTC
    assert single.status_code == 200, single.get_json()
    zipped = _analyze(client, "walk-notes.zip", _zip({"walk-notes.md": text}))
    one, two = single.get_json(), zipped.get_json()
    for key in ("total_files", "total_tokens", "total_size", "errors"):
        assert one[key] == two[key], key
    a, b = one["files"][0], two["files"][0]
    for key in ("name", "filename_without_ext", "content", "size",
                "token_count"):
        assert a[key] == b[key], key
    assert a["modified_at"] == "2025-12-11T11:00:00"
    assert "source_format" not in a


def test_a_txt_file_imports_as_one_document(client):
    r = _post(client, "own-notes.txt", "First line.\nSecond line.".encode())
    assert r.status_code == 200, r.get_json()
    f = r.get_json()["files"][0]
    assert f["filename_without_ext"] == "own-notes"
    r = _confirm(client, [f], import_type="separate_nodes", ai_usage="chat")
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["nodes_created"] == 1
    node = Node.query.one()
    assert node.parent_id is None
    assert node.privacy_level == "private" and node.ai_usage == "chat"
    assert node.get_content() == "# own-notes\n\nFirst line.\nSecond line."
    # Kept encrypted, as every imported entry.
    raw = _db.session.execute(_db.text("SELECT content FROM node")).scalar()
    assert "First line" not in raw


def test_without_a_time_the_upload_time_and_a_time_ahead_is_none(client):
    before = datetime.utcnow().replace(microsecond=0)
    for last_modified in (None, "soon", -5, 99999999999999):
        r = _post(client, "a.md", b"text", last_modified=last_modified)
        at = datetime.fromisoformat(r.get_json()["files"][0]["modified_at"])
        assert at >= before, last_modified


def test_empty_not_utf8_and_too_much_text_are_refused(client, monkeypatch):
    from backend.routes import import_data
    r = _post(client, "empty.md", b"  \n")
    assert r.status_code == 400
    assert r.get_json()["error"] == "empty.md: the document has no text"
    r = _post(client, "latin.txt", "caf\xe9".encode("latin-1"))
    assert r.status_code == 400
    assert r.get_json()["error"] == "latin.txt: the file is not UTF-8 text"
    monkeypatch.setattr(import_data, "MAX_NOTES_TEXT_BYTES", 10)
    r = _post(client, "long.md", b"x" * 11)
    assert r.status_code == 400
    assert "more text than Loore imports at once" in r.get_json()["error"]


# ── A zip entry's time (the Beta walk: a note from a zip an hour off) ──

def _zip_entry(name, data, date_time, extra=b""):
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        info = zipfile.ZipInfo(name, date_time=date_time)
        info.extra = extra
        z.writestr(info, data)
    return buf.getvalue()


def _ut(seconds):
    """Info-ZIP's extended timestamp field with a modification time."""
    import struct
    return struct.pack("<HHBi", 0x5455, 5, 1, seconds)


def _analyze_zip(client, data, zone=None):
    headers = {"X-Timezone": zone} if zone else {}
    return client.post("/api/import/analyze",
                       data={"zip_file": (io.BytesIO(data), "notes.zip")},
                       content_type="multipart/form-data", headers=headers)


def test_a_zip_entrys_wall_time_is_read_in_the_persons_zone(client):
    # 20:59 on the zipping machine in Prague (CET, UTC+1) is 19:59 UTC.
    data = _zip_entry("walk-notes.md", "# Walk\n\ntext", (2026, 12, 11, 20, 59, 38))
    f = _analyze_zip(client, data, zone="Europe/Prague").get_json()["files"][0]
    assert f["modified_at"] == "2026-12-11T19:59:38"
    # Summer time: 14:00 CEST is 12:00 UTC.
    data = _zip_entry("a.md", "text", (2026, 7, 1, 14, 0, 0))
    f = _analyze_zip(client, data, zone="Europe/Prague").get_json()["files"][0]
    assert f["modified_at"] == "2026-07-01T12:00:00"
    # No zone known (none sent, none stored, or one that is not a zone):
    # read as before.
    for zone in (None, "Not/AZone"):
        f = _analyze_zip(client, data, zone=zone).get_json()["files"][0]
        assert f["modified_at"] == "2026-07-01T14:00:00", zone


def test_the_extended_timestamp_is_utc_whatever_the_zone(client):
    # 2026-12-11 19:59:38 UTC in the field; the wall time says 20:59.
    exact = int((datetime(2026, 12, 11, 19, 59, 38)
                 - datetime(1970, 1, 1)).total_seconds())
    data = _zip_entry("walk-notes.md", "text", (2026, 12, 11, 20, 59, 38),
                      extra=_ut(exact))
    for zone in (None, "Europe/Prague", "America/New_York"):
        f = _analyze_zip(client, data, zone=zone).get_json()["files"][0]
        assert f["modified_at"] == "2026-12-11T19:59:38", zone


def test_the_entry_imports_at_that_time(client):
    data = _zip_entry("walk-notes.md", "# Walk\n\ntext", (2026, 12, 11, 20, 59, 38))
    f = _analyze_zip(client, data, zone="Europe/Prague").get_json()["files"][0]
    assert _confirm(client, [f]).status_code == 201
    assert Node.query.one().created_at == datetime(2026, 12, 11, 19, 59, 38)


def test_the_refusal_names_every_accepted_kind(client):
    r = _analyze(client, "notes.rtf", b"{\\rtf1 hello}")
    assert r.status_code == 400
    assert r.get_json()["error"] == \
        "File must be a .zip, .md, .txt, .docx or .pdf file"
