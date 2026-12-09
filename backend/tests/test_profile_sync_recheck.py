"""The synchronous profile run reads the account again before each step.

The synchronous run (exports.update_user_profile: _chunked_profile_loop,
its merges and the integration, also for incremental updates) renders a
chunk, counts it and calls the model, chunk after chunk, for minutes on a
large corpus. Before each token count and each live call it asks the
database again whether the account's writing may still be read (no
"Delete all my content" requested since the run began reading, the
account not deleted or on hold, AI usage not None) and whether the
account's chat model is still the provider the run began with. A chunk
holding an entry marked None or deleted after its render is rendered
again before it goes out.

Each change below is written as another request would write it (Core
statements), so the run's loaded User object still holds the values it
began with. In-memory SQLite, ENCRYPTION_DISABLED, celery mocked so the
task modules import; the export runs for real, the provider's token count
and completion are scripted.
"""
import os
import sys
from datetime import datetime, timedelta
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
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    APICostLog, Node, User, UserDataPurge, UserProfile)

ANTHROPIC = {"provider": "anthropic", "api_model": "claude-x",
             "context_window": 1_000_000, "tokenizer_family": "claude_new",
             "input_price_per_mtok": 5.0, "output_price_per_mtok": 25.0}
OPENAI = {"provider": "openai", "api_model": "gpt-x",
          "context_window": 1_000_000, "tokenizer_family": "o200k",
          "input_price_per_mtok": 5.0, "output_price_per_mtok": 25.0}

T0 = datetime(2026, 3, 1, 9, 0, 0)
UNITS = 60_000          # stored units per entry: three entries, two chunks


@pytest.fixture
def app():
    # Warm celery_app first: it resolves backend.tasks.exports and
    # backend.tasks.profile_batch in the safe import order (see
    # test_profile_regen_resume).
    import backend.celery_app  # noqa: F401
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["SUPPORTED_MODELS"] = {"m": dict(ANTHROPIC),
                                      "o": dict(OPENAI)}
    app.config["DEFAULT_LLM_MODEL"] = "m"
    _db.init_app(app)
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()


@pytest.fixture
def exports():
    import backend.tasks.exports as exports
    return exports


class Provider:
    """The provider's token count and completion, recorded in order as
    (kind, model, text)."""

    def __init__(self, exports, monkeypatch):
        import backend.llm_providers as lp
        self.sent = []
        self.during_call = {}      # n-th completion -> action run inside it
        self.completions = 0

        def count(model_id, messages, keys):
            self.sent.append(("count", model_id, _text(messages)))
            return None

        def complete(model_id, messages, keys, **kw):
            self.sent.append(("call", model_id, _text(messages)))
            self.completions += 1
            action = self.during_call.get(self.completions)
            if action:
                action()
            return {"content": f"PROFILE {self.completions}",
                    "input_tokens": 1000, "output_tokens": 5,
                    "total_tokens": 1005}
        monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                            staticmethod(count))
        monkeypatch.setattr(lp.LLMProvider, "get_completion",
                            staticmethod(complete))
        monkeypatch.setattr(exports, "build_update_template",
                            lambda uid: "U {existing_profile} {new_data}")


def _text(messages):
    out = []
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append(content)
        else:
            out.extend(c.get("text", "") for c in content)
    return "\n".join(out)


def _after_render(exports, monkeypatch, n, action):
    """Run ``action`` once, right after the ``n``-th render of a chunk."""
    real = exports.build_user_export_content
    renders = [0]

    def render(*a, **k):
        out = real(*a, **k)
        renders[0] += 1
        if renders[0] == n:
            action()
        return out
    monkeypatch.setattr(exports, "build_user_export_content", render)
    return renders


def _user(name="writer", **kw):
    u = User(username=name, plan="alpha", twitter_id=None, approved=True,
             default_ai_usage="chat", preferred_model="m", **kw)
    _db.session.add(u)
    _db.session.commit()
    return u


