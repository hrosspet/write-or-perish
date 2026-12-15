"""Tests for the nightly external-references digest rebuild.

The digest is ONE LLM call over the user's whole saved corpus, so it must
fire once a night per user — not once per saved reference. Riding
individual saves cost $26 in a single day of clipping (30 rebuilds x
~77k input tokens on a flagship model), which is what this gate prevents.

Covers: the staleness definition, the direct path's not-stale skip and
corpus-state timestamp, the nightly batch submit (own-night gate, one
request however many references arrived, no double-submit while a batch
is pending) and the collector (batch pricing, corpus-state timestamp,
failed items left stale, stuck batches abandoned). LLM/batch/celery glue
stubbed.
"""
import os
import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")

sys.modules.setdefault("celery", MagicMock())
sys.modules.setdefault("celery.utils", MagicMock())
sys.modules.setdefault("celery.utils.log", MagicMock())
sys.modules.setdefault("celery.result", MagicMock())

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    APICostLog, ExternalDigestBatchJob, ExternalItem, User, UserArtifact,
)


def _make_app():
    from backend.config import Config
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["ANTHROPIC_API_KEY"] = "fake-key"
    # The account's own models: Opus 5 for an account without a
    # preference, GPT-6 Astra for an OpenAI one.
    app.config["DEFAULT_LLM_MODEL"] = "claude-opus-5"
    app.config["SUPPORTED_MODELS"] = {
        "claude-opus-5": {
            "provider": "anthropic",
            "api_model": "claude-opus-5-20260101",
            "input_price_per_mtok": 5.0,
            "output_price_per_mtok": 25.0,
        },
        "gpt-6-astra": {
            "provider": "openai",
            "api_model": "gpt-6-astra",
            "input_price_per_mtok": 10.0,
            "output_price_per_mtok": 50.0,
        },
        # The digest's models, with their real entries (prices included).
        "claude-sonnet-5.5": Config.SUPPORTED_MODELS["claude-sonnet-5.5"],
        "gpt-6.2-sol": Config.SUPPORTED_MODELS["gpt-6.2-sol"],
    }
    app.config["DIGEST_MODEL_ANTHROPIC"] = "claude-sonnet-5.5"
    app.config["DIGEST_MODEL_OPENAI"] = "gpt-6.2-sol"
    app.config["DIGEST_MAX_PROMPT_TOKENS"] = Config.DIGEST_MAX_PROMPT_TOKENS
    _db.init_app(app)
    return app


# Import the REAL digest module against an identity-decorator celery stub
# and our test flask_app (mirrors test_bookmark_nightly_sync.py).
_app = _make_app()
_celery_stub = MagicMock()
_celery_stub.celery.task = lambda *a, **k: (lambda fn: fn)
_celery_stub.flask_app = _app


def _import_real_digest_module():
    import importlib
    glue = ("backend.celery_app", "backend.tasks.external_digest")
    saved = {k: sys.modules.get(k) for k in glue}
    sys.modules["backend.celery_app"] = _celery_stub
    sys.modules.pop("backend.tasks.external_digest", None)
    try:
        mod = importlib.import_module("backend.tasks.external_digest")
        if isinstance(mod, MagicMock):
            sys.modules.pop("backend.tasks.external_digest", None)
            mod = importlib.import_module("backend.tasks.external_digest")
        return mod
    finally:
        for _k, _v in saved.items():
            if _v is None:
                sys.modules.pop(_k, None)
            else:
                sys.modules[_k] = _v


_digest = _import_real_digest_module()
assert not isinstance(_digest, MagicMock)


class _FakeSelf:
    def update_state(self, *args, **kwargs):
        pass

    def retry(self, exc=None, **kwargs):
        raise exc or AssertionError("retry")


@pytest.fixture
def app(monkeypatch):
    saved_flask_app = _digest.flask_app
    _digest.flask_app = _app
    # The collector's listing of batch statuses (llm_batch.list_batches)
    # shows nothing: each pending batch is read on its own, through the
    # stand-ins each test installs. A test of the listing replaces it.
    monkeypatch.setattr(_digest, "list_batches",
                        lambda wanted, keys, oldest=None: {})
    with _app.app_context():
        _db.create_all()
        # In use: an account nobody used for a month is paused (#647).
        user = User(username="tester", last_seen_at=datetime.utcnow(),
                    external_content_enabled=True)
        _db.session.add(user)
        _db.session.commit()
        yield _app
        _db.session.remove()
        _db.drop_all()
    _digest.flask_app = saved_flask_app


def _tz_at_hour(target_hour):
    """An IANA zone whose CURRENT local hour == target_hour, built from the
    fixed-offset Etc/GMT zones (POSIX-inverted signs: Etc/GMT+5 = UTC-5)."""
    x = (datetime.utcnow().hour - target_hour) % 24
    return f"Etc/GMT+{x}" if x <= 12 else f"Etc/GMT-{24 - x}"


def _mk_item(user_id, external_id="1", fetched_at=None):
    item = ExternalItem(
        user_id=user_id, source="web_clip", external_id=external_id,
        url=f"https://example.com/{external_id}", title="A page",
        fetched_at=fetched_at or datetime.utcnow(),
    )
    item.set_content("something worth returning to")
    _db.session.add(item)
    _db.session.commit()
    return item


def _mk_digest(user_id, created_at=None):
    artifact = UserArtifact(
        user_id=user_id, kind=_digest.DIGEST_KIND,
        title=_digest.DIGEST_TITLE, generated_by="claude-opus-5",
        created_at=created_at or datetime.utcnow(),
    )
    artifact.set_content("# Topics")
    _db.session.add(artifact)
    _db.session.commit()
    return artifact


def _stub_llm(monkeypatch, on_call=None):
    calls = []

    def fake_completion(model_id, messages, api_keys, **kwargs):
        calls.append({"model_id": model_id, "messages": messages})
        if on_call is not None:
            on_call()
        return {"content": "# Topics\n- one", "input_tokens": 100,
                "output_tokens": 20}
    monkeypatch.setattr(_digest.LLMProvider, "get_completion",
                        staticmethod(fake_completion))
    return calls


def test_digest_is_stale_only_while_the_corpus_is_ahead(app):
    uid = User.query.first().id
    assert _digest.digest_is_stale(uid) is False  # nothing saved yet

    _mk_item(uid, "a", fetched_at=datetime.utcnow() - timedelta(hours=2))
    assert _digest.digest_is_stale(uid) is True  # never digested

    _mk_digest(uid, created_at=datetime.utcnow() - timedelta(hours=1))
    assert _digest.digest_is_stale(uid) is False

    _mk_item(uid, "b")  # a fresh clip
    assert _digest.digest_is_stale(uid) is True


