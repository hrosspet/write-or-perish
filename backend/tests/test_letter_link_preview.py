"""First letters (COHORT_V1): the head of a letter's page at
/invitation/<code> (routes/public_pages.letter_page), which messengers and
crawlers read to show the link's preview.

While the flag is on and the invitation is open with an X handle, the
title and description say the letter is for that handle; every other case
gets the web app's page unchanged, generic tags and status 200. The body
is always the web app's own page. Nothing of the letter reaches the head,
the handle is escaped, nothing is recorded, nothing is cached, and the
page is noindex. nginx sends the path to the app (configs/).

The real app (create_app, sqlite in memory) through test_payments_gate's
fixture, so the app-wide hooks (the approval and subscription gates, the
Activity tab's place) run as on a server. The people are made up.
"""
import re
import secrets
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

import pytest

from backend.tests.test_payments_gate import (  # noqa: F401 - fixture
    _client, _db, real_app,
)

ROOT = Path(__file__).resolve().parents[2]
SECRET = "LETTER-TEXT-SENTINEL"
GENERIC = "Uncover your lore. Unleash your hidden potential."

# The built index.html as CRA writes it (minified, one line), with the
# generic tags of frontend/public/index.html.
SHELL = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"/>'
    '<meta http-equiv="Content-Security-Policy" content="img-src \'self\' data:"/>'
    '<meta name="viewport" content="width=device-width,initial-scale=1"/>'
    f'<meta name="description" content="{GENERIC}"/>'
    '<meta property="og:type" content="website"/>'
    '<meta property="og:url" content="https://loore.org/"/>'
    '<meta property="og:title" content="Loore"/>'
    f'<meta property="og:description" content="{GENERIC}"/>'
    '<meta property="og:image" content="https://loore.org/og-image.png"/>'
    '<meta property="og:image:width" content="1200"/>'
    '<meta property="og:image:height" content="630"/>'
    '<meta name="twitter:card" content="summary"/>'
    '<meta name="twitter:title" content="Loore"/>'
    f'<meta name="twitter:description" content="{GENERIC}"/>'
    '<meta name="twitter:image" content="https://loore.org/loore-logo.png"/>'
    '<title>Loore</title>'
    '<script defer="defer" src="/static/js/main.0a1b2c3d.js"></script>'
    '</head><body><noscript>You need to enable JavaScript to run this app.'
    '</noscript><div id="root"></div></body></html>'
)


@pytest.fixture
def app(real_app, tmp_path):  # noqa: F811 - the imported fixture
    build = tmp_path / "build"
    build.mkdir()
    (build / "index.html").write_text(SHELL, encoding="utf-8")
    real_app.config["FRONTEND_BUILD_DIR"] = str(build)
    real_app.config["PUBLIC_BASE_URL"] = "https://loore.org"
    real_app.config["COHORT_V1"] = True
    real_app.config["PAYMENTS_ENABLED"] = False
    return real_app


class _Head(HTMLParser):
    """The <title> and the <meta> tags of a page, values unescaped."""

    def __init__(self):
        super().__init__()
        self.meta, self.title, self._in_title = {}, "", False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and ("property" in a or "name" in a):
            key = a.get("property") or a.get("name")
            self.meta.setdefault(key, []).append(a.get("content"))
        self._in_title = tag == "title"

    def handle_endtag(self, tag):
        self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def _head(html):
    p = _Head()
    p.feed(html.split("</head>", 1)[0])
    return p


def _people():
    from backend.models import Cohort, User
    founder = User(username="founder", approved=True, is_admin=True,
                   accepted_terms_version="x")
    ada = User(username="ada", approved=True, accepted_terms_version="x",
               twitter_id="700", twitter_handle="ada",
               default_ai_usage="chat")
    _db.session.add_all([founder, ada])
    _db.session.commit()
    cohort = Cohort(name="Letters", owner_user_id=founder.id)
    _db.session.add(cohort)
    _db.session.commit()
    return cohort, ada


def _invite(cohort, handle="ada", private=True, **fields):
    from backend.models import CohortInvitation
    inv = CohortInvitation(cohort_id=cohort.id,
                           code=secrets.token_urlsafe(24), x_handle=handle,
                           x_id="700" if handle == "ada" else None, **fields)
    inv.set_opening(f"Dear @{handle}, {SECRET} opening.")
    inv.set_letter(f"{SECRET} for the person.")
    if private:
        inv.set_letter_private(f"{SECRET} private.")
    inv.set_first_question(f"{SECRET} question?")
    _db.session.add(inv)
    _db.session.commit()
    return inv


def _no_store_noindex(resp):
    assert resp.headers["Cache-Control"] == "private, no-store"
    assert resp.headers["X-Robots-Tag"] == "noindex, nofollow"