def _entries(user, n=3, units=UNITS):
    nodes = []
    for i in range(n):
        when = T0 + timedelta(days=i)
        node = Node(user_id=user.id, human_owner_id=user.id,
                    node_type="user", privacy_level="private",
                    ai_usage="chat", token_count=units, created_at=when,
                    updated_at=when)
        node.set_content(f"ENTRY{i} my own words")
        _db.session.add(node)
        nodes.append(node)
    _db.session.commit()
    return nodes


def _build(exports, user):
    """A from-scratch build as update_user_profile runs it: inside the
    run's read start. Returns the result, or the stop."""
    def run():
        with exports.profile_read_started():
            return exports._iterative_generation(
                MagicMock(), user, "m", "GEN {user_export}", 32_000, {})
    return _stopped(run)


def _update(exports, user, model_id, base):
    """An incremental update on ``model_id``, as update_user_profile runs
    it."""
    def run():
        with exports.profile_read_started():
            return exports._do_incremental_update(
                MagicMock(), user, model_id, base.id, 1_000_000, 32_000, {})
    return _stopped(run)


def _stopped(run):
    try:
        return run()
    except Exception as e:      # the run's stop, by its name
        if type(e).__name__ not in ("ProfileRunStopped",
                                    "ReadBeforeDeletion"):
            raise
        return e


def _versions(user):
    return (UserProfile.query.filter_by(user_id=user.id)
            .order_by(UserProfile.id).all())


# ── the changes, as another request writes them ──────────────────────────

def _request_content_deletion(user):
    """"Delete all my content", requested now."""
    now = datetime.utcnow()
    _db.session.execute(UserDataPurge.__table__.insert().values(
        user_id=user.id, source="self", scope="hidden", status="scheduled",
        requested_at=now, first_requested_at=now,
        scheduled_for=now + timedelta(days=30), delete_account=False))


def _request_account_deletion(user):
    now = datetime.utcnow()
    _db.session.execute(UserDataPurge.__table__.insert().values(
        user_id=user.id, source="self", scope="all", status="scheduled",
        requested_at=now, scheduled_for=now + timedelta(days=30),
        delete_account=True))
    _db.session.execute(User.__table__.update()
                        .where(User.__table__.c.id == user.id)
                        .values(deleted_at=now))


def _set_ai_usage_none(user):
    _db.session.execute(User.__table__.update()
                        .where(User.__table__.c.id == user.id)
                        .values(default_ai_usage="none"))


def _switch_model(user, model_id):
    _db.session.execute(User.__table__.update()
                        .where(User.__table__.c.id == user.id)
                        .values(preferred_model=model_id))


_STOPS = {"content deletion": _request_content_deletion,
          "account deletion": _request_account_deletion,
          "AI usage None": _set_ai_usage_none}


# ── deletion and None ────────────────────────────────────────────────────

@pytest.mark.parametrize("change", sorted(_STOPS))
def test_a_deletion_or_ai_none_while_a_chunk_renders_sends_nothing_more(
        app, exports, monkeypatch, change):
    """The change comes right after the second chunk is rendered: not its
    token count, not its call, no integration; nothing after chunk 1 is
    saved."""
    u = _user(profile_needs_full_regen=True)
    _entries(u)
    provider = Provider(exports, monkeypatch)
    _after_render(exports, monkeypatch, 2, lambda: _STOPS[change](u))

    _build(exports, u)

    assert [k for k, _m, _t in provider.sent] == ["count", "count", "call"]
    assert len(_versions(u)) == 1
    assert APICostLog.query.filter_by(user_id=u.id).count() == 1


@pytest.mark.parametrize("change", sorted(_STOPS))
def test_a_deletion_or_ai_none_during_a_call_saves_nothing_of_it(
        app, exports, monkeypatch, change):
    """The change lands while chunk 2's call runs: its output is not
    saved, its cost is recorded, and nothing more goes out (no
    integration)."""
    u = _user(profile_needs_full_regen=True)
    _entries(u)
    provider = Provider(exports, monkeypatch)
    provider.during_call[2] = lambda: _STOPS[change](u)

    _build(exports, u)

    assert [k for k, _m, _t in provider.sent].count("call") == 2
    assert len(_versions(u)) == 1
    assert APICostLog.query.filter_by(user_id=u.id).count() == 2