def _mk_link_without_text(user_id, external_id, fetched_at=None):
    """A link Save a link kept when Loore could not read the page."""
    item = ExternalItem(
        user_id=user_id, source="web_clip", external_id=external_id,
        url=f"https://example.com/{external_id}", title="A paid article",
        fetched_at=fetched_at or datetime.utcnow(),
    )
    item.set_content("")
    _db.session.add(item)
    _db.session.commit()
    return item


def test_links_without_text_are_no_corpus(app, monkeypatch):
    """A saved link without text is not counted in the header, does not
    make the digest due, and an account whose only references are such
    links gets no digest request at all."""
    night_tz = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    user = User.query.first()
    user.timezone = night_tz
    _db.session.commit()
    _mk_link_without_text(user.id, "e1")
    _mk_link_without_text(user.id, "e2")
    assert _digest.digest_is_stale(user.id) is False
    assert _digest._render_digest_prompt(user.id) is None
    submitted = _stub_batch_submit(monkeypatch)
    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 0}
    assert submitted == []
    calls = _stub_llm(monkeypatch)
    assert _digest.rebuild_external_digest(
        _FakeSelf(), user.id, force=True)["status"] == "no_items"
    assert calls == []

    # With one readable reference: due, and the header counts it alone,
    # though the links without text are newer.
    _mk_item(user.id, "r1", fetched_at=datetime.utcnow() - timedelta(hours=3))
    _mk_digest(user.id, created_at=datetime.utcnow() - timedelta(hours=2))
    assert _digest.digest_is_stale(user.id) is False
    _mk_link_without_text(user.id, "e3")
    assert _digest.digest_is_stale(user.id) is False
    rendered = _digest._render_digest_prompt(user.id)
    assert (rendered.total, rendered.listed) == (1, 1)
    assert "The corpus holds 1 saved items; ALL of them" in rendered.prompt


def test_rebuild_skips_a_current_digest_without_calling_the_model(
        app, monkeypatch):
    """The expensive call is the whole point of the gate: a re-dispatch
    for an unchanged corpus must cost nothing."""
    uid = User.query.first().id
    _mk_item(uid, "a", fetched_at=datetime.utcnow() - timedelta(hours=2))
    _mk_digest(uid, created_at=datetime.utcnow() - timedelta(hours=1))
    calls = _stub_llm(monkeypatch)

    assert _digest.rebuild_external_digest(
        _FakeSelf(), uid) == {"status": "not_stale"}
    assert calls == []
    assert APICostLog.query.count() == 0

    # force=True is the escape hatch for a manual rebuild.
    result = _digest.rebuild_external_digest(_FakeSelf(), uid, force=True)
    assert result["status"] == "ok"
    assert len(calls) == 1


def test_rebuild_uses_the_digest_model_of_the_default_models_provider(
        app, monkeypatch):
    """Users without a preferred_model are on DEFAULT_LLM_MODEL's
    provider — the config key. (LLM_NAME is only the env var it reads
    from, and asking config for it yielded None, i.e. no model at all.)
    The digest runs on that provider's digest model (2026-11-24), not on
    the default model itself."""
    uid = User.query.first().id
    _mk_item(uid, "a")
    calls = _stub_llm(monkeypatch)

    result = _digest.rebuild_external_digest(_FakeSelf(), uid)
    assert result["status"] == "ok"
    assert calls[0]["model_id"] == "claude-sonnet-5.5"
    artifact = UserArtifact.latest_for(uid, _digest.DIGEST_KIND)
    assert artifact.generated_by == "claude-sonnet-5.5"
    log = APICostLog.query.one()
    assert (log.request_type, log.model_id) == (
        "external_digest", "claude-sonnet-5.5")


def test_rebuild_stamps_the_corpus_state_not_the_finish_time(
        app, monkeypatch):
    """An item saved DURING a rebuild isn't in that digest, so it must
    still read as stale afterwards — otherwise it is never digested."""
    uid = User.query.first().id
    _mk_item(uid, "a")
    _stub_llm(monkeypatch, on_call=lambda: _mk_item(uid, "mid-flight"))

    assert _digest.rebuild_external_digest(_FakeSelf(), uid)["status"] == "ok"
    assert _digest.digest_is_stale(uid) is True


def test_rebuild_does_not_retry_an_account_failure(app, monkeypatch):
    """A rebuild refused for an account reason (#369) is not re-queued:
    it fails the same way until someone fixes the account, and the
    provider module has already alerted the admin. Any other failure is
    still retried."""
    class AccountError(RuntimeError):
        pass

    monkeypatch.setattr(_digest, "ProviderAccountError", AccountError)
    uid = User.query.first().id
    _mk_item(uid, "a")
    retried = []

    class _RecordingSelf(_FakeSelf):
        def retry(self, exc=None, **kwargs):
            retried.append(exc)
            raise exc

    def refuse(model_id, messages, api_keys, **kwargs):
        raise AccountError("AI replies are temporarily unavailable.")
    monkeypatch.setattr(_digest.LLMProvider, "get_completion",
                        staticmethod(refuse))
    with pytest.raises(AccountError):
        _digest.rebuild_external_digest(_RecordingSelf(), uid)
    assert retried == []

    def overloaded(model_id, messages, api_keys, **kwargs):
        raise RuntimeError("overloaded")
    monkeypatch.setattr(_digest.LLMProvider, "get_completion",
                        staticmethod(overloaded))
    with pytest.raises(RuntimeError):
        _digest.rebuild_external_digest(_RecordingSelf(), uid)
    assert len(retried) == 1


def _sent_custom_id(user_id):
    """The custom_id of the user's newest digest request: each carries a
    token of its own after the account's id (external_digest._custom_id)."""
    job = max((j for j in ExternalDigestBatchJob.query.all()
               if any(i["user_id"] == user_id for i in j.items)),
              key=lambda j: j.id)
    custom_id = next(i["custom_id"] for i in job.items
                     if i["user_id"] == user_id)
    assert custom_id.startswith(f"external-digest-{user_id}-")
    return custom_id


def _sent_users(submitted):
    """The user ids of the requests a stubbed batch_submit received."""
    return [r["user_id"] for call in submitted
            for reqs in call.values() for r in reqs]


def _stub_batch_submit(monkeypatch, batch_id="batch_1"):
    """batch_submit stand-in: records what was submitted and answers with
    one batch id per provider key, the way llm_batch keys them."""
    submitted = []

    def fake_submit(requests_by_provider, api_keys, phase=None, tag=None):
        submitted.append(requests_by_provider)
        ids = {}
        for provider, reqs in requests_by_provider.items():
            if provider == "anthropic":
                ids["anthropic"] = f"{batch_id}-anthropic"
            else:
                for req in reqs:
                    key = f"openai:{req['api_model']}"
                    ids[key] = f"{batch_id}-{req['api_model']}"
        return ids
    monkeypatch.setattr(_digest, "batch_submit", fake_submit)
    return submitted


