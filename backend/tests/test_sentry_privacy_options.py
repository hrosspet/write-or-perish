"""Sentry never receives user content (Peter: nobody decrypts users'
content). send_default_pii=False alone still lets the SDK attach stack-frame
local variables and request bodies, which can hold decrypted text."""
import json
import logging
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import sentry_sdk
from flask import Flask
from sentry_sdk.integrations._wsgi_common import request_body_within_bounds

from backend import SENTRY_PRIVACY_OPTIONS, _drop_query_strings, create_app


def _capture(**options):
    """One handled exception inside a function whose local holds 'user
    content'; returns the event and the client it was captured with."""
    events = []
    sentry_sdk.init(dsn="https://key@example.invalid/1",
                    transport=lambda envelope: None,
                    before_send=lambda event, hint: events.append(event),
                    **options)

    def handler():
        entry_text = "-".join(["private", "journal", "text"])  # noqa: F841
        try:
            raise ValueError("boom")
        except ValueError:
            sentry_sdk.capture_exception()

    handler()
    return events[0], sentry_sdk.get_client()


def _frame_vars(event):
    frames = event["exception"]["values"][0]["stacktrace"]["frames"]
    return [f.get("vars") for f in frames if f.get("vars")]


def test_options_drop_locals_and_request_bodies():
    assert SENTRY_PRIVACY_OPTIONS["send_default_pii"] is False
    assert SENTRY_PRIVACY_OPTIONS["include_local_variables"] is False
    assert SENTRY_PRIVACY_OPTIONS["max_request_body_size"] == "never"


def test_without_the_options_locals_reach_the_event():
    """The control: send_default_pii=False alone leaks the local."""
    try:
        event, _ = _capture(send_default_pii=False)
        assert any("private-journal-text" in str(v)
                   for v in _frame_vars(event))
    finally:
        sentry_sdk.init(dsn=None)


def test_with_the_options_no_locals_and_no_request_body():
    try:
        event, client = _capture(**SENTRY_PRIVACY_OPTIONS)
        assert _frame_vars(event) == []
        assert not request_body_within_bounds(client, 10)
    finally:
        sentry_sdk.init(dsn=None)


class _StopAfterSentryInit(Exception):
    pass


def _app_before_send(monkeypatch):
    """The before_send create_app() hands to Sentry. create_app stops right
    after sentry_sdk.init, so no app or database is built."""
    passed = {}

    def fake_init(**kwargs):
        passed.update(kwargs)
        raise _StopAfterSentryInit

    monkeypatch.setenv("SENTRY_DSN", "https://key@example.invalid/1")
    monkeypatch.setattr(sentry_sdk, "init", fake_init)
    with pytest.raises(_StopAfterSentryInit):
        create_app()
    monkeypatch.undo()
    return passed["before_send"]


def test_query_strings_and_referer_queries_do_not_reach_sentry(monkeypatch):
    """Query strings can carry user input (search words). A failing request
    with one, called from a page whose URL has one, reaches Sentry with
    neither, and still with its route, Referer path and stack trace."""
    before_send = _app_before_send(monkeypatch)
    marker = "-".join(["typed", "search", "words"])
    events = []
    app = Flask(__name__)

    @app.route("/api/search")
    def search():
        raise RuntimeError("boom")

    try:
        sentry_sdk.init(dsn="https://key@example.invalid/1",
                        transport=lambda envelope: None,
                        before_send=lambda e, h: events.append(
                            before_send(e, h)),
                        **SENTRY_PRIVACY_OPTIONS)
        app.test_client().get(
            f"/api/search?q={marker}",
            headers={"Referer": f"https://loore.org/page?q={marker}"})
    finally:
        sentry_sdk.init(dsn=None)

    # The Flask hook reports the exception and so does Flask's own error
    # log line; every event must come through clean.
    assert events
    for event in events:
        assert marker not in json.dumps(event, default=str)
        assert "query_string" not in event["request"]
        assert event["request"]["url"].endswith("/api/search")
        assert event["request"]["headers"]["Referer"] == (
            "https://loore.org/page")
        frames = event["exception"]["values"][-1]["stacktrace"]["frames"]
        assert frames[-1]["function"] == "search" and frames[-1]["lineno"]


def test_a_query_in_the_event_url_is_dropped_too():
    event = {"request": {"url": "https://loore.org/api/search?q=x#y"}}
    assert _drop_query_strings(event)["request"]["url"] == (
        "https://loore.org/api/search")
    assert _drop_query_strings({}) == {}