@pytest.mark.parametrize("change", sorted(_STOPS))
def test_a_deletion_or_ai_none_before_the_integration_sends_no_integration(
        app, exports, monkeypatch, change):
    """Both chunks are saved; the change comes while the integration's
    input is read (after the last chunk was saved): no integration goes
    out."""
    u = _user(profile_needs_full_regen=True)
    _entries(u)
    provider = Provider(exports, monkeypatch)
    real = exports.build_integration_messages

    def integration_input(*a, **k):
        _STOPS[change](u)
        return real(*a, **k)
    monkeypatch.setattr(exports, "build_integration_messages",
                        integration_input)

    _build(exports, u)

    assert [k for k, _m, _t in provider.sent].count("call") == 2
    assert [v.generation_type for v in _versions(u)] == ["iterative",
                                                         "iterative"]


def test_a_run_that_began_after_a_content_deletion_goes_on(
        app, exports, monkeypatch):
    """A run that began after "Delete all my content" reads only what the
    account wrote since, and goes on (#590)."""
    u = _user(profile_needs_full_regen=True)
    then = datetime.utcnow() - timedelta(minutes=5)
    _db.session.execute(UserDataPurge.__table__.insert().values(
        user_id=u.id, source="self", scope="hidden", status="scheduled",
        requested_at=then, first_requested_at=then,
        scheduled_for=then + timedelta(days=30), delete_account=False))
    _db.session.commit()
    _entries(u)
    provider = Provider(exports, monkeypatch)

    result = _build(exports, u)

    assert isinstance(result, dict) and result["profile_id"]
    assert [k for k, _m, _t in provider.sent].count("call") == 3
    assert _versions(u)[-1].generation_type == "integration"


def _merge_pair(user):
    """A rebuilt chain's version and an older version the user wrote, which
    the merge step (#183) joins."""
    mine = UserProfile(user_id=user.id, generated_by="user", ai_usage="chat",
                       generation_type="update", source_tokens_used=100_000,
                       source_data_cutoff=T0,
                       created_at=T0 + timedelta(days=1))
    mine.set_content("MY OWN VERSION")
    base = UserProfile(user_id=user.id, generated_by="m", ai_usage="chat",
                       generation_type="iterative",
                       source_tokens_used=100_000,
                       source_data_cutoff=T0 + timedelta(days=2),
                       created_at=T0 + timedelta(days=3))
    base.set_content("REBUILT VERSION")
    _db.session.add_all([mine, base])
    _db.session.commit()
    return base, mine


@pytest.mark.parametrize("change", sorted(_STOPS) + ["provider"])
def test_a_change_before_a_merge_sends_no_merge(
        app, exports, monkeypatch, change):
    """The merge of the user's version is a call too: a change that lands
    while its input is read stops it before it goes out."""
    u = _user()
    base, mine = _merge_pair(u)
    provider = Provider(exports, monkeypatch)
    real = exports.build_merge_messages

    def merge_input(*a, **k):
        if change == "provider":
            _switch_model(u, "o")
        else:
            _STOPS[change](u)
        return real(*a, **k)
    monkeypatch.setattr(exports, "build_merge_messages", merge_input)

    def run():
        with exports.profile_read_started():
            return exports._do_merge(MagicMock(), u, "m", base, mine, {})
    assert type(_stopped(run)).__name__ == "ProfileRunStopped"
    assert provider.sent == []
    assert len(_versions(u)) == 2


# ── a change of provider ─────────────────────────────────────────────────

