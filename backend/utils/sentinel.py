"""The Sentinel monitor's daily digest, for the World risks glean
(NEWS_GLEAN_V1, experimental; utils/world_risks.py).

Sentinel (https://monitor.sentinel-team.org by default, SENTINEL_SITE)
watches the world's news, forums and social media and keeps, each day,
the items it judges important, with a summary and an importance from 1 to
10 each. Its reading API needs a person: Loore signs in once, as an admin
approves it on Sentinel's site, and fetches with that session.

Sign-in (flask news-sentinel-login): OAuth device authorization (RFC
8628), as Sentinel's own terminal reader does it (its tui/login.ts):
  POST {site}/api/auth/device/code   {"client_id": "sentinel-tui"}
       -> device_code, user_code, interval, expires_in
  the admin opens {site}/device?user_code=... (always on the configured
  site, whatever the answer says) and approves it there;
  POST {site}/api/auth/device/token  {grant_type, device_code, client_id}
       -> access_token, or error authorization_pending / slow_down /
          access_denied / expired_token
  GET  {site}/api/me with the token proves it works (its role is kept).
The token is stored encrypted (SentinelLogin); it is never printed or
logged. flask news-sentinel-logout ends the session on the site and
forgets it.

Fetch (beat, twice a day; flask news-sentinel-fetch): with the bearer
token,
  GET {site}/api/digests/latest        the newest report: its items
  GET {site}/api/digests/<date>/kept   that day's other kept items
Each item is stored once (SentinelItem, by Sentinel's id) with whether it
was in the report or only kept. An honest User-Agent, If-None-Match with
the last ETag, a 30-second timeout per read and SENTINEL_REQUEST_SECONDS
for the whole request (its connections are shut down when it passes), a
5 MB cap, one retry at most, https to the configured site only and no
redirects; the whole fetch within SENTINEL_FETCH_SECONDS. Whatever goes
wrong (a body cut off, an answer that does not parse) is a SentinelError
with a plain sentence, recorded on the sign-in's row. A 401 marks the sign-in
expired: the fetch stops and the Account page says to sign in again.
"""
import json
import logging
import time
from datetime import datetime
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

CLIENT_ID = "sentinel-tui"
USER_AGENT = "LooreSentinelReader/0.1 (+https://loore.org)"
SENTINEL_TIMEOUT_SECONDS = 30
# One request, and one fetch (two requests and their retries), at most.
SENTINEL_REQUEST_SECONDS = 60
SENTINEL_FETCH_SECONDS = 180
# The sign-in waits at most this long, and asks at most this far apart,
# whatever the site's answer says.
SENTINEL_SIGN_IN_MAX_SECONDS = 15 * 60
SENTINEL_POLL_MAX_SECONDS = 30
SENTINEL_MAX_BYTES = 5 * 1024 * 1024
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
# Sentinel's importance scale and the cap of what one item may carry.
MAX_TEXT_CHARS = 4000
MAX_URL_CHARS = 512


class SentinelError(Exception):
    """A sign-in or fetch that did not work, in words that quote nothing
    the site sent back."""


class SignInExpired(SentinelError):
    """The site answered 401: the stored sign-in has run out or was
    ended."""


# ── The site ───────────────────────────────────────────────────────────

def site(config=None):
    """The configured site's address, tidied as Sentinel's own reader
    tidies it ("https://m.example.org/" and ".../api" are the origin).
    Only https: a token must not travel in the clear."""
    if config is None:
        from flask import current_app
        config = current_app.config
    raw = (config.get("SENTINEL_SITE") or "").strip()
    parts = urlsplit(raw)
    if parts.scheme != "https" or not parts.hostname:
        raise SentinelError("SENTINEL_SITE must be an https address")
    path = parts.path.rstrip("/")
    if path.endswith("/api"):
        path = path[:-4]
    return f"https://{parts.netloc}{path}"


def _login(config=None):
    from backend.models import SentinelLogin
    try:
        where = site(config)
    except SentinelError:
        return None
    return SentinelLogin.query.filter_by(site=where).first()


