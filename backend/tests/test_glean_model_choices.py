"""Glean's model by the person's answer to the both-providers question,
and who picks which model (Peter, 2026-12-21).

"We should make Haiku the Glean default model for users who want only
Ant. [...] I'd like to keep that [the many models] for admins (just me).
Everyone else should have only Luna, or Haiku without model numbers
displayed." And on an account that keeps to one provider: "they should
still be able to select Luna - that's their own choice".

  - The default: an account that answered "keep to one" gets its
    provider's model (Haiku 5.5 for Anthropic, GPT-5.6 Luna for OpenAI);
    an account that never answered, or answered "both", keeps today's
    default (GPT-5.6 Luna).
  - The choices: an admin every read model by its full name; everyone
    else, an account kept to one provider too, "Luna" and "Haiku". The
    server serves them (/nodes/models) and refuses any other model.
  - An earlier run on the other provider's model, picked by a kept
    account, never becomes its default.

The shipped price table and Glean settings throughout.
"""
from datetime import datetime

import pytest

from backend.tests.test_read_routes import (  # noqa: F401 (fixture)
    app, _db, _login, _make_node, _make_prompt_node, _read_thread,
)
from backend.config import Config
from backend.models import Node, User

HAIKU = "claude-haiku-5.5"
LUNA = "gpt-5.6-luna"
OPUS = "claude-opus-5.5"
ASTRA = "gpt-6.2-astra"


@pytest.fixture
def shipped(app):  # noqa: F811
    """The price table and every Glean setting as they ship, Glean open
    to everyone in the gate."""
    app.config["SUPPORTED_MODELS"] = Config.SUPPORTED_MODELS
    for key in ("READ_DEFAULT_MODEL", "GLEAN_MODEL_ANTHROPIC",
                "GLEAN_MODEL_OPENAI", "GLEAN_MODEL_ANTHROPIC_ONLY",
                "GLEAN_MODEL_OPENAI_ONLY", "CHAT_MODEL_ANTHROPIC",
                "CHAT_MODEL_OPENAI"):
        app.config[key] = getattr(Config, key)
    app.config["DEFAULT_LLM_MODEL"] = OPUS
    app.config["GLEAN_FOR_ALL"] = True
    app.config["GLEAN_USER_IDS"] = set()
    from backend.routes.dashboard import dashboard_bp
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    return app


def _user(name, model, answer=None, **kwargs):
    """A person who gleans, on *model*; *answer*: None (never answered),
    "both" or "one" (keep to their model's provider)."""
    u = User(username=name, approved=True, plan="alpha", glean_enabled=True,
             preferred_model=model, **kwargs)
    if answer is not None:
        u.profile_both_providers = answer == "both"
        u.profile_both_providers_answered_at = datetime(2026, 12, 1)
    _db.session.add(u)
    _db.session.commit()
    return u


def _client(flask_app, user):
    client = flask_app.test_client()
    _login(client, user.id)
    return client


def _entry(user):
    entry = _make_node(user, content="a reflection")
    _db.session.commit()
    return entry


def _glean(client, entry_id, **body):
    return client.post(f"/api/read/from-node/{entry_id}", json=body)


# ── The default, by the answer ───────────────────────────────────────────

@pytest.mark.parametrize("model,answer,expected", [
    (OPUS, "one", HAIKU),     # keeps to Anthropic: Haiku (the change)
    (ASTRA, "one", LUNA),     # keeps to OpenAI: Luna
    (OPUS, None, LUNA),       # never answered: today's default
    (OPUS, "both", LUNA),     # both: today's default
    (ASTRA, None, LUNA),
    (ASTRA, "both", LUNA),
])
def test_the_default_follows_the_answer(shipped, model, answer, expected):
    """The picker's default (both endpoints) and a Glean that names no
    model: the same model."""
    ana = _user("ana", model, answer)
    client = _client(shipped, ana)
    entry = _entry(ana)
    for url in (f"/api/nodes/{entry.id}/suggested-model?purpose=read",
                "/api/nodes/default-model?purpose=read"):
        assert client.get(url).get_json() == {
            "suggested_model": expected, "source": "provider_default"}, url
    resp = _glean(client, entry.id)
    assert resp.status_code == 202, resp.get_json()
    assert Node.query.get(resp.get_json()["llm_node_id"]).llm_model == expected


