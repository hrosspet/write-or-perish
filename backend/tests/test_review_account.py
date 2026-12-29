"""The review account: the level "test" and its sign-in
(backend/utils/review_account.py, backend/review_account_cli.py).

Peter, 2026-12-15: "We'd need to create a subscription level: test, that
has no AI usage and can't turn it on", with a review sign-in built into
Loore instead of a shared mailbox. Covered here:

- the gate lets a review account in under every combination of the
  payments and Beta switches, and writes nothing to it;
- no AI: account_allows_ai and its SQL forms leave it out, Default AI
  usage cannot be changed, every flush keeps it None, the main AI routes
  refuse and no provider client is made; a recorded cost caps it;
- everything it saves is private; every refused action (REFUSED, the
  settings, the import size) answers the review account's sentence;
- the clipper connects and saves a page, with no provider call;
- the level is set only by the command: the admin's plan editor, Stripe
  and admin rights never meet it;
- the sign-in: success as an email sign-in, every failure the same
  answer after a hash check, the limits, the switch;
- the command: create, set-code, clear-code, remove, show.

The real app (create_app), sqlite in memory, the celery glue stubbed, as
test_payments_gate.py does.
"""
import os
import re
import sys
from datetime import datetime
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

import pytest  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login  # noqa: E402
from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    APICostLog, ApiToken, ExternalItem, Node, User)
import backend.models as _real_backend_models  # noqa: E402
from backend.utils import review_account  # noqa: E402

FRONTEND_URL = "https://loore.test"
SIGN_IN = "/auth/review-sign-in"


def _affected(k):
    return (k == "flask_login" or k.startswith("backend.routes")
            or k == "backend.models")


@pytest.fixture
def app(monkeypatch):
    stubs = {k: v for k, v in sys.modules.items()
             if k.startswith("backend.") and isinstance(v, MagicMock)}
    for k in stubs:
        del sys.modules[k]
    saved = {k: sys.modules[k] for k in list(sys.modules) if _affected(k)}
    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    for _k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[_k]
    import backend.config as _config
    monkeypatch.setattr(_config.Config, "SQLALCHEMY_DATABASE_URI",
                        "sqlite:///:memory:")
    from backend import create_app
    app = create_app()
    assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite:///:memory:"
    app.config["TESTING"] = True
    app.config["DEPLOY_ENV"] = "testing"
    app.config["FRONTEND_URL"] = FRONTEND_URL
    app.config["REVIEW_SIGNIN_ENABLED"] = True
    import backend.utils.public_cache as public_cache
    monkeypatch.setattr(public_cache, "invalidate_for_user",
                        lambda *a, **k: None)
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
    sys.modules.update(stubs)


@pytest.fixture
def provider_calls(monkeypatch):
    """Every way a request could reach a provider, recorded: the OpenAI
    and Anthropic clients, the completion call, the embedding call."""
    calls = []

    def record(name):
        def made(*args, **kwargs):
            calls.append(name)
            raise AssertionError(f"a provider call was made: {name}")
        return made

    import openai
    monkeypatch.setattr(openai, "OpenAI", record("openai.OpenAI"))
    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", record("anthropic.Anthropic"))
    from backend import llm_providers
    monkeypatch.setattr(llm_providers.LLMProvider, "get_completion",
                        staticmethod(record("get_completion")))
    from backend.utils import embeddings
    monkeypatch.setattr(embeddings, "embed_texts", record("embed_texts"))
    return calls


def _make(username, **kw):
    kw.setdefault("approved", True)
    u = User(username=username, email=f"{username}@example.com", **kw)
    _db.session.add(u)
    _db.session.commit()
    return u


def _reviewer(username="reviewer", **kw):
    """A review account as the command makes it (no code)."""
    kw.setdefault("plan", review_account.TEST_PLAN)
    kw.setdefault("default_ai_usage", "none")
    kw.setdefault("external_content_enabled", True)
    return _make(username, **kw)


def _client(app, user=None, ip="203.0.113.7"):
    c = app.test_client()
    c.environ_base["REMOTE_ADDR"] = ip
    if user is not None:
        with c.session_transaction() as sess:
            sess["_user_id"] = user.get_id()
            sess["_fresh"] = True
    return c


def _call(c, method, url, **kw):
    from flask import g
    g.pop("_login_user", None)
    return getattr(c, method.lower())(url, **kw)


def _refused(res, reason=None):
    body = res.get_json() or {}
    assert res.status_code == 403, (res.status_code, body)
    assert body.get("code") == review_account.REFUSED_CODE, body
    if reason:
        assert body.get("reason") == reason, body


# ── The gate ──────────────────────────────────────────────────────────────

SWITCHES = [(p, f, c) for p in (False, True) for f in (False, True)
            for c in (False, True)]


