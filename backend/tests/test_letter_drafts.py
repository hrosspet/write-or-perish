"""First letters' letter screen (COHORT_V1): a letter drafted from a
prepared account, reviewed, edited and submitted as an invitation.

peter is an admin and the founder. "rowan_k" (X id 700) is a prepared
account nobody signed in to: pre-filled public tweets, a profile and an
inferred intentions list a model made. The handles, tweets and texts are
made up. No test makes a network or model request: the Community
Archive, the bucket, the Celery tasks and the Anthropic batch helpers are
stubbed; in-memory SQLite, ENCRYPTION_DISABLED.
"""
import hashlib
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
sys.modules.setdefault("ffmpeg", MagicMock())

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login          # noqa: E402
from backend.extensions import db as _db         # noqa: E402
from backend.models import (                     # noqa: E402
    APICostLog, Cohort, CohortInvitation, Draft, LetterDraft, Node,
    NodeVersion, PrefillBundleLoad, User, UserArtifact, UserProfile,
    UserPrompt,
)
import backend.models as _real_backend_models    # noqa: E402
from backend.utils import letter_drafts as ld    # noqa: E402
from backend.utils import letter_output as lo    # noqa: E402

LD = "backend.utils.letter_drafts"
LO = "backend.utils.letter_output"
CA = "backend.utils.community_archive"


X_ID = "700"
HANDLE = "Rowan_K"

PROFILE = """### SURFACE MAP
Rowan builds small boat kits.

### SHADOW MAP
SHADOW-WORDS that must never reach the letter.

### LIGHT MAP
Rowan teaches strangers to sail."""

INTENTIONS = "# Intentions\n\n## Sail across\n- [ ] a first long trip"

OUTPUT = """### 1. Tweet to reply under
1. 2026-12-01 — "Which knot holds best?" (id 11)

---

### 2. Notes for Peter's first message
- What occupies them: kits.

### 3. The letter, whole, in reading order

**[Opening, same for everyone]**

Dear @Rowan_K,

I'm writing to you.

---

**[For you, public]**

@Rowan_K, you have spent years on boats.

**[For you, covered]**

You make the water less frightening for others.

**[Closing]**

I would like you to try it.

Sage

---

**Read through:** It reads as one letter.

---

### 4. The question for private reflection

**Candidate 1:**

**Question:** What do you want the next boat to teach you?

**What it rests on:** three tweets.

---

**Candidate 2:**

**Question:** Whom do you build for when nobody buys?

**What it rests on:** two threads.

---

**Candidate 3:**

**Question:** What would a slow year on the water ask of you?

---

**My pick:** Candidate 2.

**Reasons:** It is alive now.

---

### 5. Evidence and confidence
High."""


def _make_app():
    from flask_login import LoginManager

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["PUBLIC_BASE_URL"] = "https://loore.org"
    app.config["DEFAULT_LLM_MODEL"] = "claude-opus-5.5"
    app.config["TWITTER_API_KEY"] = "fake"
    app.config["TWITTER_API_SECRET"] = "fake"
    app.config["ANTHROPIC_API_KEY"] = "test-key-not-real"
    app.config["SUPPORTED_MODELS"] = {
        "claude-opus-4.5": {"provider": "anthropic",
                            "api_model": "claude-opus-4-5-20251101",
                            "input_price_per_mtok": 5.0,
                            "output_price_per_mtok": 25.0},
        "gpt-5": {"provider": "openai", "api_model": "gpt-5"},
    }
    _db.init_app(app)
    login_manager = LoginManager(app)

    @app.before_request
    def _fresh_login():
        from flask import g
        g.pop("_login_user", None)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    from backend.routes.cohort import cohort_admin_bp
    from backend.routes.letter_drafts import letter_drafts_bp
    from backend.routes.prompts import prompts_bp
    app.register_blueprint(cohort_admin_bp, url_prefix="/api/admin/cohorts")
    app.register_blueprint(letter_drafts_bp, url_prefix="/api/admin/cohorts")
    app.register_blueprint(prompts_bp, url_prefix="/api/prompts")
    return app


@pytest.fixture
def app():
    _affected = lambda k: (  # noqa: E731
        k == "flask_login" or k.startswith("backend.routes")
        or k in ("backend.models", LD, LO))
    saved = {k: sys.modules[k] for k in list(sys.modules) if _affected(k)}
    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    # The routes and the stubs reach the same letter_drafts as this file
    # (made with these models), whatever an earlier test file imported.
    utils = sys.modules["backend.utils"]
    saved_attrs = {n: utils.__dict__.get(n)
                   for n in ("letter_drafts", "letter_output")}
    sys.modules[LD], sys.modules[LO] = ld, lo
    utils.letter_drafts, utils.letter_output = ld, lo
    for _k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[_k]

    app = _make_app()
    with app.app_context():
        _db.create_all()
        _db.session.add_all([
            User(username="peter", default_ai_usage="chat", approved=True,
                 is_admin=True, email="peter@example.com"),
            User(username="olga", default_ai_usage="chat", approved=True,
                 is_admin=True, email="olga@example.com"),
            User(username="eve", default_ai_usage="chat", approved=True,
                 email="eve@example.com"),
        ])
        _db.session.commit()
        app.config["COHORT_V1"] = True
        app.config["PAYMENTS_ENABLED"] = False
        yield app
        _db.session.remove()
        _db.drop_all()

    for k in [k for k in list(sys.modules) if _affected(k)]:
        del sys.modules[k]
    sys.modules.update(saved)
    for name, value in saved_attrs.items():
        if value is None:
            utils.__dict__.pop(name, None)
        else:
            setattr(utils, name, value)


class Calls:
    def __init__(self):
        self.items = []

    def __call__(self, *a, **kw):
        self.items.append((a, kw))


def _modules(name):
    """The module *name* in sys.modules and its package's attribute of
    that name, when they are two objects."""
    import importlib
    found = [importlib.import_module(name)]
    package, _, short = name.rpartition(".")
    other = getattr(importlib.import_module(package), short, None)
    if other is not None and other is not found[0]:
        found.append(other)
    return found


def _patch_all(monkeypatch, name, attr, value):
    for module in _modules(name):
        monkeypatch.setattr(module, attr, value)