def test_nightly_sweep_submits_one_batch_request_per_stale_user_in_their_night(
        app, monkeypatch):
    """However many references arrived during the day, the user's corpus
    is one batch request — only while it is night where they are, and
    never while a batch of theirs is still pending."""
    night_tz = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    day_tz = _tz_at_hour((_digest.NIGHTLY_DIGEST_LOCAL_HOUR + 12) % 24)

    night_user = User.query.first()
    night_user.timezone = night_tz
    seen = datetime.utcnow()
    day_user = User(username="daytime", timezone=day_tz, last_seen_at=seen,
                    external_content_enabled=True)
    current_user_ = User(username="unchanged", timezone=night_tz,
                         last_seen_at=seen, external_content_enabled=True)
    quiet_user = User(username="no-references", timezone=night_tz,
                      last_seen_at=seen, external_content_enabled=True)
    in_flight_user = User(username="already-submitted", timezone=night_tz,
                          last_seen_at=seen, external_content_enabled=True)
    oai_user = User(username="openai-user", timezone=night_tz,
                    preferred_model="gpt-6-astra", last_seen_at=seen,
                    external_content_enabled=True)
    _db.session.add_all([day_user, current_user_, quiet_user,
                         in_flight_user, oai_user])
    _db.session.commit()

    for i in range(20):  # a day of clipping
        _mk_item(night_user.id, f"clip-{i}")
    _mk_item(day_user.id, "d1")
    _mk_item(current_user_.id, "c1",
             fetched_at=datetime.utcnow() - timedelta(hours=3))
    _mk_digest(current_user_.id,
               created_at=datetime.utcnow() - timedelta(hours=2))
    _mk_item(in_flight_user.id, "f1")
    _db.session.add(ExternalDigestBatchJob(
        provider_key="anthropic", batch_id="older", items=[{
            "custom_id": f"external-digest-{in_flight_user.id}",
            "user_id": in_flight_user.id, "model_id": "claude-opus-5",
            "corpus_at": datetime.utcnow().isoformat(), "total_items": 1,
        }]))
    _mk_item(oai_user.id, "o1")
    _db.session.commit()

    submitted = _stub_batch_submit(monkeypatch)
    result = _digest.sweep_external_digests()
    assert result == {"status": "ok", "submitted": 2}

    # One request per user, each its own batch (Peter, 2026-11-25: "make
    # it prepare and send the batch request one at a time").
    assert len(submitted) == 2
    assert all(len(reqs) == 1 for call in submitted
               for reqs in call.values())
    by_provider = {provider: reqs for call in submitted
                   for provider, reqs in call.items()}
    assert [r["custom_id"] for r in by_provider["anthropic"]] == [
        _sent_custom_id(night_user.id)]
    assert [r["custom_id"] for r in by_provider["openai"]] == [
        _sent_custom_id(oai_user.id)]
    prompt = by_provider["anthropic"][0]["messages"][0]["content"]
    assert "The corpus holds 20 saved items" in prompt
    # Each on its provider's digest model (2026-11-24).
    assert by_provider["anthropic"][0]["model_id"] == "claude-sonnet-5.5"
    assert by_provider["openai"][0]["api_model"] == "gpt-6.2-sol"

    # Each provider batch persisted with its own routing metadata.
    jobs = {j.provider_key: j for j in ExternalDigestBatchJob.query.filter_by(
        status="pending").all() if j.batch_id != "older"}
    assert set(jobs) == {"anthropic", "openai:gpt-6.2-sol"}
    assert jobs["anthropic"].items[0]["user_id"] == night_user.id
    assert jobs["openai:gpt-6.2-sol"].items[0]["model_id"] == "gpt-6.2-sol"

    # Nothing is billed at submit time, and the sync path was not used.
    assert APICostLog.query.count() == 0

    # A second sweep in the same hour submits nothing: everyone stale is
    # now in a pending batch.
    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 0}
    assert len(submitted) == 2


def test_account_opted_out_of_ai_gets_no_digest(app, monkeypatch):
    """#346: neither the nightly sweep nor a manual rebuild sends the
    references of an account set to 'none' to a model."""
    user = User.query.first()
    user.timezone = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    user.default_ai_usage = "none"
    _db.session.commit()
    _mk_item(user.id, "clip")
    submitted = _stub_batch_submit(monkeypatch)
    calls = _stub_llm(monkeypatch)

    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 0}
    assert submitted == []
    assert _digest.rebuild_external_digest(
        _FakeSelf(), user.id, force=True) == {"status": "ai_opt_out"}
    assert calls == []


def test_references_off_no_digest_the_last_one_is_kept_and_on_resumes(
        app, monkeypatch):
    """With "External references" off neither the nightly sweep nor a
    manual rebuild reads the account's references. The last digest stays
    as it is. Turned on again, the account is due that night."""
    user = User.query.first()
    user.timezone = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    user.external_content_enabled = False
    _db.session.commit()
    old = _mk_digest(user.id, created_at=datetime.utcnow()
                     - timedelta(days=2))
    _mk_item(user.id, "clip")
    submitted = _stub_batch_submit(monkeypatch)
    calls = _stub_llm(monkeypatch)
    rendered = []
    real_render = _digest._render_digest_prompt
    monkeypatch.setattr(_digest, "_render_digest_prompt",
                        lambda uid: rendered.append(uid) or real_render(uid))

    assert _digest._due_accounts(datetime.utcnow()) == []
    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 0}
    assert submitted == []
    assert _digest.rebuild_external_digest(
        _FakeSelf(), user.id, force=True) == {"status": "references_off"}
    assert calls == [] and rendered == []
    digests = UserArtifact.query.filter_by(
        user_id=user.id, kind=_digest.DIGEST_KIND).all()
    assert [d.id for d in digests] == [old.id]
    assert digests[0].get_content() == "# Topics"

    user.external_content_enabled = True
    _db.session.commit()
    assert [u.id for u in _digest._due_accounts(datetime.utcnow())] == [
        user.id]
    assert _digest.sweep_external_digests()["submitted"] == 1
    assert rendered == [user.id]


def test_payments_on_an_account_without_the_paid_set_gets_no_digest(
        app, monkeypatch):
    """#438: while payments are on, an account with no subscription (or
    one that ended) starts no background model call: no nightly digest,
    no manual rebuild. An account on a paid plan still gets it."""
    user = User.query.first()
    user.timezone = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    user.plan = "free"
    _db.session.commit()
    _mk_item(user.id, "clip")
    submitted = _stub_batch_submit(monkeypatch)
    calls = _stub_llm(monkeypatch)
    monkeypatch.setitem(_digest.flask_app.config, "PAYMENTS_ENABLED", True)

    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 0}
    assert submitted == []
    assert _digest.rebuild_external_digest(
        _FakeSelf(), user.id, force=True) == {"status": "no_subscription"}
    assert calls == []

    user.plan = "alpha"
    _db.session.commit()
    assert _digest.sweep_external_digests()["submitted"] == 1


