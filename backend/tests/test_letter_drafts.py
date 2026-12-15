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
IW = "backend.utils.intentions_windows"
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


def _window_result(custom_id):
    """A window's list as the window prompt asks for it (made up)."""
    return {"content": ("## Sail across\n- kind: endorsed\n- what: to sail "
                        "across one day\n- evidenced: 2024-01-03 to "
                        "2024-01-20, 3 tweets\n- quote: 2024-01-03 — "
                        f"\"I want to sail across\" ({custom_id})"),
            "input_tokens": 50_000, "output_tokens": 2_000,
            "batch": True, "truncated": False, "refused": False}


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
    # GPT-6 Luna reads the intentions windows (#846); every OpenAI call
    # is stubbed.
    app.config["OPENAI_API_KEY"] = "test-key-not-real"
    from backend.config import Config
    app.config["SUPPORTED_MODELS"] = {
        "claude-opus-4.5": {"provider": "anthropic",
                            "api_model": "claude-opus-4-5-20251101",
                            "input_price_per_mtok": 5.0,
                            "output_price_per_mtok": 25.0},
        "gpt-5": {"provider": "openai", "api_model": "gpt-5"},
        # The intentions step (#846): the account's model (the merge) and
        # the profile windows' models, as configured.
        **{k: Config.SUPPORTED_MODELS[k] for k in (
            "claude-opus-5.5", "claude-haiku-5.5", "gpt-6-luna",
            "gpt-6.2-astra", "gpt-6.1-sol")},
    }
    app.config.update(
        PROFILE_VERSION_MODEL_ANTHROPIC="claude-haiku-5.5",
        PROFILE_MERGE_MODEL_ANTHROPIC="claude-opus-5.5",
        PROFILE_VERSION_MODEL_OPENAI="gpt-6-luna",
        PROFILE_MERGE_MODEL_OPENAI="gpt-6.1-sol",
        PROFILE_VERSION_MODEL_CROSS_PROVIDER="gpt-6-luna",
        PROFILE_MERGE_MODEL_CROSS_PROVIDER="claude-opus-5.5",
        PROFILE_MERGE_REASONING_EFFORT_OPENAI="")
    _db.init_app(app)
    login_manager = LoginManager(app)

    @app.before_request
    def _fresh_login():
        from flask import g
        g.pop("_login_user", None)

    @login_manager.user_loader
    def load_user(user_id):
        from backend.tests.session_ids import load_by_id
        return load_by_id(User.query.get, user_id)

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


def _intentions_stubs(patch, s):
    """The intentions windows' Batch submissions and collects (#846), and
    the OpenAI merge's one-item batch."""
    def batch_submit(requests_by_provider, keys, phase=None, tag=None):
        from backend.utils.llm_batch import SubmittedBatches, openai_batch_key
        out = SubmittedBatches()
        for provider, reqs in requests_by_provider.items():
            key = ("anthropic" if provider == "anthropic" else
                   openai_batch_key(reqs[0]["api_model"],
                                    reqs[0].get("endpoint")))
            batch_id = f"winbatch_{len(s['window_batches']) + 1}"
            s["window_batches"].append({"key": key, "id": batch_id,
                                        "requests": reqs, "phase": phase})
            out[key] = batch_id
        return out
    patch("backend.utils.llm_batch", "batch_submit", batch_submit)
    patch("backend.utils.llm_batch", "retrieve_batch",
          lambda key, batch_id, keys: {"id": batch_id})
    patch("backend.utils.llm_batch", "batch_ended",
          lambda key, batch: s["windows_ended"])

    def check_and_collect(batch_ids, keys, known=None, cancelled=()):
        from backend.utils.llm_batch import CollectedResults
        # The batches the caller said Loore cancelled (logged as such).
        s.setdefault("collected_as_cancelled", []).extend(sorted(cancelled))
        res = CollectedResults()
        for key, batch_id in batch_ids.items():
            sent = next((b for b in s["window_batches"]
                         if b["id"] == batch_id), None)
            if sent is None:
                # A merge's batch (one closing after a cancel): its one
                # result, if it ran.
                _status, resp = s["merge_collect"] or (None, None)
                for sub in s["submitted"]:
                    if sub["custom_id"].startswith("intm-") and resp:
                        res[sub["custom_id"]] = resp
                res.anthropic_batches.append(batch_id)
                continue
            for req in sent["requests"]:
                cid = req["custom_id"]
                if cid in s["blocked"]:
                    res.blocked[cid] = "bio_policy"
                    continue
                result = s["window_result"](cid)
                if result is not None:
                    res[cid] = result
            if key == "anthropic":
                res.anthropic_batches.append(batch_id)
            else:
                res.batch_files.append(f"file-{batch_id}")
        return res, {}, {}
    patch("backend.utils.llm_batch", "batch_check_and_collect",
          check_and_collect)
    patch("backend.utils.llm_batch", "delete_collected_batch_files",
          lambda results, keys: s["files_deleted"].extend(
              getattr(results, "batch_files", [])))
    patch("backend.utils.llm_batch", "drop_openai_batch",
          lambda key, batch_id: s["dropped"].append(batch_id))
    # A run's batches cancelled and kept for their cost rows (A.167):
    # the files stay until the beat has read them.
    patch("backend.utils.llm_batch", "openai_batch_cancel_one",
          lambda key, batch_id, delete_files=False: s.setdefault(
              "kept", []).append(batch_id))
    patch("backend.utils.llm_batch", "delete_openai_batch_files_by_id",
          lambda key, batch_id: s["files_deleted"].append(batch_id))

    def openai_submit_one(key, custom_id, api_model, messages, max_tokens,
                          **kw):
        s["submitted"].append({"custom_id": custom_id, "api_model": api_model,
                               "messages": messages, "max_tokens": max_tokens,
                               "user_id": kw.get("user_id"),
                               "provider": "openai"})
        return "batch_openai_merge_1"
    patch("backend.utils.llm_batch", "openai_batch_submit_one",
          openai_submit_one)
    patch("backend.utils.llm_batch", "openai_batch_collect_one",
          lambda key, batch_id, custom_id: s["merge_collect"]
          or ("in_progress", None))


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
         "collect": None, "cancelled": [], "tokens": 50_000,
         # The intentions step (#846): the window batches sent, their
         # results, the merge's batch and what was dropped or deleted.
         "window_batches": [], "windows_ended": True,
         "window_result": _window_result, "blocked": set(),
         "merge_collect": None, "dropped": [], "files_deleted": [],
         "counted": None}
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

    def dispatch_render(run_id, part, countdown=None):
        s["intentions"](run_id, part)
        if countdown:
            s.setdefault("requeued", []).append((run_id, part, countdown))
            return f"task-render-{part}-again"
        return f"task-render-{part}"
    patch(IW, "_dispatch_render", dispatch_render)
    patch(LD, "_task_state",
          lambda tid: s["task_states"].get(tid, ("PENDING", None)))
    patch(IW, "_task_state",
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
                               "messages": messages,
                               "max_tokens": max_tokens})
        return ("msgbatch_merge_1" if custom_id.startswith("intm-")
                else "msgbatch_test_1")
    patch("backend.utils.llm_batch", "anthropic_batch_submit_one", submit_one)

    def collect_one(key, batch_id, custom_id):
        source = (s["merge_collect"] if custom_id.startswith("intm-")
                  else s["collect"])
        if isinstance(source, Exception):
            raise source
        return source or ("in_progress", None)
    patch("backend.utils.llm_batch", "anthropic_batch_collect_one", collect_one)
    patch("backend.utils.anthropic_batch_deletion", "delete_now", s["deleted"])
    patch("backend.utils.llm_batch", "anthropic_batch_cancel_one",
          lambda key, batch_id, **kw: s["cancelled"].append(batch_id))

    _intentions_stubs(patch, s)
    import backend.llm_providers as lp
    monkeypatch.setattr(lp.LLMProvider, "count_tokens", staticmethod(
        lambda model_id, messages, keys: s["counted"]))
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