@pytest.mark.parametrize("payments,free_periods,cohort", SWITCHES)
def test_the_gate_lets_it_in_under_every_switch(app, payments,
                                                free_periods, cohort):
    app.config.update(PAYMENTS_ENABLED=payments,
                      FREE_PERIODS_ENABLED=free_periods, COHORT_V1=cohort)
    user = _reviewer()
    res = _call(_client(app, user), "GET", "/api/external/items")
    assert res.status_code == 200, res.get_json()
    from backend.utils.subscriptions import access_state
    assert access_state(user) == "full"
    _db.session.expire_all()
    user = _db.session.get(User, user.id)
    # Nothing offered to it, nothing moved.
    assert user.free_period_source is None
    assert user.plan == review_account.TEST_PLAN


def test_an_ordinary_account_without_a_subscription_is_still_stopped(app):
    app.config.update(PAYMENTS_ENABLED=True)
    user = _make("plain", plan="free")
    res = _call(_client(app, user), "GET", "/api/external/items")
    assert res.status_code == 402


# ── No AI ─────────────────────────────────────────────────────────────────

def test_account_allows_ai_is_false_whatever_the_setting(app):
    from backend.utils.privacy import account_allows_ai, prefill_refusal
    for value in ("chat", "train", "none"):
        user = User(username=f"r-{value}", plan=review_account.TEST_PLAN,
                    default_ai_usage=value)
        assert account_allows_ai(user) is False
        assert prefill_refusal(user)[0] == "ai_opt_out"
    assert account_allows_ai(User(username="p", default_ai_usage="chat"))


def test_every_flush_keeps_it_none_and_private(app):
    user = _reviewer()
    user.default_ai_usage = "train"
    user.default_privacy_level = "public"
    user.public_sharing_enabled = True
    _db.session.commit()
    _db.session.expire_all()
    user = _db.session.get(User, user.id)
    assert user.default_ai_usage == "none"
    assert user.default_privacy_level == "private"
    assert user.public_sharing_enabled is False


def test_the_sql_forms_leave_it_out(app):
    from backend.utils.privacy import owners_without_ai
    user = _reviewer()
    assert owners_without_ai({user.id}) == {user.id}
    assert user.id not in {u.id for u in User.profile_eligible_query()}


def test_default_ai_usage_cannot_be_changed(app):
    user = _reviewer()
    c = _client(app, user)
    _refused(_call(c, "PUT", "/api/dashboard/user",
                   json={"default_ai_usage": "chat"}), "ai_usage")
    # The value it holds is no change.
    res = _call(c, "PUT", "/api/dashboard/user",
                json={"default_ai_usage": "none", "craft_mode": True})
    assert res.status_code == 200
    _db.session.expire_all()
    assert _db.session.get(User, user.id).default_ai_usage == "none"


def test_a_recorded_cost_caps_it(app):
    from backend.utils.spend import user_is_capped
    user = _reviewer()
    assert user_is_capped(user) is False
    _db.session.add(APICostLog(user_id=user.id, model_id="m",
                               request_type="x", cost_microdollars=1))
    _db.session.commit()
    assert user_is_capped(user) is True
    # An ordinary account's first cost caps nothing.
    other = _make("other")
    _db.session.add(APICostLog(user_id=other.id, model_id="m",
                               request_type="x", cost_microdollars=1))
    _db.session.commit()
    assert user_is_capped(other) is False


def _entry(user, text="A thought.", **kw):
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                ai_usage=kw.pop("ai_usage", "chat"), **kw)
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


def test_the_main_ai_routes_refuse_and_reach_no_provider(app,
                                                         provider_calls):
    """Replies, recording (an entry's and a dictation's), Glean and search
    by meaning are refused by the account's rule; speech and Voice need
    Voice mode, which a review account never has. No provider client is
    made by any of them."""
    app.config["GLEAN_FOR_ALL"] = True
    user = _reviewer(glean_enabled=True)
    node = _entry(user)
    c = _client(app, user)
    by_the_account = [
        ("POST", f"/api/nodes/{node.id}/llm", {"json": {}}),
        ("POST", "/api/nodes/streaming/init", {"json": {}}),
        ("POST", "/api/drafts/streaming/init", {"json": {}}),
        ("POST", f"/api/read/from-node/{node.id}", {"json": {}}),
        ("GET", "/api/search/semantic?q=thought", {}),
    ]
    for method, url, kw in by_the_account:
        res = _call(c, method, url, **kw)
        assert res.status_code == 403, (url, res.status_code, res.get_json())
        error = (res.get_json() or {}).get("error", "")
        assert "AI usage is set to None" in error, (url, error)
    for method, url in (("POST", f"/api/nodes/{node.id}/tts"),
                        ("POST", f"/api/voice/from-node/{node.id}")):
        res = _call(c, method, url, json={})
        assert res.status_code == 403, (url, res.status_code)
    assert user.has_voice_mode is False
    from backend.utils.privacy import speech_allowed
    assert speech_allowed(node, user) is False
    assert provider_calls == []