@pytest.fixture(autouse=True)
def stubs(monkeypatch):
    """Every path that would leave this machine, stubbed: the archive's
    X id lookup, the bucket, the steps' tasks, the generation task, the
    archive's API and the batch helpers. Each on the module in
    sys.modules and on its package's attribute, should an earlier test
    file have left the two apart (the code reads both ways)."""
    from backend.utils import x_identity

    def patch(name, attr, value):
        _patch_all(monkeypatch, name, attr, value)

    def resolve(handle, **kw):
        if handle.lower() != HANDLE.lower():
            raise x_identity.XIdUnresolved("not-in-archive", "Not found.")
        return x_identity.ResolvedX(x_id=X_ID, source="community-archive",
                                    username=HANDLE, display_name=None)
    patch("backend.utils.x_identity", "resolve_x_id", resolve)
    patch(LD, "_bundle_check", lambda handle: {
        "error": "Prepared material is switched off here.",
        "code": "disabled"})
    s = {"dispatched": Calls(), "tweets": Calls(), "profile": Calls(),
         "intentions": Calls(), "loads": Calls(), "submitted": [],
         "deleted": Calls(), "task_states": {}, "archive": [],
         "collect": None, "cancelled": [], "tokens": 50_000}
    patch(LD, "_dispatch_generation", s["dispatched"])

    def start_tweets(user, handle):
        s["tweets"](user.id, handle)
        return "task-tweets"
    patch(LD, "_start_tweets", start_tweets)

    def start_profile(user):
        s["profile"](user.id)
        user.profile_needs_full_regen = True
        _db.session.commit()
        return {"queued": True}
    patch(LD, "_start_profile", start_profile)

    def start_intentions(user, confirmed=None):
        s["intentions"](user.id, confirmed)
        return "task-intentions"
    patch(LD, "_start_intentions", start_intentions)
    patch(LD, "_task_state",
          lambda tid: s["task_states"].get(tid, ("PENDING", None)))
    patch(LD, "_chain_continues", lambda user, latest: False)
    patch(LD, "_input_tokens", lambda messages, key: s["tokens"])

    def v1_get(path, params=None, **kw):
        s["archive"].append((path, dict(params or {})))
        if path == "/accounts":
            return {"data": [{"account_id": X_ID, "username": HANDLE,
                              "account_display_name": "Rowan K.",
                              "bio": "Boats.", "location": "Coast",
                              "website": "rowan.example", "num_followers": 10,
                              "num_following": 5, "num_tweets": 420,
                              "num_likes": 99}]}
        raise AssertionError(path)
    patch(CA, "_v1_get", v1_get)

    def tweets_page(account_id, cursor=None, order="asc", limit=200, **kw):
        s["archive"].append(("page", {"cursor": cursor, "order": order,
                                      "limit": limit}))
        start = int(cursor or 0)
        rows = [{"tweet_id": str(1000 - i), "created_at":
                 f"2026-12-0{1 + (i % 5)}T10:0{i % 10}:00.000Z",
                 "full_text": f"tweet {i}", "favorite_count": i % 3,
                 "reply_to_username": "sam" if i % 2 else None,
                 "reply_to_tweet_id": str(5000 + i) if i % 2 else None,
                 "retweeted_tweet_id": None}
                for i in range(start, start + limit)]
        return rows, str(start + limit)
    patch(CA, "v1_account_tweets_page", tweets_page)

    def pages(path, params, **kw):
        ids = params["ids"].split(",")
        s["archive"].append((path, {"ids": len(ids)}))
        yield [{"tweet_id": i, "full_text": f"parent {i}\nsecond line"}
               for i in ids]
    patch(CA, "_v1_pages", pages)

    def submit_one(key, custom_id, api_model, messages, max_tokens, **kw):
        s["submitted"].append({"custom_id": custom_id, "api_model": api_model,
                               "text": messages[0]["content"],
                               "max_tokens": max_tokens})
        return "msgbatch_test_1"
    patch("backend.utils.llm_batch", "anthropic_batch_submit_one", submit_one)

    def collect_one(key, batch_id, custom_id):
        if isinstance(s["collect"], Exception):
            raise s["collect"]
        return s["collect"] or ("in_progress", None)
    patch("backend.utils.llm_batch", "anthropic_batch_collect_one", collect_one)
    patch("backend.utils.anthropic_batch_deletion", "delete_now", s["deleted"])
    patch("backend.utils.llm_batch", "anthropic_batch_cancel_one",
          lambda key, batch_id, **kw: s["cancelled"].append(batch_id))
    return s


# ── Helpers ─────────────────────────────────────────────────────────────

def _user(name):
    return User.query.filter_by(username=name).first()


def _client(app, name):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(_user(name).id)
        sess["_fresh"] = True
    return client


def _cohort(owner="peter"):
    cohort = Cohort(name="December letters",
                    about="Dear @[handle],", founder_name="Peter",
                    owner_user_id=_user(owner).id)
    _db.session.add(cohort)
    _db.session.commit()
    return cohort.id


def _prepared(tweets=2, intentions=True):
    """A prepared account: pre-filled tweets, a profile and an inferred
    intentions list, nobody ever signed in."""
    user = User(username="rowan_k", twitter_id=X_ID, approved=False,
                default_ai_usage="chat", prefilled_handle=HANDLE)
    _db.session.add(user)
    _db.session.flush()
    for i in range(tweets):
        node = Node(user_id=user.id, human_owner_id=user.id,
                    node_type="user", privacy_level="private",
                    ai_usage="chat", origin="twitter",
                    provenance="prefill_ca")
        node.set_content(f"a public tweet {i}")
        _db.session.add(node)
    profile = UserProfile(user_id=user.id, generated_by="claude-opus-5.5",
                          generation_type="integration", tokens_used=10)
    profile.set_content(PROFILE)
    _db.session.add(profile)
    if intentions:
        art = UserArtifact(user_id=user.id, kind="intentions",
                           title="Intentions", generated_by="claude-opus-5.5",
                           tokens_used=500)
        art.set_content(INTENTIONS)
        _db.session.add(art)
    # A profile build saves "default" prompt rows; they are not a person's.
    prompt = UserPrompt(user_id=user.id, prompt_key="profile_generation",
                        title="Profile Generation", generated_by="default")
    prompt.set_content("x")
    _db.session.add(prompt)
    _db.session.commit()
    return user


def _base(cid):
    return f"/api/admin/cohorts/{cid}/letter-drafts"


def _find(app, cid, handle=HANDLE, who="peter"):
    r = _client(app, who).post(_base(cid), json={"x_handle": handle})
    return r


def _generate(app, cid, did, stubs, output=OUTPUT, usage=(40_000, 6_000)):
    c = _client(app, "peter")
    r = c.post(f"{_base(cid)}/{did}/steps/generate")
    assert r.status_code == 202, r.get_json()
    draft = _db.session.get(LetterDraft, did)
    assert ld.submit_generation(did, draft.run_id) == "submitted"
    stubs["collect"] = ("ended", {
        "content": output, "input_tokens": usage[0],
        "output_tokens": usage[1], "batch": True, "truncated": False,
        "refused": False})
    ld.poll()
    return c.get(f"{_base(cid)}/{did}").get_json()["draft"]


# ── The output parser ───────────────────────────────────────────────────

def test_the_parser_reads_the_letter_questions_pick_and_sections():
    out = lo.parse_output(OUTPUT)
    assert out["letter_found"] is True and out["problems"] == []
    assert out["parts"]["opening"] == "Dear @Rowan_K,\n\nI'm writing to you."
    assert out["parts"]["public"] == "@Rowan_K, you have spent years on boats."
    assert out["parts"]["covered"].startswith("You make the water")
    assert out["parts"]["closing"] == "I would like you to try it.\n\nSage"
    assert [q["text"] for q in out["questions"]] == [
        "What do you want the next boat to teach you?",
        "Whom do you build for when nobody buys?",
        "What would a slow year on the water ask of you?"]
    assert "three tweets" in out["questions"][0]["notes"]
    assert out["pick"] == 1 and "alive now" in out["pick_note"]
    assert out["sections"]["tweets"].startswith("1. 2026-12-01")
    assert out["sections"]["notes"].startswith("- What occupies")
    assert out["sections"]["evidence"] == "High."
    assert out["sections"]["read_through"] == "It reads as one letter."