def test_the_shipped_settings():
    """Haiku 5.5 and GPT-5.6 Luna, each an active read model of its own
    provider; the default for everyone else stays GPT-5.6 Luna."""
    assert (Config.GLEAN_MODEL_ANTHROPIC_ONLY, Config.GLEAN_MODEL_OPENAI_ONLY) \
        == (HAIKU, LUNA)
    assert (Config.GLEAN_MODEL_ANTHROPIC, Config.GLEAN_MODEL_OPENAI) \
        == (LUNA, LUNA)
    for model_id, provider in ((HAIKU, "anthropic"), (LUNA, "openai")):
        cfg = Config.SUPPORTED_MODELS[model_id]
        assert cfg["provider"] == provider and cfg["read"]
        assert not cfg.get("deprecated")
    # Haiku 5.5: Anthropic's docs (2026-12-21): 1M tokens, and prompts over
    # 100,000 tokens bill at five times the rate (#733 keeps a Glean under
    # it, test_glean_price_step).
    haiku = Config.SUPPORTED_MODELS[HAIKU]
    assert haiku["api_model"] == "claude-haiku-5-5"
    assert haiku["context_window"] == 1_000_000
    assert haiku["long_context_threshold"] == 100_000
    assert (haiku["input_price_per_mtok"], haiku["output_price_per_mtok"]) \
        == (0.10, 0.50)


def test_an_account_kept_to_anthropic_whose_haiku_is_missing_is_refused(shipped):
    """Never another provider's model in its place: GleanModelUnavailable,
    400, nothing created."""
    ana = _user("ana", OPUS, "one")
    client = _client(shipped, ana)
    entry = _entry(ana)
    shipped.config["GLEAN_MODEL_ANTHROPIC_ONLY"] = None
    before = Node.query.count()
    resp = _glean(client, entry.id)
    assert resp.status_code == 400
    assert "Anthropic" in resp.get_json()["error"]
    assert Node.query.count() == before
    # A setting of the other provider counts as missing too.
    shipped.config["GLEAN_MODEL_ANTHROPIC_ONLY"] = LUNA
    assert _glean(client, entry.id).status_code == 400
    assert Node.query.count() == before


# ── The choices ──────────────────────────────────────────────────────────

def _glean_rows(client):
    return {m["id"]: m.get("glean_name")
            for m in client.get("/api/nodes/models").get_json()["models"]
            if m["read"]}


@pytest.mark.parametrize("model,answer", [
    (OPUS, None), (OPUS, "both"), (OPUS, "one"),
    (ASTRA, None), (ASTRA, "one"),
])
def test_everyone_but_an_admin_sees_luna_and_haiku(shipped, model, answer):
    """Two rows, named without versions, Luna first; the same for an
    account that keeps to one provider ("that's their own choice")."""
    ana = _user("ana", model, answer)
    rows = _glean_rows(_client(shipped, ana))
    assert rows == {LUNA: "Luna", HAIKU: "Haiku"}
    assert list(rows) == [LUNA, HAIKU]


def test_an_admin_keeps_every_read_model_by_its_full_name(shipped):
    boss = _user("boss", OPUS, "one", is_admin=True)
    rows = _glean_rows(_client(shipped, boss))
    expected = {m: cfg["display_name"]
                for m, cfg in Config.SUPPORTED_MODELS.items()
                if cfg.get("read") and not cfg.get("deprecated")}
    assert rows == expected
    assert len(rows) > 2 and rows[HAIKU] == "Haiku 5.5"
    # Their default follows their answer too.
    entry = _entry(boss)
    assert _client(shipped, boss).get(
        f"/api/nodes/{entry.id}/suggested-model?purpose=read"
    ).get_json()["suggested_model"] == HAIKU


def test_the_chat_pickers_keep_their_names(shipped):
    """Only the Glean picker's name is short: ``name`` is unchanged."""
    ana = _user("ana", OPUS)
    models = {m["id"]: m for m in _client(shipped, ana).get(
        "/api/nodes/models").get_json()["models"]}
    assert models[LUNA]["name"] == "GPT-5.6 Luna"
    assert models[HAIKU]["name"] == "Haiku 5.5"