def test_a_reply_is_refused_by_the_account(app):
    from backend.utils.llm_nodes import reply_refusal
    user = _reviewer()
    node = _entry(user, ai_usage="chat")
    assert reply_refusal(node, user.id) is not None


# ── Private, and the refused actions ──────────────────────────────────────

def test_whatever_it_saves_is_private(app):
    user = _reviewer()
    node = _entry(user, privacy_level="public")
    assert node.privacy_level == "private"
    node.privacy_level = "circles"
    _db.session.commit()
    _db.session.expire_all()
    assert _db.session.get(Node, node.id).privacy_level == "private"
    # Another account's public entry stays public.
    other = _make("writer")
    public = _entry(other, privacy_level="public")
    assert public.privacy_level == "public"


def test_an_entry_cannot_be_made_public(app):
    user = _reviewer()
    node = _entry(user)
    res = _call(_client(app, user), "PUT", f"/api/nodes/{node.id}",
                json={"content": "A thought.", "privacy_level": "public"})
    _refused(res, "public")
    _db.session.expire_all()
    assert _db.session.get(Node, node.id).privacy_level == "private"


def test_every_refused_endpoint_exists(app):
    endpoints = {rule.endpoint for rule in app.url_map.iter_rules()}
    missing = (set(review_account.REFUSED)
               | review_account.IMPORT_ENDPOINTS) - endpoints
    assert not missing, missing