def _prepared_public(**kw):
    """A prepared account whose writing a profile pass reads as public
    only (profile_providers.writing_is_public_only): its profile rows
    record pre-filled tweets as their only source and no prompt row is
    there. The profile's rule reads its intentions windows with GPT-6
    Luna (A.167)."""
    user = _prepared(**kw)
    UserPrompt.query.filter_by(user_id=user.id).delete()
    for p in UserProfile.query.filter_by(user_id=user.id).all():
        p.source_origin_stats = {"twitter": {"nodes": 2, "tokens": 20}}
    _db.session.commit()
    return user


FIRST = "Welcome, Rowan. Only you read this. What would you build?"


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
    user = _prepared_public()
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
    # A build that read pre-filled tweets alone says so, which keeps the
    # account public-only for the profile's rule.
    new = UserProfile(user_id=user.id, generated_by="claude-opus-5.5",
                      generation_type="integration",
                      source_origin_stats={"twitter": {"nodes": 2,
                                                       "tokens": 20}},
                      created_at=datetime.utcnow() + timedelta(seconds=5))
    new.set_content(PROFILE)
    _db.session.add(new)
    _db.session.commit()
    assert c.get(url).get_json()["draft"]["steps"]["profile"]["state"] == \
        "done"

    d = c.post(f"{url}/steps/intentions").get_json()["draft"]
    # Read in windows (#846): the account's run starts (A.167), the step
    # names it, and its task is queued.
    run_id = _db.session.get(LetterDraft, did).steps["intentions"]["run"]
    assert stubs["intentions"].items == [((run_id, 0), {})]
    step = d["steps"]["intentions"]
    assert step["state"] == "running" and step["phase"] == "rendering"
    assert step["models"] == {"windows": "gpt-6-luna",
                              "merge": "claude-opus-5.5"}
    stubs["task_states"]["task-render-0"] = ("FAILURE", "No key.")
    # A page's request makes no provider call; the beat records it.
    assert c.get(url).get_json()["draft"]["steps"]["intentions"][
        "state"] == "running"
    ld.poll()
    d = c.get(url).get_json()["draft"]
    assert d["steps"]["intentions"]["state"] == "failed"
    assert "No key." in d["steps"]["intentions"]["error"]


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

    # The first message starts as the default with the handle as written.
    assert review["first_message"] == (
        "Welcome to Loore, Rowan_K. Upon reading your public tweets I "
        "noticed a question you've been circling that I think you'd "
        "benefit from asking yourself. Are you ready for the question now?")
    assert c.put(url, json={"first_message": FIRST}).status_code == 200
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


def test_no_invitation_without_a_chosen_question(app, stubs):
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs, output=OUTPUT.replace(
        "**My pick:** Candidate 2.", "**My pick:** NONE"))
    _client(app, "peter").put(f"{_base(cid)}/{did}",
                              json={"first_message": FIRST})
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/submit")
    assert r.status_code == 400
    assert r.get_json()["code"] == "cohort_question_required"
    assert CohortInvitation.query.count() == 0
    assert _client(app, "peter").put(
        f"{_base(cid)}/{did}", json={"chosen": 0}).status_code == 200
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/submit")
    assert r.status_code == 201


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
    # Step 5 left out by an explicit false (it is in by default).
    d = c.post(f"{url}/run", json={"intentions": False}).get_json()["draft"]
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
    # Step 5 is in "Run steps 2-6" by default (Peter, 2026-12-07).
    d = c.post(f"{url}/run", json={}).get_json()["draft"]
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
    _client(app, "peter").put(f"{_base(cid)}/{did}",
                              json={"first_message": FIRST})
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
                        lambda provider, batch_id, key_type="chat", **kw:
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