def test_the_parser_reads_the_other_shapes_the_model_writes():
    text = OUTPUT.replace("### ", "# ")
    text = text.replace("**Question:** What do", "*Question:* What do")
    text = text.replace("**Question:** Whom do you build for when nobody "
                        "buys?", "*Whom do you build for when nobody buys?*")
    text = text.replace("**My pick:** Candidate 2.", "**Pick:** Candidate 3.")
    text = text.replace("**[For you, public]**",
                        "**[For you, public]** (80 to 140 words)")
    out = lo.parse_output(text)
    assert out["letter_found"] is True
    assert out["parts"]["public"] == "@Rowan_K, you have spent years on boats."
    assert [q["text"] for q in out["questions"]][:2] == [
        "What do you want the next boat to teach you?",
        "Whom do you build for when nobody buys?"]
    assert out["pick"] == 2


def test_a_none_pick_and_an_output_it_cannot_read():
    out = lo.parse_output(OUTPUT.replace("**My pick:** Candidate 2.",
                                         "**My pick:** NONE"))
    assert out["pick"] is None and out["pick_note"].startswith("**My pick:**")
    bad = lo.parse_output("I could not do this.")
    assert bad["letter_found"] is False
    assert bad["parts"] == {"opening": "", "public": "", "covered": "",
                            "closing": ""}
    assert "no public block" in bad["problems"]
    assert lo.parse_output(None)["letter_found"] is False


# ── The model's input ───────────────────────────────────────────────────

def test_the_profile_goes_without_its_shadow_map():
    kept = ld.profile_without_shadow(PROFILE)
    assert "SHADOW" not in kept
    assert kept.startswith("### SURFACE MAP") and "### LIGHT MAP" in kept
    numbered = PROFILE.replace("### SHADOW MAP", "### SECTION 2: SHADOW MAP")
    assert "SHADOW-WORDS" not in ld.profile_without_shadow(numbered)
    last = "### SURFACE MAP\nA.\n\n### SHADOW MAP\nSHADOW-WORDS"
    assert ld.profile_without_shadow(last) == "### SURFACE MAP\nA."
    with pytest.raises(ld.LetterInputError):
        ld.profile_without_shadow("A profile without its parts.")


def test_the_tweets_are_written_as_the_prompt_reads_them():
    account = {"username": HANDLE, "account_display_name": "Rowan K.",
               "bio": "Boats.", "location": None, "website": "r.example",
               "num_followers": 10, "num_following": 5, "num_tweets": 420,
               "num_likes": None}
    tweets = [
        {"tweet_id": "3", "created_at": "2026-12-02T09:05:00.000Z",
         "full_text": "two\nlines", "favorite_count": 4,
         "reply_to_username": "sam", "reply_to_tweet_id": "9"},
        {"tweet_id": "2", "created_at": "2026-12-01T08:00:00Z",
         "full_text": "RT @sam: theirs", "favorite_count": 0,
         "retweeted_tweet_id": "8"},
    ]
    text = ld.render_tweets(account, tweets,
                            {"9": {"full_text": "parent\nmore"}})
    assert text.split("\n") == [
        "# @Rowan_K (Rowan K.)", "", "Bio: Boats.", "Location:",
        "Website: r.example",
        "Followers: 10 | Following: 5 | Tweets in CA: 420 | Likes: unknown",
        "",
        "2026-12-02 09:05 | [reply to @sam] two", "lines | likes 4",
        "    > parent", "    > more",
        "2026-12-01 08:00 | [RT] RT @sam: theirs | likes 0"]


def test_the_input_is_built_as_peters_script_builds_it(app, stubs):
    user = _prepared()
    text, spelled = ld.build_input(user, "rowan_k")
    assert spelled == HANDLE
    assert text.startswith(ld.prompt_text().rstrip() + "\n\n# The person: "
                           "@Rowan_K\n\n## Their intentions list\n\n"
                           "### Intentions\n\n#### Sail across")
    assert "## The prepared profile (surface and light parts)\n\n### " \
           "SURFACE MAP" in text
    assert "SHADOW" not in text.split("# The person:")[1]
    tweets = text.split("## Their newest public tweets, with the tweets "
                        "they replied to\n\n")[1]
    lines = [ln for ln in tweets.split("\n") if " | likes " in ln]
    assert len(lines) == ld.TWEET_COUNT == 400
    # Two pages of 200, newest first; the replied-to tweets by id, 100 a
    # lookup.
    pages = [p for p in stubs["archive"] if p[0] == "page"]
    assert [p[1]["order"] for p in pages] == ["desc", "desc"]
    lookups = [p for p in stubs["archive"] if p[0] == "/tweets"]
    assert [p[1]["ids"] for p in lookups] == [100, 100]
    assert "    > parent" in tweets


def test_without_an_intentions_list_the_input_says_so(app, stubs):
    user = _prepared(intentions=False)
    text, _ = ld.build_input(user, HANDLE)
    assert "\n\nThere is no intentions list.\n\n" in text


def test_an_archive_account_with_another_x_id_is_refused(app, stubs):
    user = _prepared()
    user.twitter_id = "701"
    _db.session.commit()
    with pytest.raises(ld.LetterInputError):
        ld.build_input(user, HANDLE)


# ── The privacy rule ────────────────────────────────────────────────────

def test_a_prepared_account_is_public_only(app):
    user = _prepared()
    # A bundle load marks every account it fills as read privately; this
    # rule does not read that mark (the difference from
    # writing_is_public_only).
    user.profile_private_read = True
    _db.session.commit()
    assert ld.source_refusal(user) is None


@pytest.mark.parametrize("change", [
    "signed_in", "terms", "x_sign_in", "seed_answer", "own_entry",
    "edited_entry", "own_profile", "own_intentions", "edited_intentions",
    "memory", "own_prompt", "draft", "other_reply", "ai_none"])
