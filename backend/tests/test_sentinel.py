"""The Sentinel monitor's digest (utils/sentinel.py; the World risks glean,
NEWS_GLEAN_V1). No live call: every answer below is shaped as Sentinel's
own code sends it (api/auth device authorization, api/digests).

Covers the sign-in (device code, waiting, slow down, approval, the check
on /api/me, the token stored encrypted and never shown; refused, run
out, no code), sign-out, the fetch (the report's items and the day's
kept ones stored once each, malformed items left out, ETags sent back, a
304, a 401 that marks the sign-in expired, a redirect refused, a 5xx
tried once more, the 5 MB cap) and the site rule (https only).
"""
import json

import pytest

from backend.tests.test_read_routes import (  # noqa: F401 (fixture)
    app, _db, _make_user,
)
from backend.models import SentinelItem, SentinelLogin
from backend.utils import sentinel

SITE = "https://monitor.example"


class _Resp:
    def __init__(self, status, body=None, headers=None, raw=None):
        self.status_code = status
        self.headers = dict(headers or {})
        self._raw = raw if raw is not None else (
            json.dumps(body).encode() if body is not None else b"")
        self.closed = False

    def iter_content(self, chunk_size=65536):
        for i in range(0, len(self._raw), chunk_size):
            yield self._raw[i:i + chunk_size]

    def close(self):
        self.closed = True