# ── Step 5: intentions read in windows, then one merge (#846) ───────────

MERGED = """# Endorsed
## Sail across
*evidenced 2024-01-03 to 2024-10-20 — active*
Rowan wants to sail across, one long trip at a time.
- in their words: "I want to sail across"

# Inferred
## Teach strangers the water
*evidenced 2024-02-01 to 2024-09-30 — inferred, unconfirmed*
Teaching others to sail keeps coming back.
- noticed from posts about lessons on the coast"""

T0 = datetime(2024, 1, 1)


class _Tweets:
    """The account's public posts as the profile planner counts and
    renders them (a stand-in for the export builder): rows of ``units``
    units, one a day from T0. Every rendered post carries POST-TEXT, so a
    test can tell whether posts reached a request."""

    def __init__(self, n=0, units=1000):
        self.rows = [(T0 + timedelta(days=i), units) for i in range(n)]
        self.renders = []

    def _sel(self, after, before):
        return [(t, u) for t, u in self.rows
                if (after is None or t > after)
                and (before is None or t < before)]

    def count(self, uid, created_after=None, created_before=None):
        return sum(u for _t, u in self._sel(created_after, created_before))

    def export(self, user, max_tokens=None, *, created_after=None,
               created_before=None, **kw):
        budget = (max_tokens or 10**12) - 100
        picked, total = [], 0
        for t, u in self._sel(created_after, created_before):
            if picked and total + u > budget:
                break
            picked.append((t, u))
            total += u
        if not picked:
            return None
        self.renders.append((created_after, max_tokens))
        return {"content": "\n".join(f"[{t:%Y-%m-%d}] POST-TEXT {i}"
                                     for i, (t, _u) in enumerate(picked)),
                "token_count": total, "unit_count": total,
                "latest_node_created_at": picked[-1][0],
                "earliest_node_created_at": picked[0][0],
                "node_count": len(picked), "node_ids": set(),
                "origin_stats": {"twitter": {"nodes": len(picked),
                                             "tokens": total}}}


@pytest.fixture
def tweets(app, monkeypatch):
    t = _Tweets()
    # Every exports module the planner may reach: the one in sys.modules,
    # its package's attribute, and the one profile_windows holds (an
    # earlier test file can leave them apart).
    found = {id(m): m for m in _modules("backend.tasks.exports")}
    for pw in _modules("backend.tasks.profile_windows"):
        found[id(pw._exports)] = pw._exports
    for ex in found.values():
        monkeypatch.setattr(
            ex, "count_remaining_units",
            lambda uid, created_after=None, created_before=None:
            t.count(uid, created_after, created_before))
        monkeypatch.setattr(ex, "build_user_export_content",
                            lambda *a, **k: t.export(*a, **k))
        # No read of the node table: the pass counts and renders through
        # the two stand-ins above.
        monkeypatch.setattr(ex, "window_scope", lambda *a, **k: None)
    return t


def _iw():
    from backend.utils import intentions_windows
    return intentions_windows


def _start_windows(app, cid, did):
    """Step 5 started on the screen; returns the id of the run its step
    names (A.167)."""
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/steps/intentions")
    assert r.status_code == 202, r.get_json()
    return _db.session.get(LetterDraft, did).steps["intentions"]["run"]


def _run(did):
    from backend.models import IntentionsRun
    run_id = _db.session.get(LetterDraft, did).steps["intentions"]["run"]
    return _db.session.get(IntentionsRun, run_id)


def _istep(did):
    """The run of the draft's step 5: its details and its state."""
    run = _run(did)
    _db.session.refresh(run)
    return dict(run.details or {}, state=run.state)


def _windows_sent(app, cid, did, stubs):
    run_id = _start_windows(app, cid, did)
    outcome = _iw().render(run_id, 0)
    assert outcome == "sent", _istep(did).get("error")
    return run_id


def _merge_done(stubs, content=MERGED, usage=(24_000, 5_000)):
    stubs["merge_collect"] = ("ended", {
        "content": content, "input_tokens": usage[0],
        "output_tokens": usage[1], "batch": True, "truncated": False,
        "refused": False})