def test_any_sign_of_a_person_refuses_the_account(app, change):
    user = _prepared()
    node = Node.query.filter_by(user_id=user.id).first()
    now = datetime.utcnow()
    if change == "signed_in":
        user.last_seen_at = now
    elif change == "terms":
        user.accepted_terms_at = now
    elif change == "x_sign_in":
        user.twitter_handle = "rowan_k"
    elif change == "seed_answer":
        user.prefill_consent = "yes"
    elif change == "own_entry":
        own = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                   privacy_level="private", ai_usage="chat")
        own.set_content("written in Loore")
        _db.session.add(own)
    elif change == "edited_entry":
        version = NodeVersion(node_id=node.id)
        version.set_content("before the edit")
        _db.session.add(version)
    elif change == "own_profile":
        p = UserProfile(user_id=user.id, generated_by="user")
        p.set_content("mine")
        _db.session.add(p)
    elif change == "own_intentions":
        a = UserArtifact(user_id=user.id, kind="intentions", title="I",
                         generated_by="user", tokens_used=0)
        a.set_content("mine")
        _db.session.add(a)
    elif change == "edited_intentions":
        a = UserArtifact.query.filter_by(user_id=user.id).first()
        a.updated_at = now
    elif change == "memory":
        a = UserArtifact(user_id=user.id, kind="memory", title="Memory",
                         generated_by="claude-opus-5.5", tokens_used=0)
        a.set_content("remembered")
        _db.session.add(a)
    elif change == "own_prompt":
        p = UserPrompt(user_id=user.id, prompt_key="textmode", title="T",
                       generated_by="user")
        p.set_content("mine")
        _db.session.add(p)
    elif change == "draft":
        _db.session.add(Draft(user_id=user.id, content="half a thought"))
    elif change == "other_reply":
        reply = Node(user_id=_user("eve").id, human_owner_id=_user("eve").id,
                     parent_id=node.id, node_type="user",
                     privacy_level="private", ai_usage="chat")
        reply.set_content("a reply")
        _db.session.add(reply)
    elif change == "ai_none":
        user.default_ai_usage = "none"
    _db.session.commit()
    refusal = ld.source_refusal(user)
    assert refusal is not None, change


def test_steps_refuse_a_used_account_and_the_screen_says_write_it_by_hand(
        app, stubs):
    cid = _cohort()
    user = _prepared()
    user.last_seen_at = datetime.utcnow()
    _db.session.commit()
    r = _find(app, cid)
    assert r.status_code == 201
    draft = r.get_json()["draft"]
    assert draft["used"]["code"] == "used"
    assert "by hand" in draft["used"]["message"]
    assert draft["find"]["account"]["sign_in"] == "signed-in"
    c = _client(app, "peter")
    for step in ("tweets", "profile", "intentions", "generate"):
        r = c.post(f"{_base(cid)}/{draft['id']}/steps/{step}")
        assert r.status_code == 409, step
        assert r.get_json()["code"] == "letter_used"
    r = c.post(f"{_base(cid)}/{draft['id']}/steps/load")
    assert r.status_code == 202
    load = r.get_json()["draft"]["steps"]["load"]
    assert load["state"] == "skipped" and "someone uses" in load["note"]
    assert not stubs["tweets"].items and not stubs["dispatched"].items
    # The review holds nothing derived from the account.
    assert r.get_json()["draft"]["review"] is None


def test_the_task_checks_again_before_it_reads_anything(app, stubs):
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/steps/generate")
    assert r.status_code == 202
    draft = _db.session.get(LetterDraft, did)
    # The person signs in before the task runs.
    user.last_seen_at = datetime.utcnow()
    _db.session.commit()
    assert ld.submit_generation(did, draft.run_id) == "refused"
    assert stubs["archive"] == [] and stubs["submitted"] == []
    assert _db.session.get(LetterDraft, did).state == "failed"


def test_an_account_on_another_providers_model_is_not_sent(app, stubs):
    cid = _cohort()
    user = _prepared()
    user.preferred_model = "gpt-5"
    _db.session.commit()
    did = _find(app, cid).get_json()["draft"]["id"]
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/steps/generate")
    assert r.status_code == 409
    assert r.get_json()["code"] == "letter_provider"
    assert not stubs["dispatched"].items


# ── Access ──────────────────────────────────────────────────────────────

def test_flag_admin_and_owner_gates(app):
    cid = _cohort()
    assert _client(app, "eve").get(_base(cid)).status_code == 403
    assert _client(app, "olga").get(_base(cid)).status_code == 404
    assert _client(app, "peter").get(_base(cid)).status_code == 200
    app.config["COHORT_V1"] = False
    assert _client(app, "peter").get(_base(cid)).status_code == 404
    # The beat does nothing while the flag is off.
    assert ld.poll() == {"skipped": "off"}


def test_the_prompt_ships_hidden_from_the_prompts_page(app):
    path = ld.prompt_path()
    assert os.path.basename(path) == "first_letter.md"
    with open(path, encoding="utf-8") as f:
        text = f.read()
    assert "[handle]" in text and "### 4. The question" in text
    assert ld.prompt_version() == hashlib.sha256(
        text.encode("utf-8")).hexdigest()
    c = _client(app, "peter")
    keys = [p["prompt_key"] for p in c.get("/api/prompts/").get_json()[
        "prompts"]]
    assert keys and not [k for k in keys if "letter" in k and k != (
        "letter_from_the_future")]
    for key in ("first_letter", "first_letter.md"):
        assert c.get(f"/api/prompts/{key}").status_code == 404
        assert c.put(f"/api/prompts/{key}",
                     json={"content": "x"}).status_code == 404


# ── The steps ───────────────────────────────────────────────────────────

def test_find_reports_the_bucket_the_account_and_its_sign_in(app, stubs,
                                                             monkeypatch):
    cid = _cohort()
    _patch_all(monkeypatch, LD, "_bundle_check", lambda handle: {
        "x_id": X_ID, "bundle": {
            "handle": HANDLE, "exported_at": "2026-11-20T00:00:00Z",
            "newest_entry_at": "2026-11-19T00:00:00Z",
            "counts": {"nodes": 1200, "profiles": 6}}})
    r = _find(app, cid, "@rowan_k")
    assert r.status_code == 201
    d = r.get_json()["draft"]
    assert d["handle"] == HANDLE and d["x_id"] == X_ID
    assert d["find"]["bundle"]["counts"]["nodes"] == 1200
    assert d["find"]["account"] is None and d["used"] is None
    # The same handle again: the same draft.
    assert _find(app, cid, HANDLE).get_json()["draft"]["id"] == d["id"]
    user = _prepared()
    d = _client(app, "peter").post(
        f"{_base(cid)}/{d['id']}/find").get_json()["draft"]
    assert d["find"]["account"]["user_id"] == user.id
    assert d["find"]["account"]["sign_in"] == "never"
    assert _find(app, cid, "not a handle!").status_code == 400


def test_the_load_step_follows_the_bundle_load(app, stubs, monkeypatch):
    cid = _cohort()
    _patch_all(monkeypatch, LD, "_bundle_check", lambda handle: {
        "x_id": X_ID, "bundle": {"handle": HANDLE, "counts": {}}})
    did = _find(app, cid).get_json()["draft"]["id"]
    user = _prepared()
    load = PrefillBundleLoad(user_id=user.id, x_id=X_ID, origin="admin",
                             status="queued", stage="header",
                             bundle_sha256="0" * 64)
    _db.session.add(load)
    _db.session.commit()
    seen = []

    def start(handle, admin_id):
        seen.append((handle, admin_id))
        return load, None
    _patch_all(monkeypatch, LD, "_start_bundle_load", start)
    c = _client(app, "peter")
    d = c.post(f"{_base(cid)}/{did}/steps/load").get_json()["draft"]
    assert seen == [(X_ID, _user("peter").id)]
    assert d["steps"]["load"]["state"] == "running"
    load.status, load.created_count = "done", 1200
    _db.session.commit()
    d = c.get(f"{_base(cid)}/{did}").get_json()["draft"]
    assert d["steps"]["load"]["state"] == "done"
    assert "1200 entries" in d["steps"]["load"]["note"]