# Every route that writes (POST, PUT, PATCH, DELETE) left open to a review
# account, by reason. With REFUSED and IMPORT_ENDPOINTS this is the
# decision for every such route: a new one fails
# test_every_writing_route_is_decided until it is added to one of them.
ALLOWED = {
    # Its own writing: kept private by every flush; a reply or speech it
    # would ask for is refused by account_allows_ai.
    "own writing": {
        "nodes_bp.create_node", "nodes_bp.update_node",
        "nodes_bp.delete_node", "nodes_bp.add_linked_node",
        "nodes_bp.pin_node", "nodes_bp.unpin_node",
        "nodes_bp.set_thread_name", "drafts_bp.save_draft",
        "drafts_bp.delete_draft", "profile.create_profile",
        "profile.update_profile", "profile.revert_profile",
        "todo.patch_todo", "todo.update_todo", "todo.revert_todo",
        "artifacts.update_artifact", "artifacts.patch_artifact",
        "artifacts.revert_artifact", "artifacts.delete_artifact",
        "artifacts.artifact_viewed", "introductions_bp.put_card",
        "introductions_bp.patch_introduction",
        "introductions_bp.put_message", "introductions_bp.think",
        "intentions_bp.endorse",
        "intentions_bp.delete", "intentions_bp.restore",
        "intentions_bp.keep",
        "prompts.update_prompt",
        "prompts.revert_prompt", "prompts.revert_to_default",
        "prompts.acknowledge_default", "textmode.start_conversation",
        "textmode.add_message", "textmode.continue_from_node",
    },
    # Its own Home page (OWN_HOME_V1): it isn't offered one, and asking a
    # model for a page is refused, so there is none these could act on.
    "own Home page": {
        "own_home.drop_proposal", "own_home.drop_proposals",
        "own_home.keep_proposal", "own_home.agree",
        "own_home.show", "own_home.keep_memory",
        "own_home.use_version", "own_home.ask_question",
    },
    # AI, recording and speech: refused by account_allows_ai (and Voice
    # mode, which a review account never has).
    "AI, refused by the account's rule": {
        "nodes_bp.request_llm_response", "nodes_bp.generate_tts",
        "nodes_bp.init_streaming_transcription",
        "nodes_bp.finalize_streaming_transcription",
        "nodes_bp.upload_audio_chunk", "nodes_bp.init_chunked_upload",
        "nodes_bp.upload_chunk", "nodes_bp.finalize_chunked_upload",
        "nodes_bp.cleanup_chunked_upload", "drafts_bp.init_streaming",
        "drafts_bp.upload_streaming_chunk", "drafts_bp.finalize_streaming",
        "drafts_bp.claim_streaming", "drafts_bp.release_streaming",
        "drafts_bp.keep_streaming_alive",
        "drafts_bp.save_recording_settings",
        "drafts_bp.discard_streaming_draft",
        "drafts_bp.save_streaming_as_node", "drafts_bp.transcribe_remaining",
        "profile.generate_tts", "external_bp.generate_item_tts",
        "voice.create_voice_session", "voice.create_voice_from_node",
        "read.start_read", "read.start_read_from_node", "read.rerun_read",
        "read.start_news_from_node", "read.start_world_risks_from_node",
        "errands.write_note", "errands.set_aside", "errands.edit_note",
        "errands.delete_errand", "errands.write_note_again",
        "errands.answer_questions", "errands.send", "errands.stop",
        "errands.send_again", "errands.fine",
        "todo.apply_todo_draft", "tool_approvals.approve",
        "tool_approvals.reject", "updates_bp.request_draft",
        "import_bp.rebuild_profile_after_import",
        # A live call: its start is refused, and nothing else works
        # without the call the start gives out.
        "call.start", "call.secret", "call.turn", "call.stop",
        "call.entry_audio", "call.end", "call.recording",
        "introductions_bp.start_search", "introductions_bp.draft_message",
    },
    # Saving references, the reason the account exists, and the
    # clipper's one-click connect.
    "references": {
        "external_bp.clip", "external_bp.save_link",
        "external_bp.clipper_connect", "external_bp.clipper_exchange",
        "external_bp.update_item", "external_bp.delete_item",
        "external_bp.mark_item_read", "external_bp.save_glean_pick",
        "external_bp.set_item_feedback", "nodes_bp.set_pick_verdict",
        "nodes_bp.mark_feed_picks_read",
    },
    # Undoing or ending something: nothing goes out.
    "undo": {
        "external_bp.revoke_token", "external_bp.end_share_token",
        "share.delete_share", "share.revoke_share", "referrals_bp.withdraw",
        "introductions_bp.remove_page", "intentions_bp.take_back",
        "share_suggestions.stop_look", "share_suggestions.put_away",
        "share_suggestions.bring_back",
        "dashboard_bp.cancel_email_change",
        "account_deletion_bp.restore", "account_deletion_bp.decline_restore",
        "year.delete", "year.close_message",
        "fix_requests_bp.erase_copy",
    },
    # Its own settings and state (the settings are checked value by value,
    # settings_refusal), answers to Loore's own updates and polls, reading
    # records.
    "own state": {
        "dashboard_bp.update_user", "dashboard_bp.update_timezone",
        "dashboard_bp.empty_notice_seen",
        "dashboard_bp.prepared_notice_seen", "terms_bp.accept_terms",
        "updates_bp.mark_changelog", "updates_bp.mark_notification",
        "updates_bp.save_response", "updates_bp.send_response",
        "updates_bp.decline_poll", "free_period_bp.dismiss_question",
        "cohort_bp.profile_seen", "letter_tracking_bp.letter_events",
        "letter_tracking_bp.reflection_signals", "voice.report_voice_timing",
        "year.line", "year.correct",
    },
    # Circles is off for a review account whatever the server's switch says
    # (circles.circles_enabled): each of these answers 404.
    "circles": {
        "circles_bp.create_circle", "circles_bp.rename_circle",
        "circles_bp.delete_circle", "circles_bp.preview_member",
        "circles_bp.add_member", "circles_bp.remove_member",
        "circles_bp.audience_preview", "circles_bp.add_mute",
        "circles_bp.leave", "circles_bp.leave_preview",
        "circles_bp.remove_mute", "circles_bp.set_thread_tells",
        "circles_bp.thread_shown",
        "nodes_bp.set_node_audience",
    },
    # Signing in and out, as for anyone.
    "sign-in": {
        "auth_bp.magic_link_send", "auth_bp.magic_link_switch_confirm",
        "auth_bp.magic_link_switch_cancel", "auth_bp.invite_choice_continue",
        "auth_bp.invite_choice_cancel", "auth_bp.open_prepared_account",
        "auth_bp.stay_in_this_account", "auth_bp.review_sign_in",
        "auth_bp.sign_out_everywhere",
    },
    # A letter's page acts on the invitation whose link it holds, as for
    # any account.
    "a letter's page": {
        "cohort_invitation_bp.decline_invitation",
        "cohort_invitation_bp.join_waitlist",
        # The answer on an introduction's page: the same.
        "introduction_page_bp.answer_page",
    },
    # No account: the payment provider's and GitHub's calls.
    "webhooks": {"webhooks.github_webhook", "webhooks.stripe_webhook"},
}
# Admin only: a review account is never an admin.
ADMIN_ONLY = ("admin_bp.", "cohort_admin_bp.", "letter_drafts_bp.",
              "prefill_bundles.")


def _writing_endpoints(app):
    return {rule.endpoint for rule in app.url_map.iter_rules()
            if rule.methods & {"POST", "PUT", "PATCH", "DELETE"}}


def test_every_writing_route_is_decided(app):
    writing = _writing_endpoints(app)
    allowed = set().union(*ALLOWED.values())
    undecided = sorted(
        ep for ep in writing
        if ep not in review_account.REFUSED
        and ep not in review_account.IMPORT_ENDPOINTS
        and ep not in allowed and not ep.startswith(ADMIN_ONLY))
    assert not undecided, (
        "Decide for a review account (utils/review_account.REFUSED, or "
        f"ALLOWED here with the reason): {undecided}")
    assert not allowed & set(review_account.REFUSED)
    assert allowed <= writing, sorted(allowed - writing)