def test_intentions_are_read_in_windows_merged_once_and_saved(
        app, stubs, tweets):
    tweets.rows = _Tweets(300).rows
    cid = _cohort()
    user = _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    c = _client(app, "peter")
    url = f"{_base(cid)}/{did}"
    run_id = _start_windows(app, cid, did)
    shown = c.get(url).get_json()["draft"]["steps"]["intentions"]
    # The screen sees states, sentences and models, never the ids or the
    # dates.
    assert set(shown) <= {"state", "started_at", "finished_at", "note",
                          "error", "path", "phase", "models", "cost_usd"}
    assert _iw().render(run_id, 0) == "sent"

    # The windows: the profile planner's equal split at GPT-6 Luna's cap,
    # in one Batch submission to OpenAI (the profile's rule for writing
    # that is public only, A.167), one request each.
    [sent] = stubs["window_batches"]
    assert sent["key"] == "openai:gpt-6-luna"
    reqs = sent["requests"]
    assert len(reqs) >= 2
    assert {r["api_model"] for r in reqs} == {"gpt-6-luna"}
    assert all(r["one_shot"] and r["user_id"] == user.id for r in reqs)
    template = _iw().prompt_text(_iw().WINDOW_PROMPT_FILE)
    first = reqs[0]["messages"][0]["content"][0]["text"]
    assert first.startswith(template.split("{window_start}")[0])
    assert "list them all" in first and "POST-TEXT" in first
    assert "{user_export}" not in first and "{window_start}" not in first
    step = _istep(did)
    windows = step["windows"]
    # Independent windows covering every post once, oldest first.
    assert [w["n"] for w in windows] == list(range(1, len(reqs) + 1))
    assert sum(w["posts"] for w in windows) == 300
    assert windows[0]["after"] is None
    assert all(a["cutoff"] == b["after"] for a, b in zip(windows, windows[1:]))
    assert step["phase"] == "windows"

    # Waiting while a window batch runs.
    stubs["windows_ended"] = False
    ld.poll()
    assert _istep(did)["phase"] == "windows"
    assert not APICostLog.query.filter_by(
        request_type="intentions_window").all()

    stubs["windows_ended"] = True
    ld.poll()
    rows = APICostLog.query.filter_by(request_type="intentions_window").all()
    assert len(rows) == len(reqs)
    assert {r.model_id for r in rows} == {"gpt-6-luna"}
    assert {r.user_id for r in rows} == {user.id}
    # One merge on the account's own model, from the window lists alone.
    [merge] = [s for s in stubs["submitted"]
               if s["custom_id"].startswith("intm-")]
    assert merge["api_model"] == "claude-opus-5-5"
    texts = [m["content"][0]["text"] for m in merge["messages"]]
    assert len(texts) == len(reqs) + 1
    assert texts[0].startswith(
        "Window No. 1\n- Covers the writing from 2024-01-01 to ")
    assert " tweets a month)\n\n## Sail across" in texts[0]
    assert all("POST-TEXT" not in t for t in texts)
    prompt = texts[-1]
    assert prompt.startswith(f"Above are **{len(reqs)} window lists**")
    assert "from 2024-01-01 to 2024-10-26" in prompt
    assert "{" not in prompt.split("# Output format")[0]
    # The window batch's files go once the merge is out.
    assert stubs["files_deleted"] == ["file-winbatch_1"]
    step = _istep(did)
    assert step["phase"] == "merge" and step["batches"] == []

    stubs["merge_collect"] = None
    ld.poll()
    assert _istep(did)["phase"] == "merge"
    _merge_done(stubs)
    ld.poll()
    d = c.get(url).get_json()["draft"]
    step = d["steps"]["intentions"]
    assert step["state"] == "done", step
    assert "Saved as intentions version 2" in step["note"]
    latest = UserArtifact.latest_for(user.id, "intentions")
    assert latest.get_content() == MERGED
    assert latest.generated_by == "claude-opus-5.5"
    windows_tokens = len(reqs) * 52_000
    assert latest.tokens_used == windows_tokens + 29_000
    merge_row = APICostLog.query.filter_by(
        request_type="intentions_infer").one()
    assert merge_row.model_id == "claude-opus-5.5"
    assert ((["msgbatch_merge_1"], "intentions_run"), {}) in \
        stubs["deleted"].items
    # The cost on the step: every window and the merge, at batch prices.
    total = sum(r.cost_microdollars for r in rows) + \
        merge_row.cost_microdollars
    assert step["cost_usd"] == round(total / 1e6, 4)
    # The letter's input reads it unchanged, time stamps and all.
    assert ld.intentions_text(user.id) == MERGED
    assert "*evidenced 2024-01-03 to 2024-10-20 — active*" in \
        ld.build_input(user, HANDLE)[0]


@pytest.mark.parametrize("account,rows", [
    # Public-only as a profile pass decides it (writing_is_public_only):
    # GPT-6 Luna, as the experiment read its windows.
    ("public_only", (40, 1000)),
    # Loaded from the bucket, with the load's private mark (#687), and
    # nobody has used it: Peter's choice for prepared accounts
    # (2026-12-14), GPT-6 Luna for the windows and Opus 5.5 for the merge,
    # also when all of it fits one window of the chat model.
    ("from_the_bucket", (40, 1000)),
    ("from_the_bucket", (400, 5_000)),
])
def test_the_windows_model_follows_the_profiles_rule(app, stubs, tweets,
                                                     account, rows):
    from backend.tasks import profile_windows as pw
    tweets.rows = _Tweets(*rows).rows
    cid = _cohort()
    user = (_prepared_public() if account == "public_only"
            else _prepared())
    if account == "from_the_bucket":
        user.profile_private_read = True
        _db.session.commit()
        assert pw.writing_is_public_only(user) is False
    assert pw.cross_provider_allowed(user) is True
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    sent = stubs["window_batches"]
    assert {b["key"] for b in sent} == {"openai:gpt-6-luna"}
    assert {r["model_id"] for b in sent for r in b["requests"]} == {
        "gpt-6-luna"}
    assert _istep(did)["models"] == {"windows": "gpt-6-luna",
                                     "merge": "claude-opus-5.5"}
    ld.poll()
    [merge] = [s for s in stubs["submitted"]
               if s["custom_id"].startswith("intm-")]
    assert merge["api_model"] == "claude-opus-5-5"
    # An OpenAI batch's files go once it has been read.
    assert stubs["files_deleted"] == ["file-winbatch_1"]


