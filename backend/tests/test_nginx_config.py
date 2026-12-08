"""configs/nginx.txt: request limits per client address, the headers on
every answer, and the upload locations that refuse a request without a
sign-in before reading its body.

Reads the file as text (deploy.sh copies it to the server as it is); no
nginx is started. The syntax is checked with `nginx -t` (see the PR)."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = (ROOT / "configs/nginx.txt").read_text()
STAGING = (ROOT / "configs/nginx-staging.txt").read_text()

# Locations that reach the app without a request limit, and why.
UNLIMITED = {
    # Recording chunks: a 429 would leave a recording incomplete.
    '~ "^/api/(?:drafts/streaming/[^/]+|nodes/[0-9]+)/audio-chunk$"',
    # Stripe's and GitHub's deliveries.
    "/api/webhooks/",
    # The uptime monitor.
    '~ "^/api/(?:ready|health)$"',
    # Live streams: limited by open connections (limit_conn) instead.
    "/api/sse/",
    # Files: each is checked by the app; not part of this change.
    "/media/",
}
REFUSE_WITHOUT_SIGN_IN = (
    "if ($loore_no_sign_in) {\n"
    "           return 401 '{\"error\":\"Unauthorized\"}\\n';\n"
    "       }")


def _https_server():
    start = CONFIG.index("\nserver {")
    end = CONFIG.index("\nserver {", start + 1)
    return CONFIG[start:end]


def _locations():
    """{header: body} of the HTTPS server's locations."""
    text = _https_server()
    found = {}
    for m in re.finditer(r"^\s*location ([^{]+?)\s*\{", text, re.M):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        found[m.group(1)] = text[m.end():i - 1]
    return found


def test_the_zones_are_declared_once_with_names_of_their_own():
    zones = re.findall(r"^limit_req_zone \$binary_remote_addr "
                       r"zone=(\w+):10m rate=(\w+/[sm]);", CONFIG, re.M)
    assert zones == [("loore_pages_per_address", "1r/s"),
                     ("loore_auth_per_address", "20r/m"),
                     ("loore_api_per_address", "10r/s")]
    # Both files are loaded into one nginx.
    for name, _ in zones:
        assert name not in STAGING
    assert re.search(r"^\s*limit_req_status 429;", _https_server(), re.M)


def test_every_location_to_the_app_is_limited_but_the_named_ones():
    locations = _locations()
    limits = {}
    for header, body in locations.items():
        if "proxy_pass" not in body:
            continue
        used = re.findall(r"limit_req zone=(\w+) burst=(\d+) nodelay;", body)
        if header in UNLIMITED:
            assert not used, header
        else:
            assert len(used) == 1, header
            limits[header] = used[0]
    assert set(UNLIMITED) <= set(locations)
    assert limits["/auth/"] == ("loore_auth_per_address", "60")
    assert limits["/api/"] == ("loore_api_per_address", "200")
    pages = [h for h in limits if "node/[0-9]+" in h and "sitemap" in h]
    assert [limits[h] for h in pages] == [("loore_pages_per_address", "30")]
    # Every other location of the API counts in the same zone.
    api = {h: z for h, z in limits.items() if "/api/" in h}
    assert set(api.values()) == {("loore_api_per_address", "200")}
    assert len(api) == 4


def test_the_live_streams_keep_their_connection_cap():
    body = _locations()["/api/sse/"]
    assert "limit_conn loore_sse_per_address 400;" in body


def test_headers_on_every_answer():
    server = _https_server()
    headers = dict(re.findall(r'^\s*add_header ([\w-]+) "([^"]*)" always;',
                              server, re.M))
    assert headers == {
        # 30 days, loore.org only, not preloaded.
        "Strict-Transport-Security": "max-age=2592000",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "X-Frame-Options": "DENY",
    }
    # A location with an add_header of its own would drop them.
    for header, body in _locations().items():
        assert "add_header" not in body, header
    # The export sets nosniff itself; nginx sends it once.
    assert ("proxy_hide_header X-Content-Type-Options;"
            in _locations()["= /api/export/threads"])


def test_the_sign_in_check_reads_the_apps_cookie_names():
    from flask import Flask
    from flask_login import config as login_config

    from backend.config import Config
    session_cookie = getattr(Config, "SESSION_COOKIE_NAME", None) or (
        Flask.default_config["SESSION_COOKIE_NAME"])
    remember_cookie = getattr(Config, "REMEMBER_COOKIE_NAME", None) or (
        login_config.COOKIE_NAME)
    m = re.search(r'^map "([^"]+)" \$loore_no_sign_in \{\s*""\s+1;'
                  r'\s*default 0;\s*\}', CONFIG, re.M)
    assert m
    assert m.group(1) == (f"$cookie_{session_cookie}"
                          f"$cookie_{remember_cookie}$http_authorization")


def test_uploads_without_a_sign_in_get_the_apps_answer_before_the_body():
    """The 200 MB and 96 MB uploads and the recording chunks. The answer
    is the app's 401 for a request without a sign-in."""
    from flask import Flask

    from backend.utils.account_deletion import unauthorized_answer
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test"
    with app.test_request_context("/api/nodes/", method="POST"):
        resp, status = unauthorized_answer()
    expected = (status, resp.get_json())

    checked = []
    for header, body in _locations().items():
        size = re.search(r"client_max_body_size (\d+)m;", body)
        if not (size and int(size.group(1)) > 16) and "audio-chunk" not in header:
            continue
        assert REFUSE_WITHOUT_SIGN_IN in body, header
        assert "default_type application/json;" in body, header
        # Before anything is passed on.
        assert body.index("$loore_no_sign_in") < body.index("proxy_pass")
        got = re.search(r"return (\d+) '([^']*)';", body)
        assert (int(got.group(1)),
                json.loads(got.group(2).replace("\\n", ""))) == expected
        checked.append(header)
    assert len(checked) == 3