def test_a_provider_change_while_a_chunk_renders_sends_nothing_to_the_old(
        app, exports, monkeypatch):
    """The person picks an OpenAI model while chunk 2 is rendered: neither
    its token count nor its call goes to Anthropic; chunk 1 stays; the
    next run (the hourly check, which continues the unfinished chain) is
    dispatched on the new provider and sends only to it."""
    u = _user(profile_needs_full_regen=True)
    _entries(u)
    provider = Provider(exports, monkeypatch)
    _after_render(exports, monkeypatch, 2, lambda: _switch_model(u, "o"))

    _build(exports, u)

    assert [(k, m) for k, m, _t in provider.sent] == [
        ("count", "m"), ("count", "m"), ("call", "m")]
    [chunk1] = _versions(u)
    _db.session.expire_all()
    assert exports.should_continue_chain(u, chunk1)

    dispatched = []
    monkeypatch.setattr(exports, "update_user_profile", MagicMock(
        delay=lambda *a, **k: dispatched.append(a) or MagicMock(id="t2")))
    monkeypatch.setattr(exports, "_is_task_stale", lambda user: True)
    exports.maybe_trigger_incremental_profile_update(u)
    [(user_id, model_id, prev_id)] = dispatched
    assert (model_id, prev_id) == ("o", chunk1.id)

    # The next run, as the dispatch above starts it.
    del provider.sent[:]
    _db.session.expire_all()
    _update(exports, User.query.get(u.id), model_id, chunk1)
    assert provider.sent and {m for _k, m, _t in provider.sent} == {"o"}


def test_a_provider_change_during_a_call_keeps_its_output_and_stops(
        app, exports, monkeypatch):
    """The switch lands while chunk 1's call runs: that call went to the
    provider the person had chosen when it was sent, so its version is
    saved; nothing more goes to Anthropic."""
    u = _user(profile_needs_full_regen=True)
    _entries(u)
    provider = Provider(exports, monkeypatch)
    provider.during_call[1] = lambda: _switch_model(u, "o")

    _build(exports, u)

    assert [(k, m) for k, m, _t in provider.sent] == [
        ("count", "m"), ("count", "m"), ("call", "m")]
    assert len(_versions(u)) == 1


# ── an entry changed after its chunk was rendered ────────────────────────

@pytest.mark.parametrize("how", ["ai usage None", "deleted"])
def test_an_entry_changed_after_its_render_is_not_sent(
        app, exports, monkeypatch, how):
    """An entry of chunk 1 is marked None (or deleted) right after the
    chunk was rendered: the chunk is rendered again without it, and no
    token count or call carries its text. (Six smaller entries: a window
    holding only a deleted entry renders nothing, before and after this
    change.)"""
    u = _user(profile_needs_full_regen=True)
    nodes = _entries(u, n=6, units=UNITS // 2)
    provider = Provider(exports, monkeypatch)
    first = nodes[0]

    def change():
        values = ({"ai_usage": "none"} if how == "ai usage None"
                  else {"deleted_at": datetime.utcnow()})
        _db.session.execute(Node.__table__.update()
                            .where(Node.__table__.c.id == first.id)
                            .values(**values))
    _after_render(exports, monkeypatch, 1, change)

    _build(exports, u)

    assert not any("ENTRY0" in t for _k, _m, t in provider.sent)
    assert any("ENTRY1" in t for k, _m, t in provider.sent if k == "call")
    assert _versions(u)[-1].generation_type == "integration"


# ── an ordinary run ──────────────────────────────────────────────────────

@pytest.fixture
def frozen_export_time(monkeypatch):
    """The export header carries its render time to the second; prompts
    compared byte for byte must see the same clock."""
    import backend.routes.export_data as export_data

    class _Frozen(datetime):
        @classmethod
        def utcnow(cls):
            return datetime(2026, 10, 20, 12, 0, 0)

    monkeypatch.setattr(export_data, "datetime", _Frozen)


def test_an_ordinary_run_makes_the_same_requests_as_before(
        app, exports, monkeypatch, frozen_export_time):
    """No deletion, no AI usage change, no change of provider, no entry
    changed: the same token counts and calls, in the same order, as with
    the account not read again (the run before). The same build runs for
    two accounts of the same writing."""
    provider = Provider(exports, monkeypatch)

    def run(name):
        u = _user(name, profile_needs_full_regen=True)
        _entries(u)
        del provider.sent[:]
        provider.completions = 0
        result = _build(exports, u)
        assert isinstance(result, dict)
        assert _versions(u)[-1].generation_type == "integration"
        return [(k, m, t.replace(name, "NAME")) for k, m, t in
                provider.sent]

    now = run("writer_now")
    for name in ("check_run_account", "_drop_if_refused_after_call"):
        if hasattr(exports, name):
            monkeypatch.setattr(exports, name, lambda *a, **k: None)
    import backend.tasks.profile_windows as pw
    monkeypatch.setattr(pw, "changed_windows",
                        lambda user_id, windows: [False] * len(windows))
    before = run("writer_before")
    assert len(now) == 7 and now == before


# ── an entry quoted into the window from outside it ──────────────────────
# The export reports, in ``node_ids``, every entry whose text it put into
# the output: the rows the window selected and the entries their quotes
# embed (also from before the window). The checks of the sync run, the
# window build and recent context read that one set.

def _quoting_pair(user, quoted_provenance=None):
    """An older entry (before the base's cutoff) and a newer one quoting
    it, and the base profile between them."""
    old = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
               privacy_level="private", ai_usage="chat", token_count=100,
               created_at=T0, updated_at=T0, provenance=quoted_provenance)
    old.set_content("OLDQUOTED secret words")
    _db.session.add(old)
    _db.session.commit()
    new_at = T0 + timedelta(days=10)
    new = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
               privacy_level="private", ai_usage="chat", token_count=100,
               created_at=new_at, updated_at=new_at)
    new.set_content(f"NEWENTRY quoting {{quote:{old.id}}}")
    _db.session.add(new)
    base = UserProfile(user_id=user.id, generated_by="m", ai_usage="chat",
                       generation_type="iterative", source_tokens_used=100,
                       source_data_cutoff=T0 + timedelta(days=1),
                       source_rendered_at=T0 + timedelta(days=1),
                       created_at=T0 + timedelta(days=2))
    base.set_content("BASE")
    _db.session.add(base)
    _db.session.commit()
    return old, new, base