def login_state(config=None):
    """"signed_in", "expired", or None (no sign-in stored)."""
    row = _login(config)
    if row is None:
        return None
    return "expired" if row.expired_at is not None else "signed_in"


def latest_items_count(config=None):
    """How many items the newest stored digest has (report and kept)."""
    from backend.extensions import db
    from backend.models import SentinelItem
    latest = latest_date()
    if latest is None:
        return 0
    return (db.session.query(db.func.count(SentinelItem.id))
            .filter(SentinelItem.digest_date == latest).scalar()) or 0


def latest_date():
    """The newest digest date stored (YYYY-MM-DD), or None."""
    from backend.extensions import db
    from backend.models import SentinelItem
    return db.session.query(db.func.max(SentinelItem.digest_date)).scalar()


# ── HTTP ───────────────────────────────────────────────────────────────

def _http():
    """A requests session for one request: no proxies or credentials from
    the environment, no retries of its own, and every connection it opens
    recorded for the request's watchdog (news_text._Watchdog), which shuts
    them down when the request's time is up. Tests put a fake in its
    place."""
    import requests
    from requests.adapters import HTTPAdapter
    from backend.utils.news_text import _watched_pools
    http_pool, https_pool = _watched_pools()

    class WatchedAdapter(HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            super().init_poolmanager(*args, **kwargs)
            self.poolmanager.pool_classes_by_scheme = {
                "http": http_pool, "https": https_pool}

    session = requests.Session()
    session.trust_env = False
    adapter = WatchedAdapter(max_retries=0)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _read_capped(resp, deadline):
    declared = resp.headers.get("Content-Length")
    if declared and str(declared).isdigit() \
            and int(declared) > SENTINEL_MAX_BYTES:
        raise SentinelError("the answer is larger than 5 MB")
    chunks, size = [], 0
    for chunk in resp.iter_content(chunk_size=16384):
        if time.monotonic() > deadline:
            raise SentinelError("the answer took too long")
        size += len(chunk)
        if size > SENTINEL_MAX_BYTES:
            raise SentinelError("the answer is larger than 5 MB")
        chunks.append(chunk)
    return b"".join(chunks)


def _parse(raw):
    """The answer's JSON object; {} for an empty body or one that is not
    an object. Raises SentinelError for a body that does not parse."""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise SentinelError("the answer could not be read as JSON")
    return parsed if isinstance(parsed, dict) else {}


def request(method, url, token=None, body=None, etag=None, retries=1,
            deadline=None):
    """One request to the site: (status, parsed JSON object or {}, ETag).
    Only https to the configured site's host (the caller builds *url*
    from site()); a redirect is refused, not followed. A connection error,
    a body cut off or a 5xx is tried once more, if there is time; anything
    else is answered as it is. The whole request, retries included, ends
    by SENTINEL_REQUEST_SECONDS from now or *deadline* (time.monotonic()),
    whichever is first. Every failure is a SentinelError naming no more
    than an exception's type."""
    from backend.utils.news_text import _Watchdog
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if etag:
        headers["If-None-Match"] = etag
    ends = time.monotonic() + SENTINEL_REQUEST_SECONDS
    if deadline is not None:
        ends = min(ends, deadline)
    last_error = None
    for attempt in range(1 + max(0, int(retries))):
        left = ends - time.monotonic()
        if left <= 0:
            last_error = last_error or SentinelError("the site took too long")
            break
        http = _http()
        try:
            with _Watchdog(ends):
                try:
                    resp = http.request(
                        method, url, headers=headers, json=body,
                        timeout=min(SENTINEL_TIMEOUT_SECONDS, left),
                        stream=True, allow_redirects=False)
                except Exception as e:  # noqa: BLE001 - its type only
                    last_error = SentinelError(
                        f"cannot reach the site ({type(e).__name__})")
                    continue
                try:
                    status = resp.status_code
                    if 300 <= status < 400 and status != 304:
                        raise SentinelError(
                            f"the site redirected ({status}); redirects "
                            "are not followed")
                    if status >= 500 and attempt < retries:
                        last_error = SentinelError(
                            f"the site answered {status}")
                        continue
                    try:
                        raw = b"" if status == 304 else _read_capped(
                            resp, ends)
                    except SentinelError:
                        raise
                    except Exception as e:  # noqa: BLE001 - its type only
                        # Past the time limit the watchdog ended the read.
                        last_error = SentinelError(
                            "the site took too long"
                            if time.monotonic() >= ends else
                            f"the answer was cut off ({type(e).__name__})")
                        continue
                    if 200 <= status < 300:
                        parsed = _parse(raw)
                    else:
                        try:
                            parsed = _parse(raw)
                        except SentinelError:
                            parsed = {}
                    return status, parsed, resp.headers.get("ETag")
                finally:
                    close = getattr(resp, "close", None)
                    if close:
                        close()
        finally:
            close = getattr(http, "close", None)
            if close:
                close()
    raise last_error or SentinelError("no answer")


def _text(value):
    return value if isinstance(value, str) else ""


# ── Sign-in ────────────────────────────────────────────────────────────

def sign_in(say, sleep=time.sleep, clock=time.monotonic, config=None):
    """The device authorization: asks for a code, has *say* show the page
    and the code, waits until the admin approves it on the site, checks
    the session on /api/me and stores the token encrypted. Returns the
    session's role. Raises SentinelError (refused, ran out, no code)."""
    from backend.extensions import db
    from backend.models import SentinelLogin
    where = site(config)
    auth = f"{where}/api/auth"
    status, asked, _ = request("POST", f"{auth}/device/code",
                               body={"client_id": CLIENT_ID})
    device_code = _text(asked.get("device_code"))
    user_code = _text(asked.get("user_code"))
    if status != 200 or not device_code or not user_code:
        raise SentinelError(f"{where} gave no sign-in code ({status})")
    from urllib.parse import quote
    # The page is on the configured site, whatever the answer says.
    page = f"{where}/device?user_code={quote(user_code)}"
    shown = (f"{user_code[:4]}-{user_code[4:]}" if len(user_code) == 8
             else user_code)
    say("To sign in, open this page in a browser where you are signed in "
        "to Sentinel:")
    say(f"  {page}")
    say(f"and approve it if it shows this code:  {shown}")
    say("Waiting for the approval (Ctrl+C gives up)...")
    try:
        wait = min(SENTINEL_POLL_MAX_SECONDS,
                   max(1.0, float(asked.get("interval") or 5)))
    except (TypeError, ValueError):
        wait = 5.0
    try:
        lasts = min(SENTINEL_SIGN_IN_MAX_SECONDS,
                    max(60.0, float(asked.get("expires_in") or 600)))
    except (TypeError, ValueError):
        lasts = 600.0
    until = clock() + lasts
    while True:
        sleep(wait)
        status, got, _ = request("POST", f"{auth}/device/token", body={
            "grant_type": DEVICE_GRANT, "device_code": device_code,
            "client_id": CLIENT_ID}, retries=0)
        token = _text(got.get("access_token"))
        if status == 200 and token:
            break
        why = _text(got.get("error"))
        if why == "authorization_pending":
            if clock() > until:
                raise SentinelError("The code ran out before it was "
                                    "approved. Sign in again.")
            continue
        if why == "slow_down":
            if clock() > until:
                raise SentinelError("The code ran out before it was "
                                    "approved. Sign in again.")
            wait = min(SENTINEL_POLL_MAX_SECONDS, wait + 5)  # RFC 8628
            continue
        if why == "access_denied":
            raise SentinelError("The sign-in was refused on the page.")
        if why == "expired_token":
            raise SentinelError("The code ran out before it was approved. "
                                "Sign in again.")
        raise SentinelError(f"The sign-in failed ({status}).")
    status, me, _ = request("GET", f"{where}/api/me", token=token)
    if status != 200:
        raise SentinelError(f"Signed in, but the site does not know the "
                            f"session ({status} on /api/me).")
    row = SentinelLogin.query.filter_by(site=where).first()
    if row is None:
        row = SentinelLogin(site=where)
        db.session.add(row)
    row.set_token(token)
    row.role = _text(me.get("role"))[:32] or None
    row.created_at = datetime.utcnow()
    row.expired_at = None
    row.etags = None
    db.session.commit()
    return row.role


def sign_out(config=None):
    """Ends the session on the site (best effort) and forgets it. Returns
    (whether a sign-in was stored, whether the site confirmed the end)."""
    from backend.extensions import db
    row = _login(config)
    if row is None:
        return False, False
    ended = False
    try:
        status, _, _ = request("POST", f"{row.site}/api/auth/sign-out",
                               token=row.get_token(), body={}, retries=0)
        ended = 200 <= status < 300
    except SentinelError:
        ended = False
    db.session.delete(row)
    db.session.commit()
    return True, ended


# ── Items ──────────────────────────────────────────────────────────────

def _when(value):
    try:
        return datetime.fromisoformat(
            str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _web(url):
    url = _text(url).strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    if len(url) > MAX_URL_CHARS:
        return None
    return url


def clean_item(sentinel_id, raw, digest_date, in_report, labels):
    """One item of an answer as stored, or None when it is malformed: no
    id, no title and no summary, no link at all, an importance outside
    1..10. Text is cut to MAX_TEXT_CHARS; scopes become their readable
    names (the answer's scopeLabels)."""
    from backend.utils.web_clip import web_clip_external_id
    if not isinstance(raw, dict):
        return None
    sid = _text(sentinel_id or raw.get("id")).strip()
    if not sid or len(sid) > 64:
        return None
    title = " ".join(_text(raw.get("title")).split())
    summary = _text(raw.get("summary")).strip()
    if not title and not summary:
        return None
    url = _web(raw.get("url"))
    discussion = _web(raw.get("discussionUrl"))
    if not (url or discussion):
        return None
    try:
        importance = int(raw.get("importance"))
    except (TypeError, ValueError):
        return None
    if not 1 <= importance <= 10:
        return None
    scopes = raw.get("scopes") if isinstance(raw.get("scopes"), list) else []
    names = [_text(labels.get(s) if isinstance(labels, dict) else None)
             or _text(s) for s in scopes if _text(s)]
    return {
        "sentinel_id": sid,
        "external_id": web_clip_external_id(url or discussion),
        "kind": _text(raw.get("kind"))[:32] or None,
        "source_name": _text(raw.get("source"))[:128] or None,
        "title": (title or summary.split("\n", 1)[0])[:512],
        "url": url,
        "discussion_url": discussion if discussion != url else None,
        "published_at": _when(raw.get("publishedAt")),
        "summary": summary[:MAX_TEXT_CHARS],
        "importance": importance,
        "reason": _text(raw.get("reason"))[:MAX_TEXT_CHARS] or None,
        "scopes": json.dumps(names[:20]) if names else None,
        "digest_date": digest_date,
        "in_report": bool(in_report),
    }


def store_items(items, now=None):
    """Store cleaned items, each once by Sentinel's id: a known one is
    updated (an item of the report stays marked so). Returns (new,
    updated). The caller commits."""
    from backend.extensions import db
    from backend.models import SentinelItem
    now = now or datetime.utcnow()
    by_id = {}
    for item in items:
        if item is None:
            continue
        known = by_id.get(item["sentinel_id"])
        if known is not None and known["in_report"]:
            continue
        by_id[item["sentinel_id"]] = item
    if not by_id:
        return 0, 0
    rows = {r.sentinel_id: r for r in SentinelItem.query.filter(
        SentinelItem.sentinel_id.in_(list(by_id))).all()}
    new = updated = 0
    for sid, item in by_id.items():
        row = rows.get(sid)
        if row is None:
            row = SentinelItem(fetched_at=now, **item)
            db.session.add(row)
            new += 1
            continue
        if row.in_report and not item["in_report"]:
            # The report's own copy stands; the kept list repeats it.
            row.updated_at = now
            updated += 1
            continue
        in_report = row.in_report or item["in_report"]
        for key, value in item.items():
            setattr(row, key, value)
        row.in_report = in_report
        if row.digest_date and item["digest_date"]:
            row.digest_date = max(row.digest_date, item["digest_date"])
        row.updated_at = now
        updated += 1
    return new, updated


def _report_items(digest):
    report = digest.get("report") if isinstance(digest, dict) else None
    items = report.get("items") if isinstance(report, dict) else None
    return items if isinstance(items, dict) else {}


def fetch(config=None, now=None):
    """Fetch the newest digest and that day's kept items with the stored
    sign-in; store their items. Returns a summary dict. Does nothing
    without a sign-in, or with one that has expired. All of it within
    SENTINEL_FETCH_SECONDS; a failure of any kind is recorded on the
    sign-in's row and answered as {"status": "failed", "error": ...}."""
    from backend.extensions import db
    now = now or datetime.utcnow()
    ends = time.monotonic() + SENTINEL_FETCH_SECONDS
    row = _login(config)
    if row is None:
        return {"status": "no_sign_in"}
    if row.expired_at is not None:
        return {"status": "expired"}
    token = row.get_token()
    etags = json.loads(row.etags) if row.etags else {}
    out = {"status": "ok", "new": 0, "updated": 0, "malformed": 0}
    try:
        status, digest, etag = request(
            "GET", f"{row.site}/api/digests/latest", token=token,
            etag=etags.get("latest"), deadline=ends)
        if status == 401:
            raise SignInExpired("401 on /api/digests/latest")
        date = row.latest_date
        if status == 200:
            date = _text(digest.get("date"))[:10] or None
            labels = digest.get("scopeLabels") or {}
            items = [clean_item(sid, raw, date, True, labels)
                     for sid, raw in _report_items(digest).items()]
            out["malformed"] += sum(1 for i in items if i is None)
            new, updated = store_items(items, now)
            out["new"] += new
            out["updated"] += updated
            if etag:
                etags["latest"] = etag
            out["report_items"] = len(items)
        elif status == 404:
            out["status"] = "no_digest_yet"
        elif status != 304:
            raise SentinelError(f"the site answered {status} on the digest")
        if date:
            path = f"/api/digests/{date}/kept"
            status, kept, etag = request(
                "GET", f"{row.site}{path}", token=token,
                etag=etags.get(path), deadline=ends)
            if status == 401:
                raise SignInExpired(f"401 on {path}")
            if status == 200:
                labels = kept.get("scopeLabels") or {}
                raws = kept.get("items") if isinstance(
                    kept.get("items"), list) else []
                items = [clean_item(None, raw, date, False, labels)
                         for raw in raws]
                out["malformed"] += sum(1 for i in items if i is None)
                new, updated = store_items(items, now)
                out["new"] += new
                out["updated"] += updated
                out["kept_items"] = len(items)
                if etag:
                    etags = {k: v for k, v in etags.items()
                             if not k.endswith("/kept")}
                    etags[path] = etag
            elif status not in (304, 404):
                raise SentinelError(f"the site answered {status} on the "
                                    "kept items")
        row.latest_date = date or row.latest_date
        row.etags = json.dumps(etags) if etags else None
        row.last_fetch_status = out["status"]
    except SignInExpired:
        db.session.rollback()
        row = _login(config)
        row.expired_at = now
        row.last_fetch_status = "expired"
        out = {"status": "expired"}
        log.warning("Sentinel fetch: the sign-in has expired")
    except Exception as e:  # noqa: BLE001 - recorded, never raised
        db.session.rollback()
        row = _login(config)
        row.last_fetch_status = "failed"
        why = (str(e) if isinstance(e, SentinelError)
               else f"an unexpected error ({type(e).__name__})")
        out = {"status": "failed", "error": why}
        log.warning("Sentinel fetch failed: %s", why)
    row.last_fetch_at = now
    db.session.commit()
    if out.get("malformed"):
        log.info("Sentinel fetch: %d malformed items left out",
                 out["malformed"])
    return out