class _Http:
    """requests' place: answers by (method, path) from a script; records
    every call's method, URL, headers and body."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls = []

    def request(self, method, url, headers=None, json=None, timeout=None,
                stream=None, allow_redirects=None):
        self.calls.append({"method": method, "url": url,
                           "headers": dict(headers or {}), "json": json,
                           "timeout": timeout,
                           "allow_redirects": allow_redirects})
        path = url[len(SITE):]
        answers = self.script.get((method, path))
        if not answers:
            raise AssertionError(f"unexpected {method} {path}")
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def site(app, monkeypatch):  # noqa: F811
    monkeypatch.setitem(app.config, "SENTINEL_SITE", SITE + "/")
    return app


def _install(monkeypatch, script):
    http = _Http(script)
    monkeypatch.setattr(sentinel, "_http", lambda: http)
    return http


def _signed_in(token="tok-123"):
    row = SentinelLogin(site=SITE)
    row.set_token(token)
    _db.session.add(row)
    _db.session.commit()
    return row


def _item(title="Strait closed to shipping", importance=8, **extra):
    raw = {"kind": "news_article", "source": "reuters.com", "title": title,
           "url": "https://news.example/strait", "discussionUrl": None,
           "publishedAt": "2026-12-02T10:00:00.000Z",
           "summary": "Shipping through the strait stopped on Tuesday.",
           "importance": importance, "reason": "Global trade route.",
           "scopes": ["country:IRN", "economy"]}
    raw.update(extra)
    return raw


def _digest(items, date="2026-12-02"):
    return {"id": 7, "date": date, "createdAt": "2026-12-02T23:00:00.000Z",
            "report": {"version": 1, "date": date, "items": items,
                       "summary": "", "top": [], "sections": [],
                       "window": {}, "generatedAt": "", "counts": {}},
            "scopeLabels": {"country:IRN": "Iran", "economy": "Economy"}}


# ── The site ───────────────────────────────────────────────────────────

def test_the_site_is_tidied_and_must_be_https():
    assert sentinel.site({"SENTINEL_SITE": "https://m.example.org/"}) == \
        "https://m.example.org"
    assert sentinel.site({"SENTINEL_SITE": "https://m.example.org/api"}) == \
        "https://m.example.org"
    for bad in ("http://m.example.org", "m.example.org", ""):
        with pytest.raises(sentinel.SentinelError):
            sentinel.site({"SENTINEL_SITE": bad})


# ── Sign-in ────────────────────────────────────────────────────────────

def test_sign_in_waits_for_the_approval_and_stores_the_token(site, monkeypatch):
    http = _install(monkeypatch, {
        ("POST", "/api/auth/device/code"): [_Resp(200, {
            "device_code": "dev-1", "user_code": "ABCD1234",
            "verification_uri": "https://elsewhere.example/device",
            "interval": 5, "expires_in": 600})],
        ("POST", "/api/auth/device/token"): [
            _Resp(400, {"error": "authorization_pending"}),
            _Resp(400, {"error": "slow_down"}),
            _Resp(200, {"access_token": "tok-secret", "token_type": "Bearer"}),
        ],
        ("GET", "/api/me"): [_Resp(200, {"email": "a@example.org",
                                          "role": "reader"})],
    })
    said, slept = [], []
    role = sentinel.sign_in(said.append, sleep=slept.append,
                            clock=lambda: 0.0)
    assert role == "reader"
    # The page is on the configured site, whatever the answer said.
    assert f"  {SITE}/device?user_code=ABCD1234" in said
    assert any("ABCD-1234" in line for line in said)
    assert all("tok-secret" not in line for line in said)
    # RFC 8628: five seconds, then five more after slow_down.
    assert slept == [5.0, 5.0, 10.0]
    code_call, *token_calls, me_call = http.calls
    assert code_call["json"] == {"client_id": "sentinel-tui"}
    assert token_calls[0]["json"] == {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "device_code": "dev-1", "client_id": "sentinel-tui"}
    assert me_call["headers"]["Authorization"] == "Bearer tok-secret"
    assert all(c["allow_redirects"] is False for c in http.calls)
    assert all(c["headers"]["User-Agent"].startswith("LooreSentinelReader/")
               for c in http.calls)
    row = SentinelLogin.query.filter_by(site=SITE).one()
    assert row.get_token() == "tok-secret"
    assert (row.role, row.expired_at) == ("reader", None)
    assert sentinel.login_state() == "signed_in"


def test_the_token_is_stored_through_the_encryption_helper(site, monkeypatch):
    seen = []
    from backend import models
    monkeypatch.setattr(models, "encrypt_content",
                        lambda text: seen.append(text) or "ENC")
    row = SentinelLogin(site=SITE)
    row.set_token("tok-xyz")
    assert row.token == "ENC" and seen == ["tok-xyz"]


@pytest.mark.parametrize("error,words", [
    ("access_denied", "refused"),
    ("expired_token", "ran out"),
])
def test_a_refused_or_expired_code_stores_nothing(site, monkeypatch, error,
                                                  words):
    _install(monkeypatch, {
        ("POST", "/api/auth/device/code"): [_Resp(200, {
            "device_code": "d", "user_code": "U", "interval": 1})],
        ("POST", "/api/auth/device/token"): [_Resp(400, {"error": error})],
    })
    with pytest.raises(sentinel.SentinelError) as e:
        sentinel.sign_in(lambda _l: None, sleep=lambda _s: None,
                         clock=lambda: 0.0)
    assert words in str(e.value)
    assert SentinelLogin.query.count() == 0


def test_a_code_that_is_never_approved_runs_out(site, monkeypatch):
    _install(monkeypatch, {
        ("POST", "/api/auth/device/code"): [_Resp(200, {
            "device_code": "d", "user_code": "U", "interval": 1,
            "expires_in": 60})],
        ("POST", "/api/auth/device/token"): [
            _Resp(400, {"error": "authorization_pending"})],
    })
    ticks = iter([0.0, 30.0, 61.0, 62.0])
    with pytest.raises(sentinel.SentinelError, match="ran out"):
        sentinel.sign_in(lambda _l: None, sleep=lambda _s: None,
                         clock=lambda: next(ticks))
    assert SentinelLogin.query.count() == 0


def test_no_code_from_the_site_is_said_plainly(site, monkeypatch):
    _install(monkeypatch, {
        ("POST", "/api/auth/device/code"): [_Resp(404, {"error": "nope"})]})
    with pytest.raises(sentinel.SentinelError, match="gave no sign-in code"):
        sentinel.sign_in(lambda _l: None, sleep=lambda _s: None)


def test_sign_out_ends_the_session_and_forgets_it(site, monkeypatch):
    _signed_in()
    http = _install(monkeypatch, {
        ("POST", "/api/auth/sign-out"): [_Resp(200, {})]})
    assert sentinel.sign_out() == (True, True)
    assert http.calls[0]["headers"]["Authorization"] == "Bearer tok-123"
    assert SentinelLogin.query.count() == 0
    assert sentinel.sign_out() == (False, False)


# ── Fetch ──────────────────────────────────────────────────────────────

def test_fetch_stores_the_report_and_the_kept_items_once(site, monkeypatch):
    _signed_in()
    http = _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_Resp(200, _digest({
            "11": _item(),
            "12": _item(title="", summary=""),          # nothing to read
            "13": _item(title="No link", url=None, discussionUrl=None),
            "14": _item(title="Bad importance", importance=11),
            "15": "not an object",
        }), headers={"ETag": 'W/"a1"'})],
        ("GET", "/api/digests/2026-12-02/kept"): [_Resp(200, {
            "date": "2026-12-02",
            "items": [
                dict(_item(title="Kept: grid outage",
                           url="https://news.example/grid",
                           discussionUrl="https://forum.example/t/9"),
                     id="21", reportDate=None),
                dict(_item(), id="11", reportDate="2026-12-02"),
                {"id": "22"},                               # malformed
            ],
            "scopeLabels": {"economy": "Economy"}},
            headers={"ETag": 'W/"k1"'})],
    })
    result = sentinel.fetch()
    assert result["status"] == "ok"
    assert (result["new"], result["malformed"]) == (2, 5)
    rows = {r.sentinel_id: r for r in SentinelItem.query.all()}
    assert sorted(rows) == ["11", "21"]
    strait = rows["11"]
    assert strait.in_report is True      # in the report, also kept
    assert (strait.title, strait.source_name, strait.importance,
            strait.digest_date) == ("Strait closed to shipping",
                                    "reuters.com", 8, "2026-12-02")
    assert json.loads(strait.scopes) == ["Iran", "Economy"]
    assert strait.summary.startswith("Shipping through the strait")
    grid = rows["21"]
    assert grid.in_report is False
    assert grid.discussion_url == "https://forum.example/t/9"
    # The bearer token on both requests; the ETags kept for next time.
    assert all(c["headers"]["Authorization"] == "Bearer tok-123"
               for c in http.calls)
    assert all(c["timeout"] == 30 for c in http.calls)
    login = SentinelLogin.query.one()
    assert json.loads(login.etags) == {
        "latest": 'W/"a1"', "/api/digests/2026-12-02/kept": 'W/"k1"'}
    assert login.latest_date == "2026-12-02"
    assert sentinel.latest_items_count() == 2


def test_fetch_sends_the_etags_back_and_a_304_changes_nothing(site,
                                                              monkeypatch):
    row = _signed_in()
    row.etags = json.dumps({"latest": 'W/"a1"',
                            "/api/digests/2026-12-02/kept": 'W/"k1"'})
    row.latest_date = "2026-12-02"
    _db.session.commit()
    http = _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_Resp(304)],
        ("GET", "/api/digests/2026-12-02/kept"): [_Resp(304)],
    })
    assert sentinel.fetch()["new"] == 0
    assert [c["headers"].get("If-None-Match") for c in http.calls] == [
        'W/"a1"', 'W/"k1"']


def test_a_401_marks_the_sign_in_expired_and_the_fetch_stops(site,
                                                            monkeypatch):
    _signed_in()
    _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_Resp(401, {"error": "sign in first"})]})
    assert sentinel.fetch() == {"status": "expired"}
    assert sentinel.login_state() == "expired"
    assert SentinelLogin.query.one().last_fetch_status == "expired"
    # The next run makes no request at all.
    http = _install(monkeypatch, {})
    assert sentinel.fetch() == {"status": "expired"}
    assert http.calls == []


def test_a_redirect_is_refused_not_followed(site, monkeypatch):
    _signed_in()
    http = _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_Resp(
            302, headers={"Location": "https://elsewhere.example/x"})]})
    result = sentinel.fetch()
    assert result["status"] == "failed"
    assert "redirect" in result["error"]
    assert len(http.calls) == 1
    assert SentinelItem.query.count() == 0


def test_a_5xx_is_tried_once_more_then_given_up(site, monkeypatch):
    _signed_in()
    http = _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_Resp(502), _Resp(503)]})
    assert sentinel.fetch()["status"] == "failed"
    assert len(http.calls) == 2


def test_an_answer_over_5_mb_is_refused(site, monkeypatch):
    _signed_in()
    _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_Resp(
            200, raw=b"x" * (sentinel.SENTINEL_MAX_BYTES + 1))]})
    result = sentinel.fetch()
    assert result["status"] == "failed" and "5 MB" in result["error"]


def test_no_sign_in_no_request(site, monkeypatch):
    http = _install(monkeypatch, {})
    assert sentinel.fetch() == {"status": "no_sign_in"}
    assert http.calls == []
    assert sentinel.login_state() is None


def test_the_beat_task_fetches_only_with_the_switch_on(site, monkeypatch):
    from backend.tests.test_news_feeds import _news_task_module
    mod = _news_task_module(site)
    called = []
    monkeypatch.setattr(sentinel, "fetch",
                        lambda *a, **k: called.append(1) or {"status": "ok"})
    monkeypatch.setitem(site.config, "NEWS_GLEAN_V1", False)
    assert mod.fetch_sentinel_digest() == {"status": "off"}
    assert called == []
    monkeypatch.setitem(site.config, "NEWS_GLEAN_V1", True)
    assert mod.fetch_sentinel_digest() == {"status": "ok"}


def test_the_beat_entry_and_its_queue():
    import pathlib
    from backend.celery_queues import TASK_QUEUES
    source = (pathlib.Path(__file__).resolve().parents[1]
              / "celery_app.py").read_text()
    assert "'fetch-sentinel-digest': {" in source
    assert "'backend.tasks.news.fetch_sentinel_digest'" in source
    assert "crontab(hour='7,19', minute=23)" in source
    assert "backend.tasks.news.fetch_sentinel_digest" in TASK_QUEUES


# ── Answers that go wrong ──────────────────────────────────────────────

class _CutResp(_Resp):
    """A body cut off mid-chunk, as requests reports it."""

    def iter_content(self, chunk_size=65536):
        import requests
        yield b'{"date": "2026'
        raise requests.exceptions.ChunkedEncodingError("cut off")


class _DripResp(_Resp):
    """A body that keeps arriving, slowly."""
    sent = 0

    def iter_content(self, chunk_size=65536):
        import time as _t
        while True:
            _t.sleep(0.05)
            self.sent += 1
            yield b" "


def test_a_body_cut_off_is_tried_once_more_then_a_plain_failure(site,
                                                                monkeypatch):
    _signed_in()
    http = _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_CutResp(200), _CutResp(200)]})
    result = sentinel.fetch()
    assert result == {"status": "failed",
                      "error": "the answer was cut off (ChunkedEncodingError)"}
    assert len(http.calls) == 2
    assert SentinelLogin.query.one().last_fetch_status == "failed"


def test_a_body_too_deep_to_parse_is_a_plain_failure(site, monkeypatch):
    _signed_in()
    _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_Resp(200, raw=b"[" * 200_000)]})
    result = sentinel.fetch()
    assert result == {"status": "failed",
                      "error": "the answer could not be read as JSON"}


def test_a_request_ends_by_its_time_limit(site, monkeypatch):
    monkeypatch.setattr(sentinel, "SENTINEL_REQUEST_SECONDS", 0.3)
    body = _DripResp(200)
    _install(monkeypatch, {("GET", "/x"): [body]})
    with pytest.raises(sentinel.SentinelError, match="took too long"):
        sentinel.request("GET", SITE + "/x")
    # A piece takes at least 0.05 s, so 0.3 s hold six at most, on a slow
    # machine fewer; the next one ends it.
    assert body.sent <= 7


def test_the_whole_fetch_has_a_time_limit(site, monkeypatch):
    _signed_in()
    monkeypatch.setattr(sentinel, "SENTINEL_FETCH_SECONDS", 0.3)
    _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_DripResp(200)]})
    result = sentinel.fetch()
    assert result["status"] == "failed" and "too long" in result["error"]


def test_an_unexpected_error_is_recorded_not_raised(site, monkeypatch):
    _signed_in()
    _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_Resp(200, _digest({"11": _item()}))]})

    def broken(*a, **k):
        raise KeyError("x")

    monkeypatch.setattr(sentinel, "store_items", broken)
    result = sentinel.fetch()
    assert result == {"status": "failed",
                      "error": "an unexpected error (KeyError)"}
    assert SentinelLogin.query.one().last_fetch_status == "failed"


def test_the_fetch_command_prints_one_line(site, monkeypatch):
    from backend.news_cli import news_sentinel_fetch_command
    _signed_in()
    _install(monkeypatch, {
        ("GET", "/api/digests/latest"): [_Resp(200, raw=b"[" * 200_000)]})
    result = site.test_cli_runner().invoke(news_sentinel_fetch_command)
    assert result.exit_code == 1
    assert result.output.strip() == (
        "Error: The fetch failed: the answer could not be read as JSON")
    assert "Traceback" not in result.output


def test_the_sign_in_caps_what_the_site_asks_for(site, monkeypatch):
    """A site asking to wait an hour between polls, for a day, is held
    to 30 s and 15 minutes; slow_down past the end stops too."""
    _install(monkeypatch, {
        ("POST", "/api/auth/device/code"): [_Resp(200, {
            "device_code": "d", "user_code": "U", "interval": 3600,
            "expires_in": 86400})],
        ("POST", "/api/auth/device/token"): [
            _Resp(400, {"error": "slow_down"})],
    })
    slept = []
    ticks = iter([0.0] + [i * 300.0 for i in range(1, 10)])
    with pytest.raises(sentinel.SentinelError, match="ran out"):
        sentinel.sign_in(lambda _l: None, sleep=slept.append,
                         clock=lambda: next(ticks))
    assert max(slept) <= sentinel.SENTINEL_POLL_MAX_SECONDS
    assert len(slept) <= 5   # 15 minutes, checked on slow_down too