def test_without_material_the_load_opens_an_account(app, stubs, monkeypatch):
    cid = _cohort()
    did = _find(app, cid).get_json()["draft"]["id"]
    opened = []

    def open_account(handle, admin_id):
        opened.append(handle)
        user = User(username="rowan_k", twitter_id=X_ID, approved=False)
        _db.session.add(user)
        _db.session.commit()
        return user
    _patch_all(monkeypatch, LD, "_open_account", open_account)
    d = _client(app, "peter").post(
        f"{_base(cid)}/{did}/steps/load").get_json()["draft"]
    assert opened == [HANDLE]
    assert d["steps"]["load"]["state"] == "done"
    assert d["account"]["username"] == "rowan_k"


def test_tweets_profile_and_intentions_steps(app, stubs):
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    c = _client(app, "peter")
    url = f"{_base(cid)}/{did}"
    d = c.post(f"{url}/steps/tweets").get_json()["draft"]
    assert stubs["tweets"].items == [((user.id, HANDLE), {})]
    assert d["steps"]["tweets"]["state"] == "running"
    # One step at a time.
    assert c.post(f"{url}/steps/profile").status_code == 409
    stubs["task_states"]["task-tweets"] = ("SUCCESS", {"created": 12})
    d = c.get(url).get_json()["draft"]
    assert d["steps"]["tweets"]["state"] == "done"
    assert d["steps"]["tweets"]["note"] == "12 new tweets brought in."

    d = c.post(f"{url}/steps/profile").get_json()["draft"]
    assert d["steps"]["profile"]["state"] == "running"
    user = _db.session.get(User, user.id)
    user.profile_needs_full_regen = False
    new = UserProfile(user_id=user.id, generated_by="claude-opus-5.5",
                      generation_type="integration",
                      created_at=datetime.utcnow() + timedelta(seconds=5))
    new.set_content(PROFILE)
    _db.session.add(new)
    _db.session.commit()
    assert c.get(url).get_json()["draft"]["steps"]["profile"]["state"] == \
        "done"

    d = c.post(f"{url}/steps/intentions").get_json()["draft"]
    assert stubs["intentions"].items == [((user.id, None), {})]
    stubs["task_states"]["task-intentions"] = ("FAILURE", "No key.")
    d = c.get(url).get_json()["draft"]
    assert d["steps"]["intentions"] == {**d["steps"]["intentions"],
                                        "state": "failed", "error": "No key."}


def test_a_profile_build_that_ends_without_a_version_fails(app, stubs):
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    c = _client(app, "peter")
    c.post(f"{_base(cid)}/{did}/steps/profile")
    user = _db.session.get(User, user.id)
    user.profile_needs_full_regen = False
    user.profile_seed_error = "Unsupported model"
    _db.session.commit()
    step = c.get(f"{_base(cid)}/{did}").get_json()["draft"]["steps"][
        "profile"]
    assert step["state"] == "failed" and "Unsupported model" in step["error"]


# ── Generating, reviewing, submitting ───────────────────────────────────

def test_generate_review_edit_and_submit(app, stubs):
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    d = _generate(app, cid, did, stubs)
    sent = stubs["submitted"][0]
    assert sent["api_model"] == "claude-opus-4-5-20251101"
    assert sent["max_tokens"] == 12_000
    assert sent["text"].startswith(ld.prompt_text().rstrip())
    assert d["generation"]["state"] == "ready"
    assert d["generation"]["prompt_version"] == ld.prompt_version()
    # 40,000 in and 6,000 out at the batch price: $0.175.
    assert d["generation"]["cost_usd"] == 0.175
    assert d["generation"]["estimate_usd"] == round(0.175, 2)
    row = APICostLog.query.filter_by(request_type="letter_draft").one()
    assert row.user_id == user.id and row.cost_microdollars == 175_000
    assert stubs["deleted"].items == [((["msgbatch_test_1"], "letter_draft"),
                                       {})]
    review = d["review"]
    assert review["raw"] == OUTPUT
    assert review["parts"]["public"].startswith("@Rowan_K, you have")
    assert review["chosen"] == 1 and review["model_pick"] == 1
    assert len(review["question_notes"]) == 3
    assert review["sections"]["read_through"] == "It reads as one letter."

    c = _client(app, "peter")
    url = f"{_base(cid)}/{did}"
    r = c.put(url, json={"parts": {"public": "@Rowan_K, you build boats."},
                         "questions": ["Q one?", "Q two?", "Q three, mine?"],
                         "chosen": 2})
    assert r.status_code == 200
    review = r.get_json()["draft"]["review"]
    assert review["parts"]["public"] == "@Rowan_K, you build boats."
    assert review["parts"]["closing"] == "I would like you to try it.\n\nSage"
    assert c.put(url, json={"chosen": 5}).status_code == 400

    r = c.post(f"{url}/submit")
    assert r.status_code == 201, r.get_json()
    d = r.get_json()["draft"]
    assert d["invitation"]["link"].startswith("/invitation/")
    inv = _db.session.get(CohortInvitation, d["invitation"]["id"])
    assert inv.x_handle == "rowan_k" and inv.x_id == X_ID
    assert inv.get_opening() == "Dear @Rowan_K,\n\nI'm writing to you."
    assert inv.get_letter() == "@Rowan_K, you build boats."
    assert inv.get_letter_private() == (
        "You make the water less frightening for others.\n\n"
        "I would like you to try it.\n\nSage")
    assert inv.get_first_question() == "Q three, mine?"
    # Made by the manual form's code: the account approved by hand.
    assert _db.session.get(User, user.id).approved is True
    assert c.post(f"{url}/submit").status_code == 409
    assert c.post(f"{url}/steps/generate").get_json()["code"] == \
        "letter_submitted"
    assert c.put(url, json={"chosen": 0}).status_code == 409


def test_no_chosen_question_means_lorees_default(app, stubs):
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs, output=OUTPUT.replace(
        "**My pick:** Candidate 2.", "**My pick:** NONE"))
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/submit")
    assert r.status_code == 201
    inv = _db.session.get(CohortInvitation,
                          r.get_json()["draft"]["invitation"]["id"])
    assert inv.get_first_question() == ""


def test_an_output_that_cannot_be_parsed_keeps_its_raw_text(app, stubs):
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    d = _generate(app, cid, did, stubs, output="Something else entirely.")
    assert d["generation"]["state"] == "ready"
    assert d["review"]["raw"] == "Something else entirely."
    assert d["review"]["letter_found"] is False
    assert d["review"]["parts"]["public"] == ""
    assert d["review"]["problems"]
    # He fills the parts by hand; they are what is submitted.
    c = _client(app, "peter")
    c.put(f"{_base(cid)}/{did}", json={"parts": {"public": "By hand."}})
    assert c.get(f"{_base(cid)}/{did}").get_json()["draft"]["review"][
        "parts"]["public"] == "By hand."