@pytest.mark.parametrize("signed_in", [False, True])
def test_the_intentions_models_of_a_loaded_account_before_and_after_use(
        app, tweets, monkeypatch, signed_in):
    """The admin's "Infer intentions" (models_for) on an account loaded
    from the bucket (#687's private mark). Nobody has used it: Peter's
    choice, GPT-6 Luna for the windows and Opus 5.5 for the merge, also
    when the server's default model is another (2026-12-14). After its
    first sign-in: the person's rules, unchanged: an Anthropic account
    that did not agree to both providers gets Haiku 5.5 for the windows
    and its own model for the merge."""
    from backend.utils.profile_providers import prepared_and_unused
    monkeypatch.setitem(app.config, "DEFAULT_LLM_MODEL", "claude-opus-4.5")
    tweets.rows = _Tweets(400, 5_000).rows
    user = _prepared()
    user.profile_private_read = True
    if signed_in:
        user.last_seen_at = datetime.utcnow()
    _db.session.commit()
    assert prepared_and_unused(user) is (not signed_in)
    models, cross, merge = _iw().models_for(user)
    if signed_in:
        assert (models.version, cross, merge) == (
            "claude-haiku-5.5", False, "claude-opus-4.5")
    else:
        assert (models.version, cross, merge) == (
            "gpt-6-luna", True, "claude-opus-5.5")


@pytest.mark.parametrize("public", [True, False])
def test_an_openai_account_stays_with_openai(app, stubs, tweets, public):
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    user = _prepared_public() if public else _prepared()
    user.preferred_model = "gpt-6.2-astra"
    _db.session.commit()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    # The windows on GPT-6 Luna for public-only writing, else on the
    # account's own chat model (all of it fits one window); the merge on
    # its own model.
    windows = "gpt-6-luna" if public else "gpt-6.2-astra"
    [sent] = stubs["window_batches"]
    assert sent["key"] == f"openai:{windows}"
    assert _istep(did)["models"] == {"windows": windows,
                                     "merge": "gpt-6.2-astra"}
    ld.poll()
    [merge] = [s for s in stubs["submitted"]
               if s["custom_id"].startswith("intm-")]
    assert merge["provider"] == "openai" and merge["user_id"] == user.id
    assert merge["api_model"] == "gpt-6.2-astra"
    _merge_done(stubs)
    ld.poll()
    assert _istep(did)["state"] == "done"
    latest = UserArtifact.latest_for(user.id, "intentions")
    assert latest.generated_by == "gpt-6.2-astra"
    assert stubs["files_deleted"] == ["file-winbatch_1",
                                      "batch_openai_merge_1"]


@pytest.mark.parametrize("missing", ["key", "model", "deprecated"])
def test_without_the_windows_model_the_step_is_refused(
        app, stubs, tweets, missing):
    cid = _cohort()
    _prepared_public()
    if missing == "key":
        app.config["OPENAI_API_KEY"] = None
    elif missing == "model":
        del app.config["SUPPORTED_MODELS"]["gpt-6-luna"]
    else:
        app.config["SUPPORTED_MODELS"]["gpt-6-luna"] = dict(
            app.config["SUPPORTED_MODELS"]["gpt-6-luna"], deprecated=True)
    did = _find(app, cid).get_json()["draft"]["id"]
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/steps/intentions")
    # No fallback to another model: the step does not run.
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["code"] == "letter_provider"
    error = r.get_json()["error"]
    assert error == (_iw().no_window_model("gpt-6-luna")
                     if missing != "model" else
                     "No model may read this account's windows (profile "
                     "model 'gpt-6-luna' is not set up).")
    assert not stubs["intentions"].items
    assert "intentions" not in (_db.session.get(LetterDraft, did).steps
                                or {})


def test_a_window_without_a_list_fails_the_step_and_logs_what_ran(
        app, stubs, tweets):
    tweets.rows = _Tweets(300).rows
    cid = _cohort()
    _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    missing = _istep(did)["windows"][1]["custom_id"]
    stubs["window_result"] = lambda cid_: (
        None if cid_ == missing else _window_result(cid_))
    ld.poll()
    step = _istep(did)
    assert step["state"] == "failed"
    assert "window 2: it did not come back" in step["error"]
    n = len(step["windows"])
    assert len(APICostLog.query.filter_by(
        request_type="intentions_window").all()) == n - 1
    assert not [s for s in stubs["submitted"]
                if s["custom_id"].startswith("intm-")]
    assert stubs["files_deleted"] == ["file-winbatch_1"]
    # The step can be started again.
    assert _client(app, "peter").post(
        f"{_base(cid)}/{did}/steps/intentions").status_code == 202


def test_a_window_the_filter_blocked_is_not_read_and_the_merge_is_told(
        app, stubs, tweets):
    tweets.rows = _Tweets(300).rows
    cid = _cohort()
    _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    blocked = _istep(did)["windows"][0]["custom_id"]
    stubs["blocked"] = {blocked}
    ld.poll()
    step = _istep(did)
    assert step["phase"] == "merge", step.get("error")
    assert step["windows"][0]["skipped"] == "blocked"
    [merge] = [s for s in stubs["submitted"]
               if s["custom_id"].startswith("intm-")]
    first = merge["messages"][0]["content"][0]["text"]
    assert first.startswith("Window No. 1\n")
    assert _iw().NOT_READ["blocked"] in first