def test_admin_routes_refuse_a_review_account(app):
    user = _reviewer()
    c = _client(app, user)
    for ep in sorted(e for e in _writing_endpoints(app)
                     if e.startswith(ADMIN_ONLY)):
        url, methods = _url_for(app, ep)
        res = _call(c, methods[0], url, json={})
        assert res.status_code in (403, 404), (ep, res.status_code)


def _url_for(app, endpoint):
    adapter = app.url_map.bind("localhost")
    for rule in app.url_map.iter_rules(endpoint):
        values = {arg: 1 if type(conv).__name__ == "IntegerConverter"
                  else "x" for arg, conv in rule._converters.items()}
        methods = sorted(rule.methods - {"HEAD", "OPTIONS"})
        return adapter.build(endpoint, values, method=methods[0]), methods
    raise AssertionError(endpoint)


def test_every_refused_action_answers_the_sentence(app):
    user = _reviewer()
    c = _client(app, user)
    for endpoint, (methods, reason) in review_account.REFUSED.items():
        url, allowed = _url_for(app, endpoint)
        for method in methods or allowed:
            res = _call(c, method, url, json={})
            if url.startswith("/api"):
                _refused(res, reason)
            else:
                assert res.status_code == 302, endpoint
                assert "x_login=review_account" in res.headers["Location"]


def test_an_ordinary_account_is_not_refused(app):
    user = _make("plain")
    c = _client(app, user)
    res = _call(c, "POST", "/api/external/tokens", json={})
    assert (res.get_json() or {}).get("code") != review_account.REFUSED_CODE


@pytest.mark.parametrize("body,reason", [
    ({"username": "someone_else"}, "identity"),
    ({"public_sharing_enabled": True}, "public"),
    ({"default_privacy_level": "public"}, "public"),
    ({"default_privacy_level": "circles"}, "public"),
])
def test_settings_it_may_not_change(app, body, reason):
    user = _reviewer()
    _refused(_call(_client(app, user), "PUT", "/api/dashboard/user",
                   json=body), reason)
    _db.session.expire_all()
    assert _db.session.get(User, user.id).username == "reviewer"


def test_settings_it_may_change(app):
    user = _reviewer()
    res = _call(_client(app, user), "PUT", "/api/dashboard/user",
                json={"username": "reviewer", "craft_mode": True,
                      "default_privacy_level": "private",
                      "public_sharing_enabled": False})
    assert res.status_code == 200, res.get_json()


def test_a_large_import_is_refused_a_small_one_is_not(app):
    user = _reviewer()
    c = _client(app, user)
    big = b"x" * (review_account.REVIEW_IMPORT_MAX_BYTES + 1)
    _refused(_call(c, "POST", "/api/import/chatgpt/analyze", data=big,
                   content_type="application/octet-stream"), "import")
    res = _call(c, "POST", "/api/import/chatgpt/analyze", data=b"{}",
                content_type="application/octet-stream")
    assert (res.get_json() or {}).get("code") != review_account.REFUSED_CODE


def test_tokens_other_than_the_clippers_are_refused(app):
    user = _reviewer()
    c = _client(app, user)
    _refused(_call(c, "POST", "/api/external/tokens", json={}), "tokens")
    _refused(_call(c, "POST", "/api/external/share-token", json={}),
             "tokens")
    assert ApiToken.query.count() == 0


def test_connect_x_from_the_callback_is_refused(app):
    from flask import session
    from backend.routes import auth
    user = _reviewer()
    with app.test_request_context("/auth/login"):
        session["x"] = 1
        res = auth._connect_x(user, "999", "somebody")
    assert "x_login=review_account" in res.headers["Location"]
    _db.session.expire_all()
    assert _db.session.get(User, user.id).twitter_id is None


def test_it_is_no_signup_for_the_admin_email(app):
    from backend.utils.approval import signup_notice_due
    _make("root", is_admin=True)
    assert signup_notice_due(_reviewer()) is None


# ── The clipper ───────────────────────────────────────────────────────────