def test_his_edits_win_over_a_newer_output_until_he_drops_them(app, stubs):
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs)
    c = _client(app, "peter")
    url = f"{_base(cid)}/{did}"
    c.put(url, json={"parts": {"public": "HIS WORDS"}})
    newer = OUTPUT.replace("you have spent years on boats", "NEWER WORDS")
    d = _generate(app, cid, did, stubs, output=newer)
    assert d["review"]["parts"]["public"] == "HIS WORDS"
    assert d["review"]["newer_output"] is True
    assert d["review"]["raw"] == newer
    assert d["generation"]["total_cost_usd"] == 0.35
    d = c.delete(f"{url}/edits").get_json()["draft"]
    assert "NEWER WORDS" in d["review"]["parts"]["public"]
    assert d["review"]["newer_output"] is False


def test_a_failed_batch_and_a_lost_task(app, stubs):
    from backend.utils.llm_batch import BatchItemFailed
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    c = _client(app, "peter")
    c.post(f"{_base(cid)}/{did}/steps/generate")
    draft = _db.session.get(LetterDraft, did)
    ld.submit_generation(did, draft.run_id)

    stubs["collect"] = BatchItemFailed("errored")
    ld.poll()
    d = c.get(f"{_base(cid)}/{did}").get_json()["draft"]
    assert d["generation"]["state"] == "failed"
    assert "Generate again" in d["generation"]["error"]
    # A request whose task never ran is failed after SUBMIT_TIMEOUT.
    c.post(f"{_base(cid)}/{did}/steps/generate")
    draft = _db.session.get(LetterDraft, did)
    draft.requested_at = datetime.utcnow() - ld.SUBMIT_TIMEOUT \
        - timedelta(minutes=1)
    _db.session.commit()
    d = c.get(f"{_base(cid)}/{did}").get_json()["draft"]
    assert d["generation"]["state"] == "failed"


def test_run_steps_2_to_6_without_intentions(app, stubs, monkeypatch):
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    c = _client(app, "peter")
    url = f"{_base(cid)}/{did}"
    d = c.post(f"{url}/run", json={}).get_json()["draft"]
    # The account exists and the bucket has nothing: load is skipped, the
    # tweets step starts.
    assert d["steps"]["load"]["state"] == "skipped"
    assert d["steps"]["tweets"]["state"] == "running"
    assert d["chain"]["steps"] == ["load", "tweets", "profile", "generate"]
    stubs["task_states"]["task-tweets"] = ("SUCCESS", {"created": 3})
    # A page's request records the step done; only the beat starts the
    # next one, so two requests at once never start it twice.
    d = c.get(url).get_json()["draft"]
    assert d["steps"]["tweets"]["state"] == "done"
    assert not stubs["profile"].items
    ld.poll()
    assert stubs["profile"].items == [((user.id,), {})]
    user = _db.session.get(User, user.id)
    user.profile_needs_full_regen = False
    new = UserProfile(user_id=user.id, generated_by="claude-opus-5.5",
                      generation_type="integration",
                      created_at=datetime.utcnow() + timedelta(seconds=5))
    new.set_content(PROFILE)
    _db.session.add(new)
    _db.session.commit()
    ld.poll()
    assert len(stubs["dispatched"].items) == 1
    assert not stubs["intentions"].items
    draft = _db.session.get(LetterDraft, did)
    ld.submit_generation(did, draft.run_id)
    stubs["collect"] = ("ended", {"content": OUTPUT, "input_tokens": 10,
                                  "output_tokens": 10, "batch": True})
    ld.poll()
    d = c.get(url).get_json()["draft"]
    assert d["generation"]["state"] == "ready"
    assert d["chain"]["done"] is True and d["chain"]["error"] is None


def test_run_steps_with_intentions_and_a_failure_stops_the_chain(app, stubs):
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    c = _client(app, "peter")
    url = f"{_base(cid)}/{did}"
    d = c.post(f"{url}/run", json={"intentions": True}).get_json()["draft"]
    assert d["chain"]["steps"] == ["load", "tweets", "profile", "intentions",
                                   "generate"]
    stubs["task_states"]["task-tweets"] = ("FAILURE", "Archive down.")
    d = c.get(url).get_json()["draft"]
    assert d["chain"]["done"] is True
    assert d["chain"]["error"] == "Bring in the newest tweets: Archive down."
    assert not stubs["profile"].items
    # A step's own button works again.
    assert c.post(f"{url}/steps/tweets").status_code == 202


# ── Deleting ────────────────────────────────────────────────────────────

def test_a_deleted_invitation_takes_its_draft(app, stubs):
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs)
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/submit")
    inv = _db.session.get(CohortInvitation,
                          r.get_json()["draft"]["invitation"]["id"])
    _db.session.delete(inv)
    _db.session.commit()
    assert _db.session.get(LetterDraft, did) is None


def test_deleting_the_account_deletes_its_drafts(app, stubs):
    from backend.utils import user_purge
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs)
    assert (LetterDraft, "letter_draft") in user_purge._USER_TABLES
    assert user_purge.count_user_data(user.id)["letter_draft"] == 1
    user_purge.purge_user_content(user.id)
    assert _db.session.get(LetterDraft, did) is None
    assert user_purge.count_user_data(user.id)["letter_draft"] == 0


# ── The draft's preview cards ───────────────────────────────────────────

def _assets(app, tmp_path):
    import json
    folder = tmp_path / "letter-assets"
    folder.mkdir()
    (folder / "previews.json").write_text(json.dumps({
        "links": {
            "x.com/someone/status/1": {"site": "X", "kind": "post",
                                       "handle": "someone", "text": "Ours.",
                                       "avatar": "avatar-ours.png"},
            "x.com/other/status/2": {"site": "X", "kind": "post",
                                     "handle": "other", "text": "Not ours.",
                                     "avatar": "avatar-other.png"},
        },
        "notes": {"reflection": {"kind": "note", "text": "A note."},
                  "feeds": {"kind": "note", "text": "Another letter's."}},
    }))
    for name in ("avatar-ours.png", "avatar-other.png"):
        (folder / name).write_bytes(b"\x89PNG\r\n\x1a\n")
    app.config["LETTER_ASSETS_DIR"] = str(folder)


def test_the_founder_gets_the_cards_of_his_drafts_text_only(app, stubs,
                                                            tmp_path):
    _assets(app, tmp_path)
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    url = f"{_base(cid)}/{did}"
    c = _client(app, "peter")
    # No output yet: no cards.
    assert c.get(f"{url}/previews").get_json() == {"links": {}, "notes": {}}
    output = OUTPUT.replace(
        "you have spent years on boats.",
        "you have spent years on [boats](https://twitter.com/Someone/"
        "status/1/).").replace(
        "I'm writing to you.", "[Reflection](#note-reflection) helps.")
    _generate(app, cid, did, stubs, output=output)
    r = c.get(f"{url}/previews")
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "private, no-store"
    cards = r.get_json()
    assert list(cards["links"]) == ["x.com/someone/status/1"]
    assert list(cards["notes"]) == ["reflection"]
    assert cards["links"]["x.com/someone/status/1"]["avatar"] == \
        f"{url}/assets/avatar-ours.png"
    got = c.get(f"{url}/assets/avatar-ours.png")
    assert got.status_code == 200
    assert "private" in got.headers["Cache-Control"]
    got.close()
    # Another letter's picture, a bad name: 404.
    assert c.get(f"{url}/assets/avatar-other.png").status_code == 404
    assert c.get(f"{url}/assets/..%2Fpreviews.json").status_code == 404
    # His saved edit changes what the cards cover.
    c.put(url, json={"parts": {"public": "No links now."}})
    assert c.get(f"{url}/previews").get_json()["links"] == {}
    assert c.get(f"{url}/assets/avatar-ours.png").status_code == 404