def test_a_merge_input_over_the_limit_is_not_sent(app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    stubs["counted"] = 2_000_000
    ld.poll()
    step = _istep(did)
    assert step["state"] == "failed" and "Nothing was sent" in step["error"]
    assert not [s for s in stubs["submitted"]
                if s["custom_id"].startswith("intm-")]


def test_an_account_someone_used_meanwhile_gets_no_list(app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    user = _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    ld.poll()
    assert _istep(did)["phase"] == "merge"
    # The person signs in while the merge is out: nothing of the run is
    # saved into their account; its cost is logged.
    user = _db.session.get(User, user.id)
    user.last_seen_at = datetime.utcnow()
    _db.session.commit()
    _merge_done(stubs)
    ld.poll()
    step = _istep(did)
    assert step["state"] == "failed" and "by hand" in step["error"]
    assert UserArtifact.latest_for(user.id, "intentions").get_content() == \
        INTENTIONS
    assert APICostLog.query.filter_by(request_type="intentions_infer").one()


def test_a_prepared_list_without_its_token_count_is_replaced(app, stubs,
                                                             tweets):
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    user = _prepared_public()
    art = UserArtifact.query.filter_by(user_id=user.id).one()
    art.tokens_used = 0   # loaded from the bucket without its token count
    _db.session.commit()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    ld.poll()
    # Nobody ever signed in to the account, so a list there is no
    # person's own: the merge reads the window lists alone (A.167).
    [merge] = [s for s in stubs["submitted"]
               if s["custom_id"].startswith("intm-")]
    assert not [m for m in merge["messages"] if m["content"][0][
        "text"].startswith("Their own list")]
    assert _istep(did)["merge"]["own_lists"] == 0
    _merge_done(stubs)
    ld.poll()
    assert _istep(did)["state"] == "done"
    assert UserArtifact.latest_for(user.id, "intentions").get_content() == \
        MERGED
    # The earlier list stays as a version.
    assert UserArtifact.version_count(user.id, "intentions") == 2


def test_a_declined_or_empty_merge_saves_nothing(app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    user = _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    ld.poll()
    stubs["merge_collect"] = ("ended", {
        "content": "", "input_tokens": 100, "output_tokens": 10,
        "batch": True, "truncated": False, "refused": True})
    ld.poll()
    step = _istep(did)
    assert step["state"] == "failed" and "declined" in step["error"]
    assert UserArtifact.version_count(user.id, "intentions") == 1


def test_a_run_ends_after_its_timeout_and_what_is_out_is_cancelled(
        app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    stubs["windows_ended"] = False
    run = _run(did)
    run.started_at = (datetime.utcnow() - _iw().STEP_TIMEOUT
                      - timedelta(minutes=1))
    _db.session.commit()
    ld.poll()
    step = _istep(did)
    assert step["state"] == "failed" and "48 hours" in step["error"]
    # The OpenAI batch is cancelled and its files deleted.
    assert stubs["dropped"] == ["winbatch_1"]
    assert step["batches"] == []
    # The draft's step follows its run.
    d = _db.session.get(LetterDraft, did)
    assert d.steps["intentions"]["state"] == "failed"
    assert "48 hours" in d.steps["intentions"]["error"]


class AnthropicBatchDeletionRow:
    def __init__(self, batch_id):
        self.batch_id = batch_id

    def __call__(self):
        from backend.models import AnthropicBatchDeletion
        return AnthropicBatchDeletion.query.filter_by(
            batch_id=self.batch_id).one()


def test_the_render_goes_on_in_a_new_task_when_its_budget_is_used(
        app, stubs, tweets):
    tweets.rows = _Tweets(300).rows
    app.config["PROFILE_WINDOW_RENDER_SECONDS"] = 0
    cid = _cohort()
    _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    run_id = _start_windows(app, cid, did)
    iw = _iw()
    part = 0
    while iw.render(run_id, part) == "partial":
        part += 1
        assert stubs["intentions"].items[-1] == ((run_id, part), {})
        assert _istep(did)["task_id"] == f"task-render-{part}"
    assert part >= 2
    step = _istep(did)
    assert step["phase"] == "windows"
    windows = step["windows"]
    # One batch a part, every window once, the numbers going on.
    assert len(stubs["window_batches"]) == part + 1
    assert [w["n"] for w in windows] == list(range(1, len(windows) + 1))
    assert sum(w["posts"] for w in windows) == 300
    assert all(a["cutoff"] == b["after"] for a, b in zip(windows, windows[1:]))
    # A part delivered twice does nothing.
    assert iw.render(run_id, 0) == "stale"


def test_deleting_the_draft_withdraws_its_intentions_batches(app, stubs,
                                                             tweets):
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    run_id = _run(did).id
    r = _client(app, "peter").delete(f"{_base(cid)}/{did}")
    assert r.status_code == 200
    # Cancelled and kept until what ran is costed, then deleted (A.167).
    assert stubs["kept"] == ["winbatch_1"]
    run = _iw().run_of(run_id)
    assert run.state == "failed" and run.details["batches"] == []
    assert [c["id"] for c in run.details["closing"]] == ["winbatch_1"]
    assert _iw().poll() == {"closed": 1}
    assert stubs["files_deleted"] == ["file-winbatch_1"]
    assert APICostLog.query.filter_by(
        request_type="intentions_window").count() >= 1
    assert _iw().run_of(run_id).closing_since is None


def test_a_run_deleted_while_its_windows_go_out_leaves_no_batch(
        app, stubs, tweets, monkeypatch):
    from sqlalchemy.orm import Session
    from backend.models import IntentionsRun
    from backend.utils import llm_batch
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    run_id = _start_windows(app, cid, did)
    stub = llm_batch.batch_submit

    def submit_then_delete(*a, **kw):
        out = stub(*a, **kw)
        # The account's purge deletes the run while its slice goes out.
        with Session(_db.engine) as elsewhere:
            elsewhere.delete(elsewhere.get(IntentionsRun, run_id))
            elsewhere.commit()
        return out
    _patch_all(monkeypatch, "backend.utils.llm_batch", "batch_submit",
               submit_then_delete)
    with pytest.raises(Exception):
        _iw().render(run_id, 0)
    # Nobody will read the batch: it is cancelled, not left behind.
    assert stubs["dropped"] == ["winbatch_1"]


def test_deleting_the_account_withdraws_its_intentions_batches(
        app, stubs, tweets, monkeypatch):
    tweets.rows = _Tweets(40).rows
    cancelled = []
    up = _purge_stubs(monkeypatch, cancelled)
    cid = _cohort()
    user = _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    result = up.stop_in_flight(user.id)
    assert result.counts["provider_batches_cancelled"] >= 1
    assert stubs["dropped"] == ["winbatch_1"]
    step = _istep(did)
    assert step["state"] == "failed" and step["batches"] == []
    # The purge deletes the account's runs with its other rows.
    from backend.models import IntentionsRun
    up.purge_user_content(user.id)
    assert IntentionsRun.query.filter_by(user_id=user.id).count() == 0


def test_the_prompts_are_in_git_and_not_on_the_prompts_page():
    from backend.utils.prompts import PROMPT_DEFAULTS
    iw = _iw()
    files = {m["file"] for m in PROMPT_DEFAULTS.values()}
    assert iw.WINDOW_PROMPT_FILE not in files
    assert iw.MERGE_PROMPT_FILE not in files
    window = iw.prompt_text(iw.WINDOW_PROMPT_FILE)
    for placeholder in ("{window_start}", "{window_end}", "{user_export}"):
        assert window.count(placeholder) == 1
    # Every intention, its dates, its posts, an ending only on evidence.
    assert "listing **every intention**" in window
    assert "Silence is not an ending." in window
    merge = iw.prompt_text(iw.MERGE_PROMPT_FILE)
    for placeholder in ("{n_windows}", "{archive_start}", "{archive_end}"):
        assert placeholder in merge
    assert "{user_export}" not in merge
    # Each merged intention keeps a time stamp.
    assert "*evidenced <YYYY-MM-DD> to <YYYY-MM-DD> — active*" in merge
    assert "*evidenced <YYYY-MM-DD> to <YYYY-MM-DD> — inferred, " \
        "unconfirmed*" in merge


def test_a_window_label_gives_its_span_posts_and_rate():
    label = _iw().window_label({
        "n": 1, "first": "2024-01-01T00:00:00", "last": "2024-03-31T00:00:00",
        "posts": 91})
    assert label == ("Window No. 1\n- Covers the writing from 2024-01-01 to "
                     "2024-03-31: 91 tweets over 90 days (about 31 tweets a "
                     "month)")
    blocked = _iw().window_label({"n": 2, "after": None,
                                  "cutoff": "2024-05-01T00:00:00",
                                  "skipped": "blocked"})
    assert blocked == ("Window No. 2\n- Covers the writing from the start "
                       "to 2024-05-01")


# ── Step 5 after review: Submit, a lost merge record, every slice, the
#    merge model resolved again ────────────────────────────────────────

def _merges(stubs):
    return [s for s in stubs["submitted"] if s["custom_id"].startswith("intm-")]


def test_submit_waits_for_the_intentions_step_and_the_beat_ends_a_run_after(
        app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    user = _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _generate(app, cid, did, stubs)
    _windows_sent(app, cid, did, stubs)
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/submit")
    assert r.status_code == 409 and r.get_json()["code"] == "letter_busy"
    assert r.get_json()["error"] == ld.INFERRING
    assert _db.session.get(LetterDraft, did).invitation_id is None
    # A run still under way on a submitted draft (two requests at once,
    # or a draft from before this rule): the beat moves it on all the
    # same, its windows collected and costed, the merge sent and saved,
    # every batch deleted.
    draft = _db.session.get(LetterDraft, did)
    inv = CohortInvitation(cohort_id=cid, code="d" * 32, x_handle="rowan_k")
    _db.session.add(inv)
    _db.session.flush()
    draft.invitation_id = inv.id
    _db.session.commit()
    assert [d.id for d in ld.drafts_at_work()] == [did]
    ld.poll()
    assert _istep(did)["phase"] == "merge"
    assert APICostLog.query.filter_by(
        user_id=user.id, request_type="intentions_window").count() == \
        len(_istep(did)["windows"])
    assert stubs["files_deleted"] == ["file-winbatch_1"]
    _merge_done(stubs)
    ld.poll()
    assert _istep(did)["state"] == "done"
    assert ((["msgbatch_merge_1"], "intentions_run"), {}) in \
        stubs["deleted"].items
    assert ld.drafts_at_work() == []


def test_a_run_deleted_while_its_merge_goes_out_and_the_pass_goes_on(
        app, stubs, tweets, monkeypatch):
    from sqlalchemy.orm import Session
    from backend.models import AnthropicBatchDeletion, IntentionsRun
    from backend.utils import llm_batch
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    run_id = _windows_sent(app, cid, did, stubs)
    # A second draft, in another cohort, with its letter's batch out: the
    # beat reaches it in the same pass.
    other_cid = _cohort()
    other = _find(app, other_cid).get_json()["draft"]["id"]
    assert other > did
    _send_again(app, other_cid, other)
    stubs["collect"] = ("ended", {"content": OUTPUT, "input_tokens": 10,
                                  "output_tokens": 10, "batch": True})
    stub = llm_batch.anthropic_batch_submit_one

    def submit_then_delete(*a, **kw):
        out = stub(*a, **kw)
        # The account's purge deletes the run while the merge goes out.
        with Session(_db.engine) as elsewhere:
            elsewhere.delete(elsewhere.get(IntentionsRun, run_id))
            elsewhere.commit()
        return out
    _patch_all(monkeypatch, "backend.utils.llm_batch",
               "anthropic_batch_submit_one", submit_then_delete)
    counts = ld.poll()
    assert counts.get("failed_looks") == 1
    # The merge went out once, nobody will collect it: cancelled, and
    # registered so the hourly sweep deletes it.
    assert len(_merges(stubs)) == 1
    assert "msgbatch_merge_1" in stubs["cancelled"]
    assert AnthropicBatchDeletion.query.filter_by(
        batch_id="msgbatch_merge_1").one().source == "purge"
    # The other draft was looked at in the same pass.
    assert _db.session.get(LetterDraft, other).state == "ready"
    assert _db.session.get(LetterDraft, other).batch_id is None


def test_the_merge_is_never_sent_twice_when_its_record_fails(
        app, stubs, tweets, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from backend.models import AnthropicBatchDeletion
    from backend.utils import anthropic_batch_deletion as abd
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    real = abd.register
    failed = []

    def register(provider_key, batch_id, source, **kw):
        if batch_id == "msgbatch_merge_1" and source == \
                abd.INTENTIONS_RUN_SOURCE and not failed:
            failed.append(batch_id)
            raise OperationalError("INSERT", {}, Exception("connection lost"))
        return real(provider_key, batch_id, source, **kw)
    _patch_all(monkeypatch, "backend.utils.anthropic_batch_deletion",
               "register", register)
    ld.poll()
    assert failed == ["msgbatch_merge_1"]
    assert len(_merges(stubs)) == 1
    assert stubs["cancelled"] == ["msgbatch_merge_1"]
    assert AnthropicBatchDeletion.query.filter_by(
        batch_id="msgbatch_merge_1").one().source == "purge"
    # The next looks fail the step; nothing is sent again.
    ld.poll()
    ld.poll()
    assert len(_merges(stubs)) == 1
    step = _istep(did)
    assert step["state"] == "failed" and "not recorded" in step["error"]
    assert step["merge"] is None and step["batches"] == []


@pytest.mark.parametrize("change,sentence", [
    # The person signs in while the part renders.
    ("last_seen_at", "by hand"),
    # The account's model moves to another provider while the part
    # renders: nothing more goes to either.
    ("preferred_model", "another provider"),
])
def test_the_privacy_rule_and_models_are_checked_before_every_slice(
        app, stubs, tweets, monkeypatch, change, sentence):
    from sqlalchemy.orm import Session
    from backend.utils import llm_batch
    tweets.rows = _Tweets(300).rows
    # Every window its own slice, all in one part.
    app.config["PROFILE_BATCH_MAX_BYTES"] = 1
    cid = _cohort()
    user = _prepared_public()
    uid = user.id
    did = _find(app, cid).get_json()["draft"]["id"]
    run_id = _start_windows(app, cid, did)
    stub = llm_batch.batch_submit

    def submit_then_change(*a, **kw):
        out = stub(*a, **kw)
        with Session(_db.engine) as elsewhere:
            setattr(elsewhere.get(User, uid), change,
                    datetime.utcnow() if change == "last_seen_at"
                    else "gpt-6.2-astra")
            elsewhere.commit()
        return out
    _patch_all(monkeypatch, "backend.utils.llm_batch", "batch_submit",
               submit_then_change)
    assert _iw().render(run_id, 0) == "failed"
    # One slice went out before the change; none after it.
    assert [b["id"] for b in stubs["window_batches"]] == ["winbatch_1"]
    step = _istep(did)
    assert step["state"] == "failed" and sentence in step["error"]
    # Cancelled and kept for its cost row, then deleted (A.167).
    assert stubs["kept"] == ["winbatch_1"] and step["batches"] == []
    assert [c["id"] for c in step["closing"]] == ["winbatch_1"]


def test_the_merge_model_is_resolved_again_when_the_merge_is_sent(
        app, stubs, tweets):
    from backend.config import Config
    app.config["SUPPORTED_MODELS"]["claude-fable-5.2"] = \
        Config.SUPPORTED_MODELS["claude-fable-5.2"]
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    user = _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    assert _istep(did)["models"]["merge"] == "claude-opus-5.5"
    # The account's model changes within its provider while the windows
    # are out: the merge goes to the model it has now.
    _db.session.get(User, user.id).preferred_model = "claude-fable-5.2"
    _db.session.commit()
    ld.poll()
    [merge] = _merges(stubs)
    assert merge["api_model"] == "claude-fable-5-2"
    assert _istep(did)["models"]["merge"] == "claude-fable-5.2"
    _merge_done(stubs)
    ld.poll()
    assert _istep(did)["state"] == "done"
    assert UserArtifact.latest_for(user.id, "intentions").generated_by == \
        "claude-fable-5.2"
    assert APICostLog.query.filter_by(
        request_type="intentions_infer").one().model_id == "claude-fable-5.2"


def test_a_merge_model_of_another_provider_refuses_the_step(app, stubs,
                                                            tweets):
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    user = _prepared_public()
    did = _find(app, cid).get_json()["draft"]["id"]
    _windows_sent(app, cid, did, stubs)
    # The account moves to OpenAI while its windows are out: the lists go
    # neither to the old provider's model nor to the new one.
    _db.session.get(User, user.id).preferred_model = "gpt-6.2-astra"
    _db.session.commit()
    ld.poll()
    assert _merges(stubs) == []
    step = _istep(did)
    assert step["state"] == "failed" and "another provider's" in step["error"]
    assert stubs["files_deleted"] == ["file-winbatch_1"]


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
    assert "Q three?" in system["content"]
    assert "Q three?" not in instruction["content"]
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