def test_payments_on_a_blocked_account_gets_no_digest(app, monkeypatch):
    """#697: an account the admin blocked (deactivated) starts no
    background model call while payments are on, whatever its paid set:
    no nightly digest, no manual rebuild. Control: payments off, the
    sweep is what it was."""
    from datetime import datetime
    user = User.query.first()
    user.timezone = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    user.plan = "alpha"   # the paid set, by hand
    user.approved = False
    user.deactivated_at = datetime.utcnow()
    _db.session.commit()
    _mk_item(user.id, "clip")
    submitted = _stub_batch_submit(monkeypatch)
    calls = _stub_llm(monkeypatch)
    monkeypatch.setitem(_digest.flask_app.config, "PAYMENTS_ENABLED", True)

    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 0}
    assert _digest.rebuild_external_digest(
        _FakeSelf(), user.id, force=True) == {"status": "blocked"}
    assert submitted == [] and calls == []

    monkeypatch.setitem(_digest.flask_app.config, "PAYMENTS_ENABLED", False)
    assert _digest.sweep_external_digests()["submitted"] == 1


def test_payments_on_an_account_marked_as_spam_gets_no_digest(
        app, monkeypatch):
    """#713: an account the gate let in that the admin then marked as
    spam starts no background model call while payments are on, whatever
    its paid set: no nightly digest, no manual rebuild. Control: payments
    off, the sweep is what it was."""
    user = User.query.first()
    user.timezone = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    user.plan = "alpha"   # the paid set, by hand
    user.approved = True
    user.let_in_at = datetime.utcnow()   # let in by the gate, not by hand
    user.spam = True
    _db.session.commit()
    _mk_item(user.id, "clip")
    submitted = _stub_batch_submit(monkeypatch)
    calls = _stub_llm(monkeypatch)
    monkeypatch.setitem(_digest.flask_app.config, "PAYMENTS_ENABLED", True)

    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 0}
    assert _digest.rebuild_external_digest(
        _FakeSelf(), user.id, force=True) == {"status": "blocked"}
    assert submitted == [] and calls == []

    monkeypatch.setitem(_digest.flask_app.config, "PAYMENTS_ENABLED", False)
    assert _digest.sweep_external_digests()["submitted"] == 1


def _hold_writing(user, account=False, at=None):
    """A waiting "Delete all my content" of *user* (#590), requested at
    *at*, or with *account* an account deletion (#269)."""
    from backend.models import UserDataPurge
    at = at or datetime.utcnow()
    job = UserDataPurge(user_id=user.id, source="self",
                        scope="all" if account else "hidden",
                        delete_account=account, status="scheduled",
                        requested_at=at, first_requested_at=at,
                        scheduled_for=at + timedelta(days=30))
    _db.session.add(job)
    _db.session.commit()
    return job


def test_no_digest_while_the_account_is_deleted(app, monkeypatch):
    """#269: while an account deletion waits, neither the nightly sweep
    nor a manual rebuild builds a digest."""
    user = User.query.first()
    user.timezone = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    _db.session.commit()
    _mk_item(user.id, "clip")
    hold = _hold_writing(user, account=True)
    submitted = _stub_batch_submit(monkeypatch)
    calls = _stub_llm(monkeypatch)

    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 0}
    assert submitted == []
    assert _digest.rebuild_external_digest(
        _FakeSelf(), user.id, force=True) == {"status": "on_hold"}
    assert calls == []
    # Restored: the sweep picks the user up again.
    hold.status = "cancelled"
    _db.session.commit()
    _digest.sweep_external_digests()
    assert len(submitted) == 1


def test_a_digest_read_during_a_restored_deletion_is_not_saved(
        app, monkeypatch):
    """Review of #630, finding 1: a digest rendered during a deletion (the
    references saved since only) and collected after the restore is not
    saved; its cost is logged."""
    user = User.query.first()
    _mk_item(user.id, "clip")
    asked = datetime.utcnow() - timedelta(minutes=10)
    hold = _hold_writing(user, at=asked)
    hold.status = "cancelled"
    hold.cancelled_at = datetime.utcnow()
    _db.session.commit()
    job = _pending_job(user, asked + timedelta(minutes=1),
                       batch_id="batch_restored")
    monkeypatch.setattr(_digest, "batch_check_and_collect", lambda ids, k: (
        {f"external-digest-{user.id}": {
            "content": "# Topics\n- from the new references only",
            "input_tokens": 10, "output_tokens": 5}}, {}, {}))
    _digest._collect_digest_batches()
    _db.session.expire_all()
    assert ExternalDigestBatchJob.query.get(job.id).status == "collected"
    assert UserArtifact.latest_for(user.id, _digest.DIGEST_KIND) is None
    assert APICostLog.query.count() == 1


def test_a_content_deletion_drops_only_a_digest_read_before_it(
        app, monkeypatch):
    """#590: "Delete all my content" does not hold the digest (the
    references it hid are left out of what the sweep reads). A batch
    result rendered before the request is not saved, and its cost is
    logged; one rendered after it is saved."""
    user = User.query.first()
    user.timezone = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    _db.session.commit()
    _mk_item(user.id, "clip")
    requested = datetime.utcnow() - timedelta(minutes=5)
    _hold_writing(user, at=requested)
    submitted = _stub_batch_submit(monkeypatch)
    _stub_llm(monkeypatch)
    _digest.sweep_external_digests()
    assert len(submitted) == 1
    ExternalDigestBatchJob.query.delete()
    _db.session.commit()

    def collect(corpus_at, batch_id):
        job = _pending_job(user, corpus_at, batch_id=batch_id)
        monkeypatch.setattr(_digest, "batch_check_and_collect",
                            lambda ids, k: ({f"external-digest-{user.id}": {
                                "content": "# Topics\n- something",
                                "input_tokens": 10, "output_tokens": 5}},
                                {}, {}))
        _digest._collect_digest_batches()
        _db.session.expire_all()
        assert ExternalDigestBatchJob.query.get(job.id).status == "collected"

    collect(requested - timedelta(minutes=1), "batch_before")
    assert UserArtifact.latest_for(user.id, _digest.DIGEST_KIND) is None
    assert APICostLog.query.count() == 1
    collect(datetime.utcnow(), "batch_after")
    assert UserArtifact.latest_for(user.id, _digest.DIGEST_KIND) is not None
    assert APICostLog.query.count() == 2


def _pending_job(user, corpus_at, provider_key="anthropic",
                 batch_id="batch_x", submitted_at=None,
                 model_id="claude-opus-5"):
    job = ExternalDigestBatchJob(
        provider_key=provider_key, batch_id=batch_id, items=[{
            "custom_id": f"external-digest-{user.id}",
            "user_id": user.id, "model_id": model_id,
            "corpus_at": corpus_at.isoformat(), "total_items": 1,
        }])
    if submitted_at is not None:
        job.submitted_at = submitted_at
    _db.session.add(job)
    _db.session.commit()
    return job