def test_nobody_else_gets_a_drafts_cards(app, stubs, tmp_path):
    _assets(app, tmp_path)
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs, output=OUTPUT.replace(
        "on boats.", "on [boats](https://x.com/someone/status/1)."))
    url = f"{_base(cid)}/{did}"
    assert _client(app, "peter").get(f"{url}/previews").get_json()["links"]
    for who, status in (("olga", 404), ("eve", 403)):
        for path in ("previews", "assets/avatar-ours.png"):
            assert _client(app, who).get(f"{url}/{path}").status_code == \
                status, (who, path)
    anon = app.test_client()
    assert anon.get(f"{url}/previews").status_code == 401
    assert anon.get(f"{url}/assets/avatar-ours.png").status_code == 401
    app.config["COHORT_V1"] = False
    assert _client(app, "peter").get(f"{url}/previews").status_code == 404


# ── Batches: always collected, registered, withdrawn with their draft ───

def _send_again(app, cid, did):
    """Generate again, its batch submitted and still out."""
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/steps/generate")
    assert r.status_code == 202, r.get_json()
    draft = _db.session.get(LetterDraft, did)
    assert ld.submit_generation(did, draft.run_id) == "submitted"
    return _db.session.get(LetterDraft, did)


def _batch_row(batch_id="msgbatch_test_1"):
    from backend.models import AnthropicBatchDeletion
    return AnthropicBatchDeletion.query.filter_by(batch_id=batch_id).first()


def test_submit_waits_for_a_generation_and_every_batch_is_collected(app,
                                                                    stubs):
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs)
    stubs["collect"] = None
    _send_again(app, cid, did)
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/submit")
    assert r.status_code == 409 and r.get_json()["code"] == "letter_busy"
    # A draft that has an invitation and still a batch out (made before
    # this rule) is collected all the same: its cost logged, its batch
    # deleted, its text kept beside the submitted draft.
    draft = _db.session.get(LetterDraft, did)
    inv = CohortInvitation(cohort_id=cid, code="c" * 32, x_handle="rowan_k")
    _db.session.add(inv)
    _db.session.flush()
    draft.invitation_id = inv.id
    _db.session.commit()
    stubs["deleted"].items.clear()
    stubs["collect"] = ("ended", {"content": "A LATE DRAFT",
                                  "input_tokens": 10, "output_tokens": 10,
                                  "batch": True})
    ld.poll()
    draft = _db.session.get(LetterDraft, did)
    assert draft.batch_id is None
    assert APICostLog.query.filter_by(
        user_id=user.id, request_type="letter_draft").count() == 2
    assert stubs["deleted"].items == [((["msgbatch_test_1"],
                                        "letter_draft"), {})]
    assert draft.get_raw_output() == OUTPUT
    assert draft.get_unused_output() == "A LATE DRAFT"
    assert ld.drafts_at_work() == []


def test_the_batch_is_registered_and_needed_while_a_draft_waits(app, stubs):
    from backend.utils import anthropic_batch_deletion as abd
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _send_again(app, cid, did)
    row = _batch_row()
    assert row is not None and row.source == "letter_draft"
    assert abd.still_needed(row) is True
    stubs["collect"] = ("ended", {"content": OUTPUT, "input_tokens": 10,
                                  "output_tokens": 10, "batch": True})
    ld.poll()
    assert abd.still_needed(_batch_row()) is False


def test_deleting_a_draft_withdraws_its_batch(app, stubs):
    from backend.utils import anthropic_batch_deletion as abd
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _send_again(app, cid, did)
    r = _client(app, "peter").delete(f"{_base(cid)}/{did}")
    assert r.status_code == 200
    assert stubs["cancelled"] == ["msgbatch_test_1"]
    assert _db.session.get(LetterDraft, did) is None
    assert abd.still_needed(_batch_row()) is False


def test_a_deleted_invitations_draft_leaves_its_batch_to_the_sweep(app,
                                                                   stubs):
    from backend.utils import anthropic_batch_deletion as abd
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _send_again(app, cid, did)
    inv = CohortInvitation(cohort_id=cid, code="d" * 32, x_handle="x")
    _db.session.add(inv)
    _db.session.flush()
    _db.session.get(LetterDraft, did).invitation_id = inv.id
    _db.session.commit()
    _db.session.delete(inv)
    _db.session.commit()
    assert _db.session.get(LetterDraft, did) is None
    # Registered when it was sent; no draft waits for it now, so the
    # hourly sweep cancels and deletes it.
    assert abd.still_needed(_batch_row()) is False


def _purge_stubs(monkeypatch, cancelled):
    from contextlib import contextmanager
    from backend.utils import user_purge as up

    @contextmanager
    def lock():
        yield True
    monkeypatch.setattr(up, "_revoke_tasks", lambda ids: None)
    monkeypatch.setattr(up, "_running_tasks", lambda ids: [])
    monkeypatch.setattr(up, "_profile_batch_lock", lock)
    monkeypatch.setattr(up, "_recent_context_batch_lock", lock)
    monkeypatch.setattr(up, "_cancel_provider_batch",
                        lambda provider, batch_id, key_type="chat":
                        cancelled.append((provider, batch_id)))
    return up


def test_deleting_the_account_withdraws_a_letter_batch(app, stubs,
                                                       monkeypatch):
    from backend.utils import anthropic_batch_deletion as abd
    cancelled = []
    up = _purge_stubs(monkeypatch, cancelled)
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _send_again(app, cid, did)
    result = up.stop_in_flight(user.id)
    assert ("anthropic", "msgbatch_test_1") in cancelled
    assert result.counts["provider_batches_cancelled"] >= 1
    assert _db.session.get(LetterDraft, did).batch_id is None
    up.purge_user_content(user.id)
    assert _db.session.get(LetterDraft, did) is None
    assert abd.still_needed(_batch_row()) is False


def test_delete_all_my_content_cancels_a_letter_batch(app, stubs,
                                                      monkeypatch):
    from backend.models import UserDataPurge
    cancelled = []
    up = _purge_stubs(monkeypatch, cancelled)
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _send_again(app, cid, did)
    now = datetime.utcnow()
    job = UserDataPurge(user_id=user.id, source="user", scope="content",
                        status="scheduled", requested_at=now,
                        scheduled_for=now + timedelta(days=30))
    _db.session.add(job)
    _db.session.commit()
    assert up.cancel_batches_read_before(user.id, job.id, now) >= 1
    assert ("anthropic", "msgbatch_test_1") in cancelled
    # As for the other batches: the beat still collects what ran, with
    # its cost; the purge then deletes the draft.
    assert _db.session.get(LetterDraft, did).batch_id == "msgbatch_test_1"