def test_the_clipper_connects_and_saves_a_page(app, provider_calls):
    import base64
    import hashlib
    from backend.utils import clipper_connect as connect
    user = _reviewer()
    c = _client(app, user)
    verifier = base64.urlsafe_b64encode(
        hashlib.sha256(b"review-verifier").digest()).rstrip(b"=").decode()
    res = _call(c, "POST", "/api/external/clipper/connect",
                json={"challenge": connect.challenge_of(verifier)})
    assert res.status_code == 201, res.get_json()
    code = res.get_json()["code"]
    res = _call(app.test_client(), "POST", "/api/external/clipper/exchange",
                json={"code": code, "verifier": verifier})
    assert res.status_code in (200, 201), res.get_json()
    token = res.get_json()["token"]
    res = _call(app.test_client(), "POST", "/api/external/clip",
                headers={"Authorization": f"Bearer {token}"},
                json={"url": "https://example.com/a-page", "title": "A page",
                      "content": "The page's text."})
    assert res.status_code == 201, res.get_json()
    assert ExternalItem.query.filter_by(user_id=user.id).count() == 1
    assert provider_calls == []


# ── Where the level comes from ────────────────────────────────────────────

def test_the_admins_plan_editor_neither_sets_nor_removes_it(app):
    admin = _make("root", is_admin=True)
    plain = _make("plain")
    user = _reviewer()
    c = _client(app, admin)
    res = _call(c, "PUT", f"/api/admin/users/{plain.id}/update_plan",
                json={"plan": "test"})
    assert res.status_code == 400
    res = _call(c, "PUT", f"/api/admin/users/{user.id}/update_plan",
                json={"plan": "pro"})
    assert res.status_code == 409
    _db.session.expire_all()
    assert _db.session.get(User, user.id).plan == review_account.TEST_PLAN
    assert _db.session.get(User, plain.id).plan != review_account.TEST_PLAN


def test_never_together_with_admin_rights(app):
    user = _reviewer()
    with pytest.raises(ValueError):
        user.is_admin = True
    _db.session.rollback()
    admin = _make("root", is_admin=True)
    with pytest.raises(ValueError):
        admin.plan = review_account.TEST_PLAN
    _db.session.rollback()


def test_stripe_never_writes_the_plan():
    import inspect
    from backend.routes import webhooks
    from backend.utils import stripe_billing
    for module in (stripe_billing, webhooks):
        assert not re.search(r"\.plan\s*=[^=]", inspect.getsource(module))


# ── The sign-in ───────────────────────────────────────────────────────────

def _with_code(username="reviewer", **kw):
    user = _reviewer(username, **kw)
    code = review_account.set_code(user)
    return user, code


def _sign_in(c, username, code, **kw):
    return _call(c, "POST", SIGN_IN,
                 json={"username": username, "code": code}, **kw)


def test_switch_off_answers_404(app):
    app.config["REVIEW_SIGNIN_ENABLED"] = False
    user, code = _with_code()
    c = _client(app)
    assert _call(c, "GET", SIGN_IN).status_code == 404
    assert _sign_in(c, "reviewer", code).status_code == 404
    app.config["REVIEW_SIGNIN_ENABLED"] = True
    assert _call(c, "GET", SIGN_IN).status_code == 200


def test_the_right_code_signs_in_as_an_email_sign_in_does(app):
    user, code = _with_code()
    assert len(code) >= 24
    c = _client(app)
    res = _sign_in(c, "Reviewer", code)
    assert res.status_code == 200, res.get_json()
    # References, where the clipper's clips arrive (Peter, 2026-12-17).
    assert res.get_json() == {"redirect": f"{FRONTEND_URL}/references"}
    cookies = " ".join(res.headers.getlist("Set-Cookie"))
    assert "remember_token=" in cookies and "session=" in cookies
    me = _call(c, "GET", "/api/dashboard/?profile=0")
    assert me.status_code == 200
    assert me.get_json()["user"]["username"] == "reviewer"
    # The terms dialog as usual.
    assert me.get_json()["user"]["accepted_terms_at"] is None
    _db.session.expire_all()
    user = _db.session.get(User, user.id)
    assert user.review_signed_in_at is not None
    assert user.last_seen_at is not None


@pytest.mark.parametrize("payments,free_periods,cohort", SWITCHES)
def test_it_lands_on_references_and_nothing_sends_it_elsewhere(
        app, payments, free_periods, cohort):
    """Peter, 2026-12-17: the review sign-in goes "right to /references",
    for the clipper's reviewer. Between the sign-in and the page the web
    reads the account: only the terms dialog, over the page, comes first;
    no waiting screen, subscribe page, free period dialog or question
    takes the person elsewhere, under any switch. Everything References
    loads on opening answers the review account."""
    app.config.update(PAYMENTS_ENABLED=payments,
                      FREE_PERIODS_ENABLED=free_periods, COHORT_V1=cohort)
    _, code = _with_code()
    c = _client(app)
    res = _sign_in(c, "reviewer", code)
    assert res.get_json() == {
        "redirect": f"{FRONTEND_URL}{review_account.LANDING_PATH}"}
    assert review_account.LANDING_PATH == "/references"
    me = _call(c, "GET", "/api/dashboard/?profile=0").get_json()["user"]
    assert me["approved"] is True
    assert me["terms_up_to_date"] is False
    assert me.get("free_period") is None
    assert (me.get("subscription") or {}).get("state") != "none"
    for url in ("/api/external/items?sort=saved&page=1&per_page=20",
                "/api/external/items?per_page=1",
                "/api/external/twitter/status", "/api/external/tokens"):
        assert _call(c, "GET", url).status_code == 200, url