@pytest.mark.parametrize("model,answer,named", [
    (OPUS, "one", LUNA),      # kept to Anthropic, picks Luna: their choice
    (OPUS, "one", HAIKU),
    (ASTRA, "one", HAIKU),    # kept to OpenAI, picks Haiku
    (OPUS, None, HAIKU),
    (ASTRA, "both", LUNA),
])
def test_either_choice_runs_as_picked(shipped, model, answer, named):
    """As the apps send a pick: the model with ``model_picked``."""
    ana = _user("ana", model, answer)
    client = _client(shipped, ana)
    resp = _glean(client, _entry(ana).id, model=named, model_picked=True)
    assert resp.status_code == 202, resp.get_json()
    assert Node.query.get(resp.get_json()["llm_node_id"]).llm_model == named


@pytest.mark.parametrize("answer", [None, "one", "both"])
@pytest.mark.parametrize("named,said", [
    ("gpt-6.2-sol", "Sol"),
    ("claude-sonnet-5.5", "Sonnet"),
    ("gpt-6-luna", "GPT-6 Luna"),
    (OPUS, "Opus"),
])
def test_any_other_model_is_refused_for_everyone_but_an_admin(
        shipped, answer, named, said):
    """400 with the names the person's picker shows, nothing created
    (GPT-6 Luna keeps its full name: "Luna" is GPT-5.6 Luna's)."""
    ana = _user("ana", OPUS, answer)
    client = _client(shipped, ana)
    entry = _entry(ana)
    before = Node.query.count()
    resp = _glean(client, entry.id, model=named, model_picked=True)
    assert resp.status_code == 400
    assert resp.get_json() == {
        "error": f"Glean runs on Luna or Haiku; not on {said}."}
    assert Node.query.count() == before


def test_an_admin_may_pick_any_read_model(shipped):
    boss = _user("boss", OPUS, "one", is_admin=True)
    resp = _glean(_client(shipped, boss), _entry(boss).id,
                  model="gpt-6.2-sol", model_picked=True)
    assert resp.status_code == 202, resp.get_json()
    assert Node.query.get(resp.get_json()["llm_node_id"]).llm_model \
        == "gpt-6.2-sol"


def test_the_news_and_world_risks_routes_take_the_same_rule(shipped):
    """Every Glean route resolves its model in one place
    (routes/read._resolve_model): News and World risks too."""
    from flask import g
    from backend.routes import read as read_routes
    ana = _user("ana", OPUS, "one")
    entry = _entry(ana)
    with shipped.test_request_context(json={}):
        g._login_user = ana
        assert read_routes._resolve_model(entry) == (HAIKU, None)
    with shipped.test_request_context(json={"model": LUNA,
                                            "model_picked": True}):
        g._login_user = ana
        assert read_routes._resolve_model(entry) == (LUNA, None)
    with shipped.test_request_context(json={"model": LUNA}):
        g._login_user = ana
        assert read_routes._resolve_model(entry) == (HAIKU, None)
    with shipped.test_request_context(json={"model": "gpt-6.2-sol",
                                            "model_picked": True}):
        g._login_user = ana
        model, (resp, status) = read_routes._resolve_model(entry)
        assert (model, status) == (None, 400)


# ── A preselected default is not a pick (second review of PR 960) ─────

@pytest.mark.parametrize("model,sent,runs", [
    (OPUS, LUNA, HAIKU),          # kept to Anthropic: a stale Luna
    (OPUS, "gpt-6.2-sol", HAIKU),  # any OpenAI model, offered or not
    (OPUS, HAIKU, HAIKU),         # its own provider's model: as sent
    (ASTRA, HAIKU, LUNA),         # kept to OpenAI: a stale Haiku
    (ASTRA, LUNA, LUNA),
])
def test_an_unpicked_model_of_the_other_provider_runs_as_the_default(
        shipped, model, sent, runs):
    """An app installed before ``model_picked`` sends its preselected
    default with every Glean. For an account that keeps to one provider
    a model of the other provider sent so is not the person's pick: the
    account's default runs, and the reply names the model that ran."""
    ana = _user("ana", model, "one")
    client = _client(shipped, ana)
    resp = _glean(client, _entry(ana).id, model=sent)
    assert resp.status_code == 202, resp.get_json()
    assert Node.query.get(resp.get_json()["llm_node_id"]).llm_model == runs