def test_a_refused_run_never_replaces_a_good_output(app, stubs):
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs)
    _send_again(app, cid, did)
    stubs["collect"] = ("ended", {"content": "I won't write this.",
                                  "input_tokens": 10, "output_tokens": 10,
                                  "batch": True, "refused": True})
    ld.poll()
    d = _client(app, "peter").get(f"{_base(cid)}/{did}").get_json()["draft"]
    assert d["generation"]["state"] == "failed"
    assert "declined" in d["generation"]["error"]
    assert d["generation"]["unused_output"] == "I won't write this."
    assert d["review"]["raw"] == OUTPUT
    assert d["review"]["parts"]["public"].startswith("@Rowan_K, you have")
    # The next good run takes its place and clears the unused text.
    _send_again(app, cid, did)
    stubs["collect"] = ("ended", {"content": OUTPUT, "input_tokens": 10,
                                  "output_tokens": 10, "batch": True})
    ld.poll()
    assert _db.session.get(LetterDraft, did).get_unused_output() == ""


def test_the_profile_step_fails_after_its_timeout(app, stubs):
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    c = _client(app, "peter")
    url = f"{_base(cid)}/{did}"
    c.post(f"{url}/steps/profile")
    assert c.post(f"{url}/steps/generate").status_code == 409
    draft = _db.session.get(LetterDraft, did)
    steps = dict(draft.steps)
    steps["profile"] = dict(steps["profile"], started_at=(
        datetime.utcnow() - ld.PROFILE_STEP_TIMEOUT
        - timedelta(minutes=1)).isoformat() + "Z")
    draft.steps = steps
    _db.session.commit()
    step = c.get(url).get_json()["draft"]["steps"]["profile"]
    assert step["state"] == "failed" and "48 hours" in step["error"]
    assert c.post(f"{url}/steps/generate").status_code == 202
    assert c.post(f"{url}/steps/profile").status_code == 409  # generating


def test_an_input_too_long_is_refused_without_a_request(app, stubs):
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    stubs["tokens"] = ld.input_limit() + 1
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/steps/generate")
    assert r.status_code == 202
    draft = _db.session.get(LetterDraft, did)
    assert ld.submit_generation(did, draft.run_id) == "too_long"
    assert stubs["submitted"] == []
    draft = _db.session.get(LetterDraft, did)
    assert draft.state == "failed" and "Nothing was sent" in draft.error
    assert ld.input_limit() == 200_000 - ld.MAX_TOKENS


# ── The first message of the reflection (utils/first_reflection) ────────

def test_the_first_message_is_drafted_here_and_goes_with_submit(
        app, stubs, monkeypatch):
    """Step 8 of the screen: "Draft it" asks the account's own model for
    the first message (its profile and intentions, the letter, the chosen
    question); the text lands on the draft, he edits it, Submit makes the
    invitation with it, and the thread is made in the account with its
    speech. The thread made ahead is no sign of a person; a deleted
    invitation takes it."""
    from backend.models import FirstMessageDraft
    from backend.utils import first_reflection as fr
    monkeypatch.setitem(app.config, "DEFAULT_LLM_MODEL", "claude-opus-4.5")
    asked, spoken = [], []

    def model(model_id, messages, api_keys, user_id):
        asked.append((model_id, messages))
        return {"content": "Welcome, Rowan. Only you read this. Q three?",
                "input_tokens": 2000, "output_tokens": 40,
                "truncated": False}
    monkeypatch.setattr(fr, "_call_model", model)
    monkeypatch.setattr(fr, "_dispatch_job", lambda job_id: None)
    monkeypatch.setattr(fr, "_dispatch_tts",
                        lambda node_id, user_id: spoken.append(node_id) or "t")
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs)
    c = _client(app, "peter")
    url = f"{_base(cid)}/{did}"
    c.put(url, json={"questions": ["Q one?", "Q two?", "Q three?"],
                     "chosen": 2})
    r = c.post(f"/api/admin/cohorts/{cid}/first-message",
               json={"letter_draft_id": did})
    assert r.status_code == 202, r.get_json()
    job = r.get_json()["job"]
    assert job["model"] == "claude-opus-4.5"
    d = c.get(url).get_json()["draft"]
    assert d["first_message_job"]["state"] == "drafting"
    assert fr.run_job(job["id"]) == "done"
    model_id, (system, instruction) = asked[0]
    assert model_id == "claude-opus-4.5"
    assert "Rowan builds small boat kits." in system["content"]
    assert INTENTIONS.splitlines()[0] in system["content"]
    assert instruction["content"].endswith("Q three?")
    d = c.get(url).get_json()["draft"]
    assert d["first_message_job"]["state"] == "done"
    assert d["review"]["first_message"] == (
        "Welcome, Rowan. Only you read this. Q three?")
    cost = APICostLog.query.filter_by(request_type="cohort_first_message").one()
    assert cost.user_id == user.id
    # His edit wins; it is what Submit takes.
    r = c.put(url, json={"first_message": "Hello Rowan. Q three?"})
    assert r.get_json()["draft"]["review"]["first_message"] == (
        "Hello Rowan. Q three?")
    assert r.get_json()["draft"]["review"]["parts"]["public"]
    r = c.post(f"{url}/submit")
    assert r.status_code == 201, r.get_json()
    inv = _db.session.get(CohortInvitation, r.get_json()["draft"][
        "invitation"]["id"])
    assert inv.get_first_message() == "Hello Rowan. Q three?"
    reply = _db.session.get(Node, inv.reflection_reply_node_id)
    root = _db.session.get(Node, inv.reflection_node_id)
    assert reply.get_content() == "Hello Rowan. Q three?"
    assert root.human_owner_id == user.id and reply.parent_id == root.id
    assert spoken == [reply.id]
    # Loore made the thread, not a person: the account stays one nobody
    # uses, for the privacy rule and for drafting it again.
    assert ld.source_refusal(_db.session.get(User, user.id)) is None
    assert fr.drafting_refusal(_db.session.get(User, user.id)) is None
    assert FirstMessageDraft.query.count() == 1
    # A deleted invitation (before acceptance) takes the thread with it.
    ids = (root.id, reply.id)
    _db.session.delete(inv)
    _db.session.commit()
    _db.session.expire_all()
    assert [_db.session.get(Node, i) for i in ids] == [None, None]
    assert UserPrompt.query.filter_by(
        user_id=user.id, prompt_key="cohort_first_reflection").count() == 0


def test_draft_it_refuses_an_account_someone_uses(app, stubs, monkeypatch):
    from backend.utils import first_reflection as fr
    monkeypatch.setitem(app.config, "DEFAULT_LLM_MODEL", "claude-opus-4.5")
    monkeypatch.setattr(fr, "_dispatch_job", lambda job_id: None)
    cid = _cohort()
    user = _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs)
    user.twitter_handle = "rowan_k"   # an X sign-in: a person
    _db.session.commit()
    r = _client(app, "peter").post(f"/api/admin/cohorts/{cid}/first-message",
                                   json={"letter_draft_id": did})
    assert r.status_code == 409
    assert r.get_json()["code"] == "first_message_used"