def test_artifact_names_do_not_reach_sentry(monkeypatch):
    """A.112: a failing request to an artifact route, made from the
    artifact's page. Sentry gets the route and the page with the name
    replaced: in the request address, the Referer, and Flask's own log
    line ("Exception on <path>"), which becomes an event too."""
    before_send = _app_before_send(monkeypatch)
    name = "-".join(["orchid", "ledger", "zq"])
    events = []
    app = Flask(__name__)

    @app.route("/api/artifacts/<kind>/versions")
    def versions(kind):
        raise RuntimeError("boom")

    try:
        sentry_sdk.init(dsn="https://key@example.invalid/1",
                        transport=lambda envelope: None,
                        before_send=lambda e, h: events.append(
                            before_send(e, h)),
                        **SENTRY_PRIVACY_OPTIONS)
        app.test_client().get(
            f"/api/artifacts/{name}/versions",
            headers={"Referer": f"https://loore.org/artifacts/{name}"})
    finally:
        sentry_sdk.init(dsn=None)

    assert events
    for event in events:
        assert name not in json.dumps(event, default=str)
        assert event["request"]["url"].endswith("/api/artifacts/:kind/versions")
        assert event["request"]["headers"]["Referer"] == (
            "https://loore.org/artifacts/:kind")


def test_a_name_in_a_request_body_does_not_reach_sentry(monkeypatch):
    """Circles names another person in the request body (removing a
    member, showing a hidden person again). A failing request of that
    shape reaches Sentry with its route and without the name."""
    before_send = _app_before_send(monkeypatch)
    name = "-".join(["quill", "harbour", "zq"])
    events = []
    app = Flask(__name__)

    @app.route("/api/circles/<int:circle_id>/members", methods=["DELETE"])
    def remove_member(circle_id):
        raise RuntimeError("boom")

    try:
        sentry_sdk.init(dsn="https://key@example.invalid/1",
                        transport=lambda envelope: None,
                        before_send=lambda e, h: events.append(
                            before_send(e, h)),
                        **SENTRY_PRIVACY_OPTIONS)
        app.test_client().delete("/api/circles/3/members",
                                 json={"username": name})
    finally:
        sentry_sdk.init(dsn=None)

    assert events
    for event in events:
        assert name not in json.dumps(event, default=str)
        assert event["request"]["url"].endswith("/api/circles/3/members")


def test_version_addresses_and_other_paths_stay():
    """Control: the version routes carry an id, not a name."""
    event = {"request": {"url": "https://loore.org/api/artifacts/versions/12/changes"},
             "breadcrumbs": {"values": [{"data": {"url": "https://loore.org/api/nodes/4"}}]}}
    out = _drop_query_strings(event)
    assert out["request"]["url"] == "https://loore.org/api/artifacts/versions/12/changes"
    assert out["breadcrumbs"]["values"][0]["data"]["url"] == "https://loore.org/api/nodes/4"


def test_a_request_to_an_address_keeps_only_its_origin():
    """The careful reader (news glean, Save a link) connects to the checked
    address: the path of such a request is the page a person saved, and
    only the origin stays in a breadcrumb. A named host keeps its path."""
    event = {"breadcrumbs": {"values": [
        {"data": {"url": "https://93.184.216.34/2026/an-essay?utm=x"}},
        {"data": {"url": "http://[2606:4700::1111]:80/private/path"}},
        {"data": {"url": "https://api.example.com/v1/messages"}},
    ]}}
    crumbs = _drop_query_strings(event)["breadcrumbs"]["values"]
    assert [c["data"]["url"] for c in crumbs] == [
        "https://93.184.216.34", "http://[2606:4700::1111]:80",
        "https://api.example.com/v1/messages"]


class _Quiet(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def test_log_and_http_breadcrumbs_carry_no_query_strings(monkeypatch):
    """An access-log line (gunicorn logs it at INFO, so it would become a
    breadcrumb) and an outgoing HTTP call, both with a query, before an
    error: the event that reaches Sentry has neither query."""
    before_send = _app_before_send(monkeypatch)
    marker = "-".join(["typed", "search", "words"])
    access_log = logging.getLogger("gunicorn.access")
    saved_level = access_log.level
    access_log.setLevel(logging.INFO)
    server = HTTPServer(("127.0.0.1", 0), _Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    events = []
    app = Flask(__name__)

    @app.route("/api/stream")
    def stream():
        access_log.info('"GET /api/search?q=%s HTTP/1.1" 200', marker)
        urllib.request.urlopen(
            f"http://127.0.0.1:{server.server_port}/x?q={marker}",
            timeout=5).read()
        raise RuntimeError("boom")

    try:
        sentry_sdk.init(dsn="https://key@example.invalid/1",
                        transport=lambda envelope: None,
                        before_send=lambda e, h: events.append(
                            before_send(e, h)),
                        **SENTRY_PRIVACY_OPTIONS)
        # Only this test's breadcrumbs: an HTTP call an earlier test made
        # (an SDK call the network guard refused) stays in the scopes.
        for scope in (sentry_sdk.get_global_scope(),
                      sentry_sdk.get_isolation_scope(),
                      sentry_sdk.get_current_scope()):
            scope.clear_breadcrumbs()
        app.test_client().get("/api/stream")
    finally:
        sentry_sdk.init(dsn=None)
        server.shutdown()
        server.server_close()
        access_log.setLevel(saved_level)

    assert events
    for event in events:
        crumbs = event["breadcrumbs"]["values"]
        http = [c for c in crumbs if c.get("category") == "httplib"]
        assert http and http[0]["data"]["url"].endswith("/x")
        assert not [c for c in crumbs if c.get("category") == "gunicorn.access"]
        assert marker not in json.dumps(event, default=str)