def test_collector_saves_batch_results_at_batch_price_and_corpus_time(
        app, monkeypatch):
    user = User.query.first()
    _mk_item(user.id, "a")
    corpus_at = datetime.utcnow()
    job = _pending_job(user, corpus_at)
    _mk_item(user.id, "saved-while-batch-ran")  # newer than corpus_at

    def fake_collect(batch_ids, api_keys):
        assert batch_ids == {"anthropic": "batch_x"}
        return ({f"external-digest-{user.id}": {
            "content": "# Topics\n- batch built", "input_tokens": 1000,
            "output_tokens": 100}}, {}, {})
    monkeypatch.setattr(_digest, "batch_check_and_collect", fake_collect)

    assert _digest._collect_digest_batches() == {"collected": 1,
                                                 "abandoned": 0}
    artifact = UserArtifact.latest_for(user.id, _digest.DIGEST_KIND)
    assert artifact.get_content() == "# Topics\n- batch built"
    assert artifact.created_at == corpus_at
    log = APICostLog.query.one()
    assert log.request_type == "external_digest"
    # 1000 in x $5 + 100 out x $25 = 7500 microdollars, halved for batch.
    assert log.cost_microdollars == 3750
    _db.session.expire_all()
    assert ExternalDigestBatchJob.query.get(job.id).status == "collected"
    # The item saved mid-batch is not in this digest: still stale.
    assert _digest.digest_is_stale(user.id) is True


def test_collector_leaves_a_failed_item_stale_and_waits_on_pending(
        app, monkeypatch):
    user = User.query.first()
    _mk_item(user.id, "a")
    job = _pending_job(user, datetime.utcnow())

    # Still processing: nothing changes.
    monkeypatch.setattr(_digest, "batch_check_and_collect",
                        lambda ids, keys: ({}, dict(ids), {}))
    assert _digest._collect_digest_batches() == {"collected": 0,
                                                 "abandoned": 0}
    assert ExternalDigestBatchJob.query.get(job.id).status == "pending"

    # Ended without a result for our item (errored/expired at the
    # provider): the job closes, the user stays stale for the next sweep.
    monkeypatch.setattr(_digest, "batch_check_and_collect",
                        lambda ids, keys: ({}, {}, {}))
    assert _digest._collect_digest_batches() == {"collected": 1,
                                                 "abandoned": 0}
    _db.session.expire_all()
    assert ExternalDigestBatchJob.query.get(job.id).status == "collected"
    assert UserArtifact.latest_for(user.id, _digest.DIGEST_KIND) is None
    assert _digest.digest_is_stale(user.id) is True
    assert APICostLog.query.count() == 0


# ── OpenAI batches through the real collect helper (#419) ───────────────

def _fake_openai_batch(monkeypatch, files, **batch):
    """The OpenAI SDK faked at its import: the batch ends as ``batch``
    says, with the given files (file id -> JSONL entries)."""
    import json
    import types
    from types import SimpleNamespace
    client = MagicMock()
    batch.setdefault("created_at", 1000)
    batch.setdefault("output_file_id", None)
    batch.setdefault("error_file_id", None)
    client.batches.retrieve.return_value = SimpleNamespace(**batch)
    client.files.content.side_effect = lambda fid: SimpleNamespace(
        content="".join(json.dumps(e) + "\n" for e in files[fid]).encode())
    fake = types.ModuleType("openai")
    fake.OpenAI = MagicMock(return_value=client)
    monkeypatch.setitem(sys.modules, "openai", fake)
    return client


def _counts(completed, failed):
    from types import SimpleNamespace
    return SimpleNamespace(total=completed + failed, completed=completed,
                           failed=failed)


def test_collector_closes_an_all_failed_openai_batch_at_once(
        app, monkeypatch):
    """Every request failed, so the batch has no output file. The job
    closes on the first poll and the user is free for the next night's
    sweep, instead of staying in flight for the 25 h backstop."""
    user = User.query.first()
    _mk_item(user.id, "a")
    job = _pending_job(user, datetime.utcnow(),
                       provider_key="openai:gpt-6-astra",
                       batch_id="batch_all_failed", model_id="gpt-6-astra")
    _fake_openai_batch(
        monkeypatch, {"file-err": [{
            "custom_id": f"external-digest-{user.id}", "response": {
                "status_code": 400, "body": {"error": {
                    "code": "context_length_exceeded",
                    "message": "too long"}}}, "error": None}]},
        status="completed", completed_at=1060, error_file_id="file-err",
        request_counts=_counts(0, 1))

    assert _digest._collect_digest_batches() == {"collected": 1,
                                                 "abandoned": 0}
    _db.session.expire_all()
    assert ExternalDigestBatchJob.query.get(job.id).status == "collected"
    assert user.id not in _digest._users_in_pending_batches()
    assert _digest.digest_is_stale(user.id) is True
    assert UserArtifact.latest_for(user.id, _digest.DIGEST_KIND) is None
    assert APICostLog.query.count() == 0   # a failed request isn't billed