def test_signing_in_ends_another_accounts_sign_in_here(app):
    other = _make("someone")
    user, code = _with_code()
    c = _client(app, other)
    assert _sign_in(c, "reviewer", code).status_code == 200
    me = _call(c, "GET", "/api/dashboard/?profile=0")
    assert me.get_json()["user"]["username"] == "reviewer"


def test_every_failure_gets_one_answer_after_a_hash_check(app, monkeypatch):
    checks = []
    real = review_account.check_password_hash

    def counted(stored, code):
        checks.append(stored)
        return real(stored, code)
    monkeypatch.setattr(review_account, "check_password_hash", counted)
    user, code = _with_code()
    plain = _make("plain")
    # Not a review account, even holding a code's hash.
    plain.review_code_hash = review_account.hash_code(code)
    _with_code("nocode")
    nocode = User.query.filter_by(username="nocode").first()
    review_account.clear_code(nocode)
    _, waiting_code = _with_code("waiting")
    waiting = User.query.filter_by(username="waiting").first()
    waiting.approved = False
    _db.session.commit()
    cases = [("reviewer", "wrong-" + code), ("nobody", code),
             ("plain", code), ("nocode", code), ("waiting", waiting_code)]
    answers = []
    for i, (name, typed) in enumerate(cases):
        c = _client(app, ip=f"198.51.100.{i + 1}")
        res = _sign_in(c, name, typed)
        answers.append((res.status_code, res.get_json()))
    assert answers == [(401, {"error": review_account.SIGN_IN_FAILED})] * 5
    assert len(checks) == 5


def test_a_signed_in_review_account_cannot_be_reached_by_a_wrong_code(app):
    user, code = _with_code()
    c = _client(app)
    assert _sign_in(c, "reviewer", code[:-1] + "!").status_code == 401
    assert _call(c, "GET", "/api/dashboard/?profile=0").status_code == 401


def test_a_form_post_is_refused(app):
    _, code = _with_code()
    res = _call(_client(app), "POST", SIGN_IN,
                data={"username": "reviewer", "code": code})
    assert res.status_code == 415


def test_an_empty_field_is_400(app):
    res = _sign_in(_client(app), "reviewer", "")
    assert res.status_code == 400


def test_the_client_limit(app):
    _, code = _with_code()
    c = _client(app, ip="192.0.2.10")
    most = review_account.SIGN_IN_CLIENT_LIMITS[0][1]
    for i in range(most):
        assert _sign_in(c, f"name{i}", "wrong").status_code == 401
    res = _sign_in(c, "reviewer", code)
    assert res.status_code == 429
    assert res.get_json() == {"error": review_account.SIGN_IN_WAIT}
    # Another client is not held.
    assert _sign_in(_client(app, ip="192.0.2.11"), "reviewer",
                    code).status_code == 200


def test_other_clients_attempts_never_hold_the_right_code(app):
    """Failed attempts at the account's username from one address, past
    that address's limits, leave the right code from another address
    working: there is no limit per username."""
    _, code = _with_code()
    c = _client(app, ip="192.0.2.20")
    most = review_account.SIGN_IN_CLIENT_LIMITS[-1][1]
    for _ in range(most + 5):
        assert _sign_in(c, "REVIEWER", "wrong").status_code in (401, 429)
    assert _sign_in(c, "reviewer", "wrong").status_code == 429
    res = _sign_in(_client(app, ip="198.51.100.200"), "reviewer", code)
    assert res.status_code == 200, res.get_json()


def test_attempts_are_logged_without_the_code(app, caplog):
    import logging
    _, code = _with_code()
    with caplog.at_level(logging.INFO, logger="backend.routes.auth"):
        _sign_in(_client(app), "reviewer", "wrong-code-xyz")
        _sign_in(_client(app), "reviewer", code)
    text = caplog.text
    assert "Review sign-in refused from 203.0.113.7" in text
    assert "Review sign-in of user" in text
    assert code not in text and "wrong-code-xyz" not in text


def test_a_new_code_ends_the_sign_ins_made_with_the_old_one(app):
    user, code = _with_code()
    c = _client(app)
    assert _sign_in(c, "reviewer", code).status_code == 200
    review_account.set_code(_db.session.get(User, user.id))
    assert _call(c, "GET", "/api/dashboard/?profile=0").status_code == 401
    assert _sign_in(_client(app, ip="192.0.2.99"), "reviewer",
                    code).status_code == 401


# ── The command ───────────────────────────────────────────────────────────