@pytest.mark.parametrize("answer", [None, "both"])
@pytest.mark.parametrize("sent", [LUNA, HAIKU])
def test_for_everyone_else_an_unpicked_model_runs_as_before(
        shipped, answer, sent):
    """An older app's request from an account that does not keep to one
    provider: a choice sent without the flag runs as sent, as before."""
    ana = _user("ana", OPUS, answer)
    resp = _glean(_client(shipped, ana), _entry(ana).id, model=sent)
    assert resp.status_code == 202, resp.get_json()
    assert Node.query.get(resp.get_json()["llm_node_id"]).llm_model == sent


def test_an_answer_given_while_a_thread_is_open_reaches_its_next_glean(shipped):
    """Ana's Anthropic account never answered: the picker on the open
    thread shows Luna, the default then. She answers "Keep to Anthropic"
    in the dialog over the page and presses Glean without touching the
    picker. A new app sends no model; an older one sends the Luna it
    still shows. Both Gleans run on Haiku. Picking Luna afterwards, with
    the flag, runs Luna: her own choice."""
    ana = _user("ana", OPUS)
    client = _client(shipped, ana)
    entry = _entry(ana)
    assert client.get(
        f"/api/nodes/{entry.id}/suggested-model?purpose=read"
    ).get_json()["suggested_model"] == LUNA

    resp = client.put("/api/dashboard/user",
                      json={"profile_both_providers": False})
    assert resp.status_code == 200, resp.get_json()

    new_app = _glean(client, entry.id)
    old_app = _glean(client, entry.id, model=LUNA)
    picked = _glean(client, entry.id, model=LUNA, model_picked=True)
    assert [Node.query.get(r.get_json()["llm_node_id"]).llm_model
            for r in (new_app, old_app, picked)] == [HAIKU, HAIKU, LUNA]


def test_glean_again_keeps_the_rule(shipped):
    """A second Glean in the thread: an unpicked Luna still runs Haiku
    for an account kept to Anthropic; a picked one runs Luna."""
    ana = _user("ana", OPUS, "one")
    client = _client(shipped, ana)
    first = _glean(client, _entry(ana).id).get_json()["llm_node_id"]
    reply = Node.query.get(first)
    reply.llm_task_status = "completed"
    _db.session.commit()
    again = _glean(client, reply.id, model=LUNA)
    assert Node.query.get(again.get_json()["llm_node_id"]).llm_model == HAIKU
    again = _glean(client, reply.id, model=LUNA, model_picked=True)
    assert Node.query.get(again.get_json()["llm_node_id"]).llm_model == LUNA


# ── The predecessor ──────────────────────────────────────────────────────

def test_a_kept_accounts_own_pick_of_luna_never_becomes_its_default(shipped):
    """Ana keeps to Anthropic and once gleaned on Luna in this thread (her
    pick): the next default is Haiku again, also where her conversation
    in the thread ran on an OpenAI model."""
    from backend.utils.llm_nodes import resolve_read_model
    ana = _user("ana", OPUS, "one")
    for chat in (OPUS, ASTRA):
        t = _read_thread(ana, read_model=LUNA, chat_model=chat)
        assert resolve_read_model(t["note2"], user=ana) == (
            HAIKU, "provider_default"), chat
    # An earlier Haiku Glean of hers is the default, as for everyone.
    t = _read_thread(ana, read_model=HAIKU, chat_model=OPUS)
    assert resolve_read_model(t["note2"], user=ana) == (HAIKU, "predecessor")


def test_a_kept_openai_accounts_pick_of_haiku_never_becomes_its_default(shipped):
    from backend.utils.llm_nodes import resolve_read_model
    bob = _user("bob", ASTRA, "one")
    for chat in (ASTRA, OPUS):
        t = _read_thread(bob, read_model=HAIKU, chat_model=chat)
        assert resolve_read_model(t["note2"], user=bob) == (
            LUNA, "provider_default"), chat


def test_a_thread_on_anthropic_does_not_move_a_kept_openai_account(shipped):
    """The kept provider decides, not the thread's chat model: Bob keeps
    to OpenAI and talked to Opus in this thread; his default stays Luna."""
    from backend.utils.llm_nodes import resolve_read_model
    bob = _user("bob", ASTRA, "one")
    root = _make_node(bob, content="a thought")
    _make_node(bob, parent_id=root.id, node_type="llm", llm_model=OPUS,
               content="a reply")
    _db.session.commit()
    assert resolve_read_model(root, user=bob)[0] == LUNA


# ── A reply asked for under a Glean prompt ───────────────────────────────