def test_collector_saves_and_costs_an_expired_batchs_finished_items(
        app, monkeypatch):
    """OpenAI bills the requests that finished before the batch expired
    and returns them in its output file: saved, with a cost row on the
    user at batch price. The one that never ran stays stale, unbilled."""
    done = User.query.first()
    late = User(username="late", external_content_enabled=True)
    _db.session.add(late)
    _db.session.commit()
    corpus_at = datetime.utcnow()
    job = ExternalDigestBatchJob(
        provider_key="openai:gpt-6-astra", batch_id="batch_expired", items=[
            {"custom_id": f"external-digest-{u.id}", "user_id": u.id,
             "model_id": "gpt-6-astra", "corpus_at": corpus_at.isoformat(),
             "total_items": 1} for u in (done, late)])
    _db.session.add(job)
    _db.session.commit()
    for u in (done, late):
        _mk_item(u.id, f"clip-{u.id}")
    _fake_openai_batch(
        monkeypatch, {
            "file-out": [{
                "custom_id": f"external-digest-{done.id}", "response": {
                    "status_code": 200, "body": {
                        "choices": [{"message": {"content": "# Topics\n- x"},
                                     "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 1000,
                                  "completion_tokens": 100}}}}],
            "file-err": [{
                "custom_id": f"external-digest-{late.id}", "response": None,
                "error": {"code": "batch_expired", "message": "not run"}}]},
        status="expired", expired_at=1000 + 86400,
        output_file_id="file-out", error_file_id="file-err",
        request_counts=_counts(1, 1))

    assert _digest._collect_digest_batches() == {"collected": 1,
                                                 "abandoned": 0}
    artifact = UserArtifact.latest_for(done.id, _digest.DIGEST_KIND)
    assert artifact.get_content() == "# Topics\n- x"
    log = APICostLog.query.one()
    assert (log.user_id, log.request_type) == (done.id, "external_digest")
    # 1000 in x $10 + 100 out x $50 = 15000 microdollars, halved for batch.
    assert log.cost_microdollars == 7500
    assert UserArtifact.latest_for(late.id, _digest.DIGEST_KIND) is None
    assert _digest.digest_is_stale(late.id) is True


@pytest.mark.parametrize("delete_fails", [False, True])
def test_collector_deletes_the_batch_files_once_saved(
        app, monkeypatch, delete_fails):
    """#667: the batch's input, output and error files at OpenAI are
    deleted after the digest and the job are saved, never before; a
    delete that fails leaves the job collected."""
    user = User.query.first()
    _mk_item(user.id, "a")
    job = _pending_job(user, datetime.utcnow(),
                       provider_key="openai:gpt-6-astra",
                       batch_id="batch_files", model_id="gpt-6-astra")
    client = _fake_openai_batch(
        monkeypatch, {
            "file-out": [{
                "custom_id": f"external-digest-{user.id}", "response": {
                    "status_code": 200, "body": {
                        "choices": [{"message": {"content": "# Topics\n- x"},
                                     "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 10,
                                  "completion_tokens": 1}}}}],
            "file-err": []},
        status="completed", completed_at=1060, input_file_id="file-in",
        output_file_id="file-out", error_file_id="file-err",
        request_counts=_counts(1, 0))
    seen = []

    def delete(file_id):
        _db.session.expire_all()
        seen.append((file_id,
                     ExternalDigestBatchJob.query.get(job.id).status,
                     UserArtifact.latest_for(
                         user.id, _digest.DIGEST_KIND) is not None))
        if delete_fails:
            raise RuntimeError("503")
    client.files.delete.side_effect = delete

    assert _digest._collect_digest_batches() == {"collected": 1,
                                                 "abandoned": 0}
    assert seen == [(f, "collected", True)
                    for f in ("file-in", "file-out", "file-err")]
    _db.session.expire_all()
    assert ExternalDigestBatchJob.query.get(job.id).status == "collected"


def test_an_anthropic_batch_is_registered_with_its_job(app, monkeypatch):
    """#693: the batch is recorded in the job's own commit, so it is
    deleted at Anthropic once the job is no longer pending, also after a
    crash between the save and the delete."""
    from backend.models import AnthropicBatchDeletion
    user = User.query.first()
    user.timezone = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    _db.session.commit()
    _mk_item(user.id, "a")
    _stub_batch_submit(monkeypatch)

    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 1}
    job = ExternalDigestBatchJob.query.one()
    row = AnthropicBatchDeletion.query.one()
    assert (row.batch_id, row.source, row.deleted_at) == (
        job.batch_id, "external_digest_batch_job", None)


@pytest.mark.parametrize("delete_fails", [False, True])
def test_collector_deletes_the_anthropic_batch_once_saved(
        app, monkeypatch, delete_fails):
    """#693: the ended batch is deleted at Anthropic after the digest and
    the job are saved, never before; a delete that fails leaves the job
    collected and is counted for the hourly sweep."""
    from backend.models import AnthropicBatchDeletion
    from backend.tests import anthropic_batch_fake as fake
    user = User.query.first()
    _mk_item(user.id, "a")
    job = _pending_job(user, datetime.utcnow(), batch_id="msgbatch_d")
    batches = fake.install(monkeypatch)
    batches.add("msgbatch_d", results=[fake.succeeded(
        f"external-digest-{user.id}", "# Topics\n- x")])
    seen = []

    def on_delete(batch_id):
        _db.session.expire_all()
        seen.append((batch_id,
                     ExternalDigestBatchJob.query.get(job.id).status,
                     UserArtifact.latest_for(
                         user.id, _digest.DIGEST_KIND) is not None))
    batches.on_delete = on_delete
    if delete_fails:
        batches.delete_error = RuntimeError("503")

    assert _digest._collect_digest_batches() == {"collected": 1,
                                                 "abandoned": 0}
    assert seen == [("msgbatch_d", "collected", True)]
    _db.session.expire_all()
    row = AnthropicBatchDeletion.query.filter_by(batch_id="msgbatch_d").one()
    assert (row.deleted_at is None, row.attempts) == (
        (True, 1) if delete_fails else (False, 0))
    assert ExternalDigestBatchJob.query.get(job.id).status == "collected"


def _raise_not_found(ids, keys):
    raise RuntimeError("404: no such batch")


@pytest.mark.parametrize("check", [
    lambda ids, keys: ({}, dict(ids), {}),  # provider still says pending
    _raise_not_found,                       # we can't read it at all
])
def test_collector_abandons_a_batch_it_cannot_close_past_max_age(
        app, monkeypatch, check):
    """The providers end a batch themselves at 24h, so the age backstop
    is for a batch we can no longer read — the raising case must reach
    it too, or a lost batch id blocks the user's resubmission forever."""
    user = User.query.first()
    _mk_item(user.id, "a")
    stuck = _pending_job(
        user, datetime.utcnow(), batch_id="stuck",
        submitted_at=datetime.utcnow() - _digest.BATCH_JOB_MAX_AGE
        - timedelta(minutes=1))
    monkeypatch.setattr(_digest, "batch_check_and_collect", check)

    assert _digest._collect_digest_batches() == {"collected": 0,
                                                 "abandoned": 1}
    _db.session.expire_all()
    assert ExternalDigestBatchJob.query.get(stuck.id).status == "abandoned"
    # ...which frees the user for the next nightly sweep.
    assert user.id not in _digest._users_in_pending_batches()
    assert _digest.digest_is_stale(user.id) is True


def test_an_abandoned_openai_batch_is_dropped_with_its_files(
        app, monkeypatch):
    """#667: nothing reads an abandoned batch again, so it is cancelled
    if it still runs and its files are deleted."""
    user = User.query.first()
    _mk_item(user.id, "a")
    _pending_job(
        user, datetime.utcnow(), provider_key="openai:gpt-6-astra",
        batch_id="stuck-oai", model_id="gpt-6-astra",
        submitted_at=datetime.utcnow() - _digest.BATCH_JOB_MAX_AGE
        - timedelta(minutes=1))
    monkeypatch.setattr(_digest, "batch_check_and_collect", _raise_not_found)
    dropped = []
    monkeypatch.setattr(_digest, "drop_openai_batch",
                        lambda key, batch_id: dropped.append(batch_id))

    assert _digest._collect_digest_batches() == {"collected": 0,
                                                 "abandoned": 1}
    assert dropped == ["stuck-oai"]


def test_collector_keeps_a_young_unreadable_batch_pending(app, monkeypatch):
    """A transient read failure on a fresh batch is retried next tick,
    not written off."""
    user = User.query.first()
    _mk_item(user.id, "a")
    job = _pending_job(user, datetime.utcnow())
    monkeypatch.setattr(_digest, "batch_check_and_collect", _raise_not_found)

    assert _digest._collect_digest_batches() == {"collected": 0,
                                                 "abandoned": 0}
    assert ExternalDigestBatchJob.query.get(job.id).status == "pending"


def test_a_rebuild_stamps_the_owners_default_not_the_last_version(
        app, monkeypatch):
    """Every artifact writer stamps the owner's default (#326). The
    digest used to copy the previous version's ai_usage, so a digest
    first written under a 'chat' default kept 'chat' after the owner
    moved to 'train'."""
    user = User.query.first()
    _mk_item(user.id, "a", fetched_at=datetime.utcnow() - timedelta(hours=2))
    old = _mk_digest(user.id,
                     created_at=datetime.utcnow() - timedelta(hours=3))
    assert old.ai_usage == "chat"
    user.default_ai_usage = "train"
    _db.session.commit()
    _stub_llm(monkeypatch)

    assert _digest.rebuild_external_digest(
        _FakeSelf(), user.id)["status"] == "ok"
    assert UserArtifact.latest_for(
        user.id, _digest.DIGEST_KIND).ai_usage == "train"


# ── #368: an empty output saves nothing but its billed call is logged ───

def test_direct_rebuild_logs_the_cost_of_an_empty_output(app, monkeypatch):
    from backend.utils.refusal_backoff import REFUSED_REF
    uid = User.query.first().id
    _mk_item(uid, "a")
    monkeypatch.setattr(
        _digest.LLMProvider, "get_completion",
        staticmethod(lambda *a, **k: {
            "content": "", "truncated": True, "input_tokens": 1000,
            "output_tokens": 100}))

    assert _digest.rebuild_external_digest(
        _FakeSelf(), uid) == {"status": "empty_response"}
    _db.session.rollback()   # the cost row must have been committed
    assert UserArtifact.latest_for(uid, _digest.DIGEST_KIND) is None
    log = APICostLog.query.one()
    assert log.request_type == "external_digest"
    assert log.request_ref == REFUSED_REF   # cut off before any text
    # Full price (direct call) on Sonnet 5.5: 1000 x $2 + 100 x $10.
    assert log.cost_microdollars == 3000
    assert _digest.digest_is_stale(uid) is True


def test_collector_logs_the_cost_of_an_empty_batch_result(app, monkeypatch):
    user = User.query.first()
    _mk_item(user.id, "a")
    _pending_job(user, datetime.utcnow())
    monkeypatch.setattr(
        _digest, "batch_check_and_collect",
        lambda ids, keys: ({f"external-digest-{user.id}": {
            "content": "  ", "input_tokens": 1000,
            "output_tokens": 100}}, {}, {}))

    assert _digest._collect_digest_batches() == {"collected": 1,
                                                 "abandoned": 0}
    _db.session.rollback()
    assert UserArtifact.latest_for(user.id, _digest.DIGEST_KIND) is None
    log = APICostLog.query.one()
    assert log.request_type == "external_digest"
    assert log.request_ref is None          # empty, but not cut off
    assert log.cost_microdollars == 3750    # batch price


@pytest.mark.parametrize("text", ["", "I can't write this digest"])
def test_collector_does_not_save_a_refused_batch_result(
        app, monkeypatch, text):
    """#470: a refusal (no text or partial text) is billed and marked
    refused, and no digest version is saved."""
    from backend.utils.refusal_backoff import REFUSED_REF
    user = User.query.first()
    _mk_item(user.id, "a")
    _pending_job(user, datetime.utcnow())
    monkeypatch.setattr(
        _digest, "batch_check_and_collect",
        lambda ids, keys: ({f"external-digest-{user.id}": {
            "content": text, "refused": True, "input_tokens": 1000,
            "output_tokens": 20}}, {}, {}))

    _digest._collect_digest_batches()
    _db.session.rollback()
    assert UserArtifact.latest_for(user.id, _digest.DIGEST_KIND) is None
    assert APICostLog.query.one().request_ref == REFUSED_REF


def test_direct_rebuild_does_not_save_a_refused_digest(app, monkeypatch):
    uid = User.query.first().id
    _mk_item(uid, "a")
    monkeypatch.setattr(
        _digest.LLMProvider, "get_completion",
        staticmethod(lambda *a, **k: {
            "content": "I can't", "refused": True, "input_tokens": 1000,
            "output_tokens": 5}))
    assert _digest.rebuild_external_digest(
        _FakeSelf(), uid) == {"status": "empty_response"}
    assert UserArtifact.latest_for(uid, _digest.DIGEST_KIND) is None


def test_refused_digest_backs_off_and_is_not_billed_every_night(
        app, monkeypatch):
    """#470: repeated sweeps after a refusal do not resubmit or bill
    again until the backoff allows it: one try after an hour, then a stop
    (reported) until a digest is saved."""
    from backend.utils import refusal_backoff
    user = User.query.first()
    user.timezone = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    _db.session.commit()
    _mk_item(user.id, "a")
    submitted = _stub_batch_submit(monkeypatch)
    stops = []
    monkeypatch.setattr(refusal_backoff, "report_stop",
                        lambda *a, **k: stops.append((a, k)))

    def refuse_round():
        res = _digest.sweep_external_digests()
        custom_id = _sent_custom_id(user.id)
        monkeypatch.setattr(
            _digest, "batch_check_and_collect",
            lambda ids, keys: ({custom_id: {
                "content": "I can't", "refused": True,
                "input_tokens": 1000, "output_tokens": 5}}, {}, {}))
        _digest._collect_digest_batches()
        return res["submitted"]

    assert refuse_round() == 1                   # first try, refused
    assert _digest.sweep_external_digests()["submitted"] == 0   # waiting
    assert len(submitted) == 1 and APICostLog.query.count() == 1
    assert stops == []

    # A later night (the sweep takes an account once a night, A.141):
    # the batch went out the night before.
    APICostLog.query.update({"created_at": datetime.utcnow()
                             - timedelta(hours=1, minutes=1)})
    ExternalDigestBatchJob.query.update({"submitted_at": datetime.utcnow()
                                         - timedelta(days=1)})
    _db.session.commit()
    assert refuse_round() == 1                   # the one more try
    assert len(stops) == 1                       # second refusal: stopped
    assert stops[0][1]["cause"] == refusal_backoff.REFUSED_CAUSE

    APICostLog.query.update({"created_at": datetime.utcnow()
                             - timedelta(days=2)})
    ExternalDigestBatchJob.query.update({"submitted_at": datetime.utcnow()
                                         - timedelta(days=2)})
    _db.session.commit()
    for _ in range(3):
        assert _digest.sweep_external_digests()["submitted"] == 0
    assert len(submitted) == 2 and APICostLog.query.count() == 2


def test_policy_blocked_digest_is_never_resubmitted_by_the_sweep(
        app, monkeypatch):
    """2026-11-04: a digest request the provider's content-policy filter
    blocked is final. The block is recorded ($0, not billed) and
    reported, and later nights' sweeps do not send it again."""
    from backend.utils import refusal_backoff
    user = User.query.first()
    user.timezone = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    _db.session.commit()
    _mk_item(user.id, "a")
    submitted = _stub_batch_submit(monkeypatch)
    reports = []
    monkeypatch.setattr(refusal_backoff, "report_policy_block",
                        lambda *a: reports.append(a))

    assert _digest.sweep_external_digests()["submitted"] == 1
    # The request names its user (the OpenAI safety identifier).
    assert [r["user_id"] for reqs in submitted[0].values()
            for r in reqs] == [user.id]

    class Collected(dict):
        blocked = {_sent_custom_id(user.id): "bio_policy"}
    monkeypatch.setattr(_digest, "batch_check_and_collect",
                        lambda ids, keys: (Collected(), {}, {}))
    _digest._collect_digest_batches()

    row = APICostLog.query.one()
    assert row.request_ref == "policy_block:bio_policy"
    assert row.cost_microdollars == 0
    assert [r[:2] for r in reports] == [(user.id, "bio_policy")]
    # Later nights: the block, not the once-a-night rule, holds it back.
    APICostLog.query.update({"created_at": datetime.utcnow()
                             - timedelta(days=3)})
    ExternalDigestBatchJob.query.update({"submitted_at": datetime.utcnow()
                                         - timedelta(days=3)})
    _db.session.commit()
    for _ in range(3):
        assert _digest.sweep_external_digests()["submitted"] == 0
    assert len(submitted) == 1


def test_rebuild_does_not_retry_a_policy_block(app, monkeypatch):
    from backend.utils.llm_batch import BatchItemPolicyBlocked
    uid = User.query.first().id
    _mk_item(uid, "a")
    retried = []

    class _RecordingSelf(_FakeSelf):
        def retry(self, exc=None, **kwargs):
            retried.append(exc)
            raise exc

    def block(model_id, messages, api_keys, **kwargs):
        assert kwargs["user_id"] == uid
        raise BatchItemPolicyBlocked("blocked", code="bio_policy")
    monkeypatch.setattr(_digest.LLMProvider, "get_completion",
                        staticmethod(block))
    with pytest.raises(BatchItemPolicyBlocked):
        _digest.rebuild_external_digest(_RecordingSelf(), uid)
    assert retried == []
    assert APICostLog.query.one().request_ref == "policy_block:bio_policy"


def test_no_digest_for_an_account_nobody_used_for_a_month(app, monkeypatch):
    """#647 (Peter, 2026-11-12: a month): references keep arriving for an
    account its owner last opened 40 days ago, and for a pre-filled
    account nobody has signed into. The nightly sweep builds no digest for
    either. When the owner is back, their next night rebuilds it once,
    from the whole corpus the pause left stale."""
    now = datetime.utcnow()
    night_tz = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    away = User.query.first()
    away.timezone = night_tz
    away.last_seen_at = now - timedelta(days=40)
    never = User(username="prefilled", timezone=night_tz,
                 prefilled_handle="prefilled",
                 external_content_enabled=True)
    _db.session.add(never)
    _db.session.commit()
    _mk_item(away.id, "before", fetched_at=now - timedelta(days=41))
    _mk_digest(away.id, created_at=now - timedelta(days=41) + timedelta(
        hours=1))
    for i in range(12):   # what the sync brought while nobody looked
        _mk_item(away.id, f"paused-{i}",
                 fetched_at=now - timedelta(days=i + 1))
    _mk_item(never.id, "n1")
    submitted = _stub_batch_submit(monkeypatch)

    for _ in range(2):
        assert _digest.sweep_external_digests() == {"status": "ok",
                                                    "submitted": 0}
    assert submitted == []
    assert APICostLog.query.count() == 0

    away.last_seen_at = datetime.utcnow()
    _db.session.commit()
    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 1}
    requests_ = submitted[0]["anthropic"]
    assert [r["user_id"] for r in requests_] == [away.id]
    assert ("The corpus holds 13 saved items"
            in requests_[0]["messages"][0]["content"])