def test_the_export_reports_an_entry_quoted_from_outside_its_window(
        app, exports):
    u = _user()
    old, new, base = _quoting_pair(u)
    chunk = exports.render_profile_window(u, 90_000,
                                          base.source_data_cutoff)
    assert "OLDQUOTED" in chunk["content"]
    # node_ids stays the window's own rows; read_ids is what it carries.
    assert chunk["node_ids"] == {new.id}
    assert chunk["read_ids"] == {old.id, new.id}


def test_a_quoted_tweet_the_render_withholds_from_no_check_is_not_reported(
        app, exports):
    """After a no to the tweet seed, a quoted pre-filled tweet is not one
    the checks can judge (they leave such tweets out of every read, the
    quote resolver does not): it is not reported, so it cannot flag the
    window as changed on every check. As before this change."""
    u = _user(prefill_consent="no")
    old, new, base = _quoting_pair(u, quoted_provenance="prefill_ca")
    chunk = exports.render_profile_window(u, 90_000,
                                          base.source_data_cutoff)
    assert chunk["read_ids"] == {new.id}
    import backend.tasks.profile_windows as pw
    assert pw.changed_windows(u.id, [(pw.rows_read(chunk),
                                      datetime.utcnow())]) == [False]


def test_an_entry_quoted_from_outside_the_window_and_marked_none_is_not_sent(
        app, exports, monkeypatch):
    """Incremental update: a new entry quotes one from before the base's
    cutoff, which is marked None right after the window was rendered. The
    chunk is rendered again, and the quoted text goes out nowhere."""
    u = _user()
    old, new, base = _quoting_pair(u)
    provider = Provider(exports, monkeypatch)

    def change():
        _db.session.execute(Node.__table__.update()
                            .where(Node.__table__.c.id == old.id)
                            .values(ai_usage="none"))
    _after_render(exports, monkeypatch, 1, change)

    _update(exports, u, "m", base)

    assert provider.sent
    assert not any("OLDQUOTED" in t for _k, _m, t in provider.sent)
    assert any("NEWENTRY" in t for k, _m, t in provider.sent if k == "call")