def test_an_open_letter_names_its_handle(app):
    cohort, _ = _people()
    inv = _invite(cohort)
    resp = app.test_client().get(f"/invitation/{inv.code}")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    _no_store_noindex(resp)
    html = resp.get_data(as_text=True)
    head = _head(html)
    assert head.title == "A letter for @ada — Loore"
    for key in ("og:title", "twitter:title"):
        assert head.meta[key] == ["A letter for @ada"]
    for key in ("description", "og:description", "twitter:description"):
        assert head.meta[key] == [
            "Written for one person. Only @ada can read all of it."]
    assert head.meta["robots"] == ["noindex, nofollow"]
    # The generic page's pictures and card, and none of its words.
    assert head.meta["og:image"] == ["https://loore.org/og-image.png"]
    assert head.meta["twitter:image"] == ["https://loore.org/loore-logo.png"]
    assert head.meta["twitter:card"] == ["summary"]
    assert head.meta["og:type"] == ["website"]
    assert GENERIC not in html
    assert html.count("<title>") == 1
    # No address in the tags (the code stays in the link it came from).
    assert "og:url" not in head.meta
    assert inv.code not in html
    # The web app's page: the security policy and the bundle in the head,
    # the body as built.
    assert "Content-Security-Policy" in html
    assert '<script defer="defer" src="/static/js/main.0a1b2c3d.js">' in html
    assert html.split("</head>", 1)[1] == SHELL.split("</head>", 1)[1]


def test_without_a_private_part_the_description_says_less(app):
    cohort, _ = _people()
    inv = _invite(cohort, private=False)
    head = _head(app.test_client().get(f"/invitation/{inv.code}")
                 .get_data(as_text=True))
    assert head.meta["og:title"] == ["A letter for @ada"]
    assert head.meta["og:description"] == ["Written for one person: @ada."]


def test_nothing_of_the_letter_reaches_the_page(app):
    cohort, _ = _people()
    inv = _invite(cohort)
    html = app.test_client().get(f"/invitation/{inv.code}").get_data(
        as_text=True)
    assert SECRET not in html
    assert "Letters" not in html     # nor the cohort's name


def _generic_cases(cohort):
    """(name, code) for every case that gets the generic page."""
    now = datetime.utcnow()
    return [
        ("unknown", secrets.token_urlsafe(24)),
        ("declined", _invite(cohort, "bea", declined_at=now).code),
        ("closed", _invite(cohort, "cid", closed_at=now).code),
        ("accepted", _invite(cohort, "dov", claimed_at=now).code),
        ("bound", _invite(cohort, "eli", user_id=1).code),
        ("no handle", _invite(cohort, None).code),
        ("blank handle", _invite(cohort, "  ").code),
    ]


def test_every_other_case_gets_the_web_apps_page_unchanged(app):
    cohort, _ = _people()
    client = app.test_client()
    for name, code in _generic_cases(cohort):
        resp = client.get(f"/invitation/{code}")
        assert resp.status_code == 200, name
        _no_store_noindex(resp)
        assert resp.get_data(as_text=True) == SHELL, name


def test_the_flag_off_gives_the_web_apps_page_unchanged(app):
    cohort, _ = _people()
    inv = _invite(cohort)
    app.config["COHORT_V1"] = False
    resp = app.test_client().get(f"/invitation/{inv.code}")
    assert resp.status_code == 200
    _no_store_noindex(resp)
    assert resp.get_data(as_text=True) == SHELL


def test_the_handle_is_escaped(app):
    cohort, _ = _people()
    handle = 'a"b<i>c</i>&d\'e'
    inv = _invite(cohort, handle)
    html = app.test_client().get(f"/invitation/{inv.code}").get_data(
        as_text=True)
    assert "<i>" not in html and 'a"b' not in html
    assert ("A letter for @a&#34;b&lt;i&gt;c&lt;/i&gt;&amp;d&#39;e"
            in html)
    head = _head(html)
    assert head.meta["og:title"] == [f"A letter for @{handle}"]
    assert head.title == f"A letter for @{handle} — Loore"


def test_nothing_is_recorded(app):
    """Neither the first opening nor the reading record, signed out or as
    the invited account; and the Activity tab's place stays."""
    from backend.models import CohortInvitation, LetterEvent, User
    cohort, ada = _people()
    inv = _invite(cohort)
    app.test_client().get(f"/invitation/{inv.code}")
    _client(app, ada).get(f"/invitation/{inv.code}")
    _db.session.expire_all()
    assert LetterEvent.query.count() == 0
    assert _db.session.get(CohortInvitation, inv.id).first_opened_at is None
    assert _db.session.get(User, ada.id).last_seen_path is None
    # The letter's own API, which the page calls once it runs, still does.
    app.test_client().get(f"/api/invitation/{inv.code}")
    assert LetterEvent.query.filter_by(kind="opened").count() == 1


def test_the_page_cache_is_never_read_or_written(app, monkeypatch):
    from backend.utils import public_cache
    calls = []
    monkeypatch.setattr(public_cache, "get",
                        lambda *a, **k: calls.append("get"))
    monkeypatch.setattr(public_cache, "put",
                        lambda *a, **k: calls.append("put"))
    cohort, _ = _people()
    inv = _invite(cohort)
    client = app.test_client()
    client.get(f"/invitation/{inv.code}")
    client.get(f"/invitation/{secrets.token_urlsafe(24)}")
    assert calls == []