def _cli(app, *args):
    result = app.test_cli_runner().invoke(args=["review-account", *args])
    return result


def test_create_makes_a_review_account(app):
    res = _cli(app, "create", "--username", "store_review",
               "--email", "Review@Example.com")
    assert res.exit_code == 0, res.output
    user = User.query.filter_by(username="store_review").first()
    assert user.plan == review_account.TEST_PLAN
    assert user.approved is True
    assert user.email == "review@example.com"
    assert user.default_ai_usage == "none"
    assert user.default_privacy_level == "private"
    assert user.external_content_enabled is True
    assert user.accepted_terms_at is None
    assert user.review_code_hash is None


def test_create_turns_an_empty_account_into_one(app):
    _make("empty", accepted_terms_at=datetime.utcnow())
    res = _cli(app, "create", "--username", "empty",
               "--email", "empty@example.com")
    assert res.exit_code == 0, res.output
    _db.session.expire_all()
    user = User.query.filter_by(username="empty").first()
    assert user.plan == review_account.TEST_PLAN
    assert user.accepted_terms_at is None


@pytest.mark.parametrize("setup,why", [
    ("content", "it has content"),
    ("admin", "it is an admin account"),
    ("x", "it signs in with X"),
    ("bookmarks", "it has an X bookmarks connection"),
])
def test_create_refuses_an_account_with_content_or_admin(app, setup, why):
    from backend.models import ExternalAccount
    user = _make("taken", is_admin=(setup == "admin"),
                 twitter_id=("123" if setup == "x" else None))
    if setup == "content":
        _entry(user)
    if setup == "bookmarks":
        _db.session.add(ExternalAccount(user_id=user.id, provider="twitter",
                                        external_user_id="456"))
        _db.session.commit()
    res = _cli(app, "create", "--username", "taken",
               "--email", "taken@example.com")
    assert res.exit_code != 0
    assert why in res.output
    _db.session.expire_all()
    assert User.query.filter_by(
        username="taken").first().plan != review_account.TEST_PLAN


def test_create_refuses_a_bad_email_and_two_accounts(app):
    assert _cli(app, "create", "--username", "a",
                "--email", "not-an-address").exit_code != 0
    _make("one")
    _make("two")
    res = _cli(app, "create", "--username", "one",
               "--email", "two@example.com")
    assert res.exit_code != 0 and "two different accounts" in res.output


def test_set_code_prints_it_once_and_keeps_its_hash(app):
    from werkzeug.security import check_password_hash
    user = _reviewer()
    token_before = user.session_token
    _db.session.add(ApiToken(user_id=user.id, name="clip",
                             token_hash="h" * 64, prefix="loore_x"))
    _db.session.commit()
    res = _cli(app, "set-code", "--username", "reviewer")
    assert res.exit_code == 0, res.output
    code = [line for line in res.output.splitlines()
            if re.fullmatch(r"[A-Za-z0-9_-]{24,}", line)][0]
    _db.session.expire_all()
    user = _db.session.get(User, user.id)
    assert code not in (user.review_code_hash or "")
    assert check_password_hash(user.review_code_hash, code)
    assert user.session_token != token_before
    assert ApiToken.query.filter_by(revoked_at=None).count() == 0
    shown = _cli(app, "show", "--username", "reviewer").output
    assert code not in shown and "code: set" in shown


def test_set_code_refuses_an_ordinary_account(app):
    _make("plain")
    res = _cli(app, "set-code", "--username", "plain")
    assert res.exit_code != 0 and "not a review account" in res.output


def test_clear_code_ends_the_sign_ins(app):
    user, code = _with_code()
    c = _client(app)
    assert _sign_in(c, "reviewer", code).status_code == 200
    res = _cli(app, "clear-code", "--username", "reviewer")
    assert res.exit_code == 0, res.output
    _db.session.expire_all()
    assert _db.session.get(User, user.id).review_code_hash is None
    assert _call(c, "GET", "/api/dashboard/?profile=0").status_code == 401
    assert _sign_in(_client(app, ip="192.0.2.98"), "reviewer",
                    code).status_code == 401


def test_remove_ends_the_level_waiting_for_approval(app):
    user, code = _with_code()
    res = _cli(app, "remove", "--username", "reviewer")
    assert res.exit_code == 0, res.output
    _db.session.expire_all()
    user = _db.session.get(User, user.id)
    assert user.plan == "free"
    assert user.approved is False
    assert user.review_code_hash is None
    assert user.default_ai_usage == "none"
    assert _cli(app, "remove", "--username", "reviewer").exit_code != 0


def test_show(app):
    _reviewer()
    res = _cli(app, "show", "--username", "reviewer")
    assert res.exit_code == 0
    assert "level: test (review account)" in res.output
    assert "code: none" in res.output
    assert "last review sign-in: never" in res.output
