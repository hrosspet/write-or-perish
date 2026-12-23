"""Loore's side of the service that makes the private copies
(docs/FIX-COPIES.md, deploy/copies): a few calls over a shared secret.

Only this server talks to the service. Nothing a person wrote goes
through here: their own entries travel from their browser to their copy.
"""
import re

import requests
from flask import current_app

TIMEOUT = 8          # seconds, connect and read each
COMMIT_RE = re.compile(r"[0-9a-f]{40}")


class CopiesError(Exception):
    """The service refused, or did not answer. ``code`` is its word
    ("full", "gone", "not_ready", ...) or "unreachable" / "off"."""

    def __init__(self, code, message="", free_at=None):
        super().__init__(message or code)
        self.code = code
        self.free_at = free_at


def configured():
    config = current_app.config
    return bool(config.get("FIX_COPIES_URL")
                and config.get("FIX_COPIES_SECRET"))


def _call(method, path, body=None, timeout=TIMEOUT):
    if not configured():
        raise CopiesError("off", "FIX_COPIES_URL or FIX_COPIES_SECRET is "
                                 "not set")
    config = current_app.config
    try:
        res = requests.request(
            method, config["FIX_COPIES_URL"] + path, json=body,
            timeout=timeout, allow_redirects=False,
            headers={"Authorization":
                     f"Bearer {config['FIX_COPIES_SECRET']}"})
    except requests.RequestException as e:
        raise CopiesError("unreachable", type(e).__name__) from None
    try:
        data = res.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if res.status_code >= 400:
        raise CopiesError(data.get("error") or f"http_{res.status_code}",
                          data.get("message") or "",
                          free_at=data.get("free_at"))
    return data


def build_version(commit, reviewed_commit):
    return _call("PUT", f"/versions/{commit}",
                 {"reviewed_commit": reviewed_commit})


def version_state(commit):
    return _call("GET", f"/versions/{commit}")


def room(timeout=TIMEOUT):
    """How many more copies can be made now. The service makes none while
    the watch over the copies does not run; that is CopiesError too."""
    said = _call("GET", "/copies", timeout=timeout)
    if (said.get("watch") or {}).get("ok") is False:
        raise CopiesError("not_watching")
    return int(said.get("room") or 0)


def make(service_id, version, provider, seed, ai):
    """*ai* false: no model answers in this copy, and it reaches none."""
    return _call("POST", "/copies", {
        "ai": bool(ai),
        "id": service_id,
        "commit": version.commit,
        "reviewed_commit": version.reviewed_commit,
        "provider": provider,
        "seed": seed,
        "speech": bool(version.needs_microphone),
    })


def status(service_id):
    return _call("GET", f"/copies/{service_id}")


def ticket(service_id, purpose, path="/"):
    body = {"for": purpose}
    if purpose == "enter":
        body["path"] = path or "/"
    return _call("POST", f"/copies/{service_id}/ticket", body)


def erase(service_id):
    return _call("DELETE", f"/copies/{service_id}")