def test_an_account_waiting_for_approval_gets_the_page(app):
    """The approval gate lets the server-rendered pages through: an account
    on the waiting list (someone else who signed in from the link) is not
    sent to the landing page."""
    from backend.models import User
    cohort, _ = _people()
    inv = _invite(cohort)
    waiting = User(username="waiting", approved=False,
                   accepted_terms_version="x")
    _db.session.add(waiting)
    _db.session.commit()
    resp = _client(app, waiting).get(f"/invitation/{inv.code}")
    assert resp.status_code == 200
    assert _head(resp.get_data(as_text=True)).meta["og:title"] == [
        "A letter for @ada"]


def test_an_account_without_a_subscription_gets_the_page(app):
    from backend.models import User
    app.config["PAYMENTS_ENABLED"] = True
    cohort, _ = _people()
    inv = _invite(cohort)
    newcomer = User(username="newcomer", approved=True,
                    accepted_terms_version="x")
    _db.session.add(newcomer)
    _db.session.commit()
    resp = _client(app, newcomer).get(f"/invitation/{inv.code}")
    assert resp.status_code == 200
    assert "A letter for @ada" in resp.get_data(as_text=True)


# ── A failure never shows as an error page ──────────────────────────────

def _routes_module():
    import sys
    return sys.modules["backend.routes.public_pages"]


def test_a_failing_lookup_gives_the_web_apps_page(app, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from backend.utils import cohort as ch
    cohort, _ = _people()
    inv = _invite(cohort)
    code = inv.code

    def broken(_code):
        raise OperationalError("SELECT", {}, Exception("connection lost"))

    monkeypatch.setattr(ch, "invitation_by_code", broken)
    resp = app.test_client().get(f"/invitation/{code}")
    assert resp.status_code == 200
    _no_store_noindex(resp)
    assert resp.get_data(as_text=True) == SHELL
    # The session was rolled back: the next request reads as before.
    monkeypatch.undo()
    head = _head(app.test_client().get(f"/invitation/{code}")
                 .get_data(as_text=True))
    assert head.meta["og:title"] == ["A letter for @ada"]


def test_a_failing_head_gives_the_web_apps_page(app, monkeypatch):
    cohort, _ = _people()
    inv = _invite(cohort)

    def broken(*a, **k):
        raise ValueError("cannot render")

    monkeypatch.setattr(_routes_module(), "render_page", broken)
    resp = app.test_client().get(f"/invitation/{inv.code}")
    assert resp.status_code == 200
    _no_store_noindex(resp)
    assert resp.get_data(as_text=True) == SHELL


def test_an_unreadable_build_is_left_to_nginx(app, monkeypatch):
    """A 503, for which nginx serves its own copy of the page."""
    cohort, _ = _people()
    inv = _invite(cohort)

    def unreadable():
        raise PermissionError("index.html")

    from backend.utils import public_html
    monkeypatch.setattr(public_html, "_load_shell", unreadable)
    client = app.test_client()
    for code in (inv.code, secrets.token_urlsafe(24)):
        resp = client.get(f"/invitation/{code}")
        assert resp.status_code == 503
        _no_store_noindex(resp)
        assert SECRET not in resp.get_data(as_text=True)


@pytest.mark.parametrize("name", ["nginx.txt", "nginx-staging.txt"])
def test_nginx_serves_its_own_page_when_the_app_fails(name):
    text = (ROOT / "configs" / name).read_text()
    start = text.index('location ~ "^/(?:@|node/')
    block = text[start:text.index("}", start)]
    assert "proxy_intercept_errors on;" in block
    assert "error_page 502 503 504 =200 /index.html;" in block


# ── nginx sends the path to the app ─────────────────────────────────────

def _server_rendered_location(name):
    text = (ROOT / "configs" / name).read_text()
    found = re.findall(r'location ~ "([^"]*beta-thank-you[^"]*)"', text)
    assert len(found) == 1, name
    return re.compile(found[0])


@pytest.mark.parametrize("name", ["nginx.txt", "nginx-staging.txt"])
def test_nginx_sends_a_letters_link_to_the_app(name):
    location = _server_rendered_location(name)
    code = secrets.token_urlsafe(24)
    assert location.search(f"/invitation/{code}")
    assert location.search("/invitation/Ab-_9")
    # Anything else under the address stays the static page, as before.
    for path in ("/invitation/", f"/invitation/{code}/",
                 f"/invitation/{code}/x", f"/invitations/{code}",
                 f"/api/invitation/{code}", "/invitation/a.b"):
        assert not location.search(path), path
    # The pages it sent before.
    for path in ("/", "/@ada", "/@ada/a-piece", "/node/5", "/landing",
                 "/beta-thank-you", "/alpha-thank-you", "/sitemap.xml",
                 # The prices' title (the first-visit stories, 2026-12-14).
                 "/pricing"):
        assert location.search(path), path
    for path in ("/pricing/x", "/pricings", "/api/pricing"):
        assert not location.search(path), path


def test_both_nginx_configs_send_the_same_paths():
    assert (_server_rendered_location("nginx.txt").pattern
            == _server_rendered_location("nginx-staging.txt").pattern)