def test_a_read_turn_never_runs_on_a_model_outside_the_choices(shipped):
    """The reply routes pass the thread's chat model when nothing was
    picked (llm_nodes._read_turn_model): a read model that is not one of
    the person's choices runs as their default instead, never as named;
    one of their choices runs as named."""
    from backend.utils.llm_nodes import _Chain, _read_turn_model
    ana = _user("ana", OPUS, "one")
    root = _make_node(ana, content="a thought")
    prompt = _make_prompt_node(ana, "read_thread", parent_id=root.id)
    _db.session.commit()
    chain = _Chain(prompt)
    assert _read_turn_model(prompt, ana, "gpt-6.2-sol", chain) == HAIKU
    assert _read_turn_model(prompt, ana, "gpt-6-luna", chain) == HAIKU
    assert _read_turn_model(prompt, ana, OPUS, chain) == HAIKU
    assert _read_turn_model(prompt, ana, HAIKU, chain) == HAIKU
    # Ana keeps to Anthropic: Luna from a reply route (the thread's chat
    # model, never a pick) does not run; from the Glean routes, which
    # checked her pick (read_model_checked), it does.
    assert _read_turn_model(prompt, ana, LUNA, chain) == HAIKU
    assert _read_turn_model(prompt, ana, LUNA, chain, checked=True) == LUNA
    # Anyone else: one of their choices runs as named from any route.
    bob = _user("bob", OPUS)
    root = _make_node(bob, content="a thought")
    prompt = _make_prompt_node(bob, "read_thread", parent_id=root.id)
    _db.session.commit()
    assert _read_turn_model(prompt, bob, LUNA, _Chain(prompt)) == LUNA


# ── The price step's sentence names the model as the picker does ─────────

def test_the_price_step_sentence_says_haiku_to_everyone_but_an_admin(shipped):
    from backend.utils.ca_feed import glean_too_long_for_model
    shipped.config["THREAD_PROMPT_TOKEN_LIMIT"] = 250_000
    ana = _user("ana", OPUS, "one")
    boss = _user("boss", OPUS, is_admin=True)
    assert glean_too_long_for_model(HAIKU, shipped.config, 99_000, user=ana) \
        == ("This thread is too long for a Glean on Haiku. Pick another "
            "model for this Glean, or start a new thread.")
    assert "Haiku 5.5" in glean_too_long_for_model(
        HAIKU, shipped.config, 99_000, user=boss)
    assert "Haiku 5.5" in glean_too_long_for_model(
        HAIKU, shipped.config, 99_000)


# ── The boot check ───────────────────────────────────────────────────────

def _boot_config(**overrides):
    config = {key: getattr(Config, key) for key in (
        "SUPPORTED_MODELS", "READ_DEFAULT_MODEL", "GLEAN_MODEL_ANTHROPIC",
        "GLEAN_MODEL_OPENAI", "CHAT_MODEL_ANTHROPIC", "CHAT_MODEL_OPENAI")}
    config["DEFAULT_LLM_MODEL"] = OPUS
    config.update(overrides)
    return config


def test_the_boot_check_passes_without_either_setting_and_with_the_shipped_ones():
    from backend import validate_default_model
    validate_default_model(_boot_config(), warn=lambda m: None)
    validate_default_model(_boot_config(
        GLEAN_MODEL_ANTHROPIC_ONLY=Config.GLEAN_MODEL_ANTHROPIC_ONLY,
        GLEAN_MODEL_OPENAI_ONLY=Config.GLEAN_MODEL_OPENAI_ONLY),
        warn=lambda m: None)


@pytest.mark.parametrize("key,bad", [
    ("GLEAN_MODEL_ANTHROPIC_ONLY", LUNA),            # the other provider
    ("GLEAN_MODEL_ANTHROPIC_ONLY", "claude-haiku-5-5"),  # the API id
    ("GLEAN_MODEL_ANTHROPIC_ONLY", OPUS),            # not a read model
    ("GLEAN_MODEL_OPENAI_ONLY", HAIKU),
    ("GLEAN_MODEL_OPENAI_ONLY", ASTRA),
])
def test_the_boot_check_refuses_a_wrong_setting(key, bad):
    from backend import validate_default_model
    with pytest.raises(RuntimeError) as e:
        validate_default_model(_boot_config(**{key: bad}),
                               warn=lambda m: None)
    assert f"{key}={bad!r}" in str(e.value)
