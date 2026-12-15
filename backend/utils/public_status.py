"""What a page shown before sign-in needs to know about this server
(GET /api/public/status, routes/public_status).

Today one thing: whether the public pages and the Welcome page use the
Beta's wording (BETA_WORDING, config; Peter, 2026-11-24, of the places
that still say Alpha: "yes, this should all change with the Beta
launch"; 2026-12-08: what is meant for the Beta goes live with it, not at
the merge). Off, every page reads as before.

The answer is the same for every caller, signed out or in, approved or
not, and says nothing about any account, so the app's gates let it
through (create_app's block_unapproved_users, approval.BLOCKED_OPEN,
subscriptions._OPEN_EXACT, which the free period's gate reads too).
"""
from flask import current_app

PUBLIC_STATUS_PATH = "/api/public/status"


def is_public_status_request(method, path):
    return method == "GET" and (path.rstrip("/") or "/") == PUBLIC_STATUS_PATH


def beta_wording(config=None):
    """Whether the pages say Beta instead of Alpha (BETA_WORDING)."""
    cfg = config if config is not None else current_app.config
    return bool(cfg.get("BETA_WORDING", False))


def public_status(config=None):
    """GET /api/public/status's answer: the same for everyone."""
    return {"beta_wording": beta_wording(config)}