def test_payments_on_the_sweep_needs_both_use_and_the_paid_set(
        app, monkeypatch):
    """The payments train (PR #680) merged this sweep without a conflict;
    both filters must hold together. Four accounts with new references in
    their night: in use with a subscription, in use with one that ended,
    away 40 days with a subscription, away with one that ended. Only the
    first gets a digest. Guards ``and user.id in in_use`` (#659) and
    ``and ai_replies_allowed(user)`` (#649): without either, a second
    account is submitted."""
    now = datetime.utcnow()
    night_tz = _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR)
    monkeypatch.setitem(_digest.flask_app.config, "PAYMENTS_ENABLED", True)
    users = {}
    for name, seen, paid in (
            ("tester", now, True), ("lapsed", now, False),
            ("away", now - timedelta(days=40), True),
            ("away_lapsed", now - timedelta(days=40), False)):
        user = User.query.filter_by(username=name).first() or User(
            username=name, external_content_enabled=True)
        user.timezone = night_tz
        user.last_seen_at = seen
        user.plan = "free"
        user.subscription_level = "standard"
        user.subscription_status = "active" if paid else "ended"
        user.subscription_ever_paid = True
        _db.session.add(user)
        _db.session.commit()
        _mk_item(user.id, f"clip_{name}")
        users[name] = user
    submitted = _stub_batch_submit(monkeypatch)

    assert _digest.sweep_external_digests() == {"status": "ok",
                                                "submitted": 1}
    assert _sent_users(submitted) == [users['tester'].id]


def test_an_item_of_a_batch_loore_cancelled_logs_no_failure(
        app, monkeypatch):
    """A batch Loore asked to cancel (its items carry the cancel mark,
    user_purge.cancel_job_once, after "Delete all my content"): its end is
    not logged as an error, and an item that never ran is no failure."""
    from backend.utils.user_purge import CANCEL_MARK
    user = User.query.first()
    job = _pending_job(user, datetime.utcnow())
    job.items = [dict(i, **{CANCEL_MARK: datetime.utcnow().isoformat()})
                 for i in job.items]
    _db.session.commit()
    asked = []

    def fake_collect(batch_ids, api_keys, **kw):
        asked.append(kw)
        return {}, {}, {}
    monkeypatch.setattr(_digest, "batch_check_and_collect", fake_collect)
    log = MagicMock()
    monkeypatch.setattr(_digest, "logger", log)

    assert _digest._collect_digest_batches() == {"collected": 1,
                                                 "abandoned": 0}
    assert asked == [{"cancelled": {"batch_x"}}]
    assert not log.warning.called and not log.error.called
    assert UserArtifact.latest_for(user.id, _digest.DIGEST_KIND) is None
