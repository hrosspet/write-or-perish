"""Intentions runs (A.161, utils/intentions_windows): the one path that
makes an intentions list, for the admin's "Infer intentions" and the
letter screen's step 5, made as the profile is made.

- The model that reads the windows is the profile pipeline's choice,
  through its own functions: an account whose writing is private reaches
  only its own provider (Anthropic's or OpenAI's), whatever else changes;
  public-only writing or a yes to both providers reads on GPT-6 Luna, and
  a yes withdrawn while the run goes on stops what has not gone out.
- An account set to no AI is never read; entries marked None never reach
  a request.
- The merge reads the person's own versions of their list, each at the
  date it was saved, an older round only for the lines no newer one
  changed (#421); a list they save while the merge is out is kept.
- The prompts: the evaluated files byte for byte for tweets alone, the
  mixed ones otherwise, and the own-lists paragraph only with own lists.

Every account, text and handle is made up. No test makes a network or
model request: the letter screen's stubs (test_letter_drafts) stand in
for every provider call, and the token count is recorded instead of
sent. The file is named to run right after test_letter_drafts.py, whose
app and stubs it shares: those swap modules in sys.modules, and a test
file collected before the batch poller's own tests would leave the
poller bound to the swapped ones.
"""
from datetime import datetime, timedelta

import pytest

from backend.tests.test_letter_drafts import (  # noqa: F401
    MERGED, IW, _Tweets, _db, _merge_done, _modules, _patch_all, app,
    stubs, tweets)
from backend.models import (
    APICostLog, IntentionsRun, Node, User, UserArtifact)


def _iw():
    from backend.utils import intentions_windows
    return intentions_windows


def _account(name, model=None, private=True, signed_in=True, **fields):
    """An account someone uses: signed in once, a private entry written in
    Loore (with ``private``), its saved model ``model``."""
    user = User(username=name, default_ai_usage="chat", approved=True,
                preferred_model=model,
                last_seen_at=datetime.utcnow() if signed_in else None,
                **fields)
    _db.session.add(user)
    _db.session.flush()
    if private:
        node = Node(user_id=user.id, human_owner_id=user.id,
                    node_type="user", privacy_level="private",
                    ai_usage="chat", token_count=200)
        node.set_content("a private entry about the sea")
        _db.session.add(node)
    _db.session.commit()
    return user


@pytest.fixture
def counted(monkeypatch):
    """Every token count asked for, by model: a count of an Anthropic
    model is a request to Anthropic. Answers None (the estimate decides)."""
    import backend.llm_providers as lp
    models = []
    monkeypatch.setattr(lp.LLMProvider, "count_tokens", staticmethod(
        lambda model_id, messages, keys: models.append(model_id)))
    return models


def _provider(model_id):
    from flask import current_app
    return current_app.config["SUPPORTED_MODELS"][model_id]["provider"]


def _run_to_the_end(run_id, stubs):
    """Render, collect the windows and send the merge, collect it."""
    iw = _iw()
    assert iw.render(run_id, 0) == "sent", iw.run_of(run_id).details
    iw.poll()
    run = iw.run_of(run_id)
    assert run.details["phase"] == "merge", run.details.get("error")
    _merge_done(stubs)
    iw.poll()
    run = iw.run_of(run_id)
    _db.session.refresh(run)
    return run


def _requests_to(stubs, provider):
    """What went out to *provider*: window batches and merges."""
    windows = [b for b in stubs["window_batches"]
               if (b["key"] == "anthropic") == (provider == "anthropic")]
    merges = [s for s in stubs["submitted"]
              if s["custom_id"].startswith("intm-")
              and (s.get("provider") == "openai") == (provider == "openai")]
    return windows, merges


# ── The provider: the profile's rule ────────────────────────────────────

@pytest.mark.parametrize("rows,windows", [
    # All of it fits one window of the account's chat model: that model.
    ((40, 1000), "claude-opus-5.5"),
    # More: the provider's version model.
    ((400, 5_000), "claude-haiku-5.5"),
])
def test_a_private_anthropic_account_never_reaches_openai(
        app, stubs, tweets, counted, rows, windows):
    tweets.rows = _Tweets(*rows).rows
    user = _account("wren_a")
    run = _iw().start_run(user)
    assert run.details["models"] == {"windows": windows,
                                     "merge": "claude-opus-5.5"}
    assert run.details["cross"] is False
    run = _run_to_the_end(run.id, stubs)
    assert run.state == "done", run.details.get("error")
    # Windows and merge on Anthropic; nothing went to OpenAI, not even a
    # token count.
    to_anthropic = _requests_to(stubs, "anthropic")
    assert to_anthropic[0] and len(to_anthropic[1]) == 1
    assert _requests_to(stubs, "openai") == ([], [])
    assert {r["model_id"] for b in stubs["window_batches"]
            for r in b["requests"]} == {windows}
    assert counted and {_provider(m) for m in counted} == {"anthropic"}
    # The account is marked as read privately, as a profile pass marks it.
    assert _db.session.get(User, user.id).profile_private_read is True
    latest = UserArtifact.latest_for(user.id, "intentions")
    assert latest.get_content() == MERGED
    assert latest.generated_by == "claude-opus-5.5"


@pytest.mark.parametrize("rows,windows", [
    ((40, 1000), "gpt-6.2-astra"),
    ((400, 5_000), "gpt-6-luna"),
])
def test_a_private_openai_account_never_reaches_anthropic(
        app, stubs, tweets, counted, rows, windows):
    tweets.rows = _Tweets(*rows).rows
    user = _account("wren_o", model="gpt-6.2-astra")
    run = _iw().start_run(user)
    assert run.details["models"] == {"windows": windows,
                                     "merge": "gpt-6.2-astra"}
    run = _run_to_the_end(run.id, stubs)
    assert run.state == "done", run.details.get("error")
    assert _requests_to(stubs, "anthropic") == ([], [])
    windows_out, merges = _requests_to(stubs, "openai")
    assert windows_out and len(merges) == 1
    assert merges[0]["user_id"] == user.id
    # A count of an Anthropic model would be a request to Anthropic.
    assert counted and {_provider(m) for m in counted} == {"openai"}
    assert UserArtifact.latest_for(user.id, "intentions").generated_by == \
        "gpt-6.2-astra"


def test_the_letter_screens_rule_is_not_what_keeps_private_writing_home(
        app, stubs, tweets, counted, monkeypatch):
    """Pointed at a used account with the letter screen's own rule
    switched off, a run of the letter screen still reads a private
    Anthropic account on Anthropic alone: the provider follows the
    profile's rule, not letter_drafts.source_refusal."""
    import backend.utils.letter_drafts as ld
    for module in _modules("backend.utils.letter_drafts"):
        monkeypatch.setattr(module, "source_refusal", lambda user: None)
    assert ld.source_refusal(None) is None
    tweets.rows = _Tweets(400, 5_000).rows
    user = _account("wren_l")
    run = _iw().start_run(user, letter_draft_id=999)
    run = _run_to_the_end(run.id, stubs)
    assert run.state == "done"
    assert _requests_to(stubs, "openai") == ([], [])
    assert {_provider(m) for m in counted} == {"anthropic"}
    # Its window costs carry the draft's reference, as the screen's rows.
    assert {r.request_ref for r in APICostLog.query.filter_by(
        request_type="intentions_window")} == {"letter_draft:999"}


def test_a_yes_to_both_providers_reads_on_luna_and_a_no_stops_it(
        app, stubs, tweets, counted, monkeypatch):
    """With the person's yes to both providers, the cross-provider model
    reads the windows; their no, given while the run renders, stops the
    run before anything more goes to OpenAI."""
    from sqlalchemy.orm import Session
    from backend.utils import llm_batch
    tweets.rows = _Tweets(300).rows
    app.config["PROFILE_BATCH_MAX_BYTES"] = 1     # every window its own slice
    user = _account("wren_y", profile_both_providers=True,
                    profile_both_providers_answered_at=datetime.utcnow())
    uid = user.id
    run = _iw().start_run(user)
    assert run.details["models"]["windows"] == "gpt-6-luna"
    assert run.details["cross"] is True
    stub = llm_batch.batch_submit

    def submit_then_no(*a, **kw):
        out = stub(*a, **kw)
        with Session(_db.engine) as elsewhere:
            elsewhere.get(User, uid).profile_both_providers = False
            elsewhere.commit()
        return out
    _patch_all(monkeypatch, "backend.utils.llm_batch", "batch_submit",
               submit_then_no)
    assert _iw().render(run.id, 0) == "failed"
    run = _iw().run_of(run.id)
    _db.session.refresh(run)
    # One slice went out before the no; none after it, and it is dropped.
    assert [b["id"] for b in stubs["window_batches"]] == ["winbatch_1"]
    assert stubs["dropped"] == ["winbatch_1"]
    assert run.state == "failed" and run.details["batches"] == []
    assert run.details["error"] in (_iw().MODELS_CHANGED, _iw().WITHDRAWN)


def test_public_only_writing_reads_on_luna_with_the_evaluated_prompts(
        app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    user = _account("wren_p", private=False, signed_in=False,
                    prefilled_handle="wren_p")
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level="private", ai_usage="chat", origin="twitter",
                provenance="prefill_ca", token_count=20)
    node.set_content("a public tweet about boats")
    _db.session.add(node)
    _db.session.commit()
    iw = _iw()
    run = iw.start_run(user)
    assert run.details["models"]["windows"] == "gpt-6-luna"
    assert run.details["tweets_only"] is True
    run = _run_to_the_end(run.id, stubs)
    assert run.state == "done"
    # The evaluated window and merge prompts, byte for byte.
    first = stubs["window_batches"][0]["requests"][0]["messages"][0][
        "content"][0]["text"]
    window = iw.prompt_text(iw.WINDOW_PROMPT_FILE)
    assert first.startswith(window.split("{window_start}")[0])
    [merge] = [s for s in stubs["submitted"]
               if s["custom_id"].startswith("intm-")]
    prompt = merge["messages"][-1]["content"][0]["text"]
    assert prompt == iw.merge_template("tweets").replace(
        "{n_windows}", "1").replace("{archive_start}", "2024-01-01").replace(
        "{archive_end}", "2024-02-09")
    assert prompt.startswith(iw.prompt_text(iw.MERGE_PROMPT_FILE).split(
        "{n_windows}")[0])
    assert "Their own list" not in prompt


def test_mixed_writing_reads_with_the_mixed_prompts(app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    user = _account("wren_m")
    iw = _iw()
    run = iw.start_run(user)
    assert run.details["tweets_only"] is False
    run = _run_to_the_end(run.id, stubs)
    first = stubs["window_batches"][0]["requests"][0]["messages"][0][
        "content"][0]["text"]
    mixed = iw.prompt_text(iw.WINDOW_PROMPT_FILE_MIXED)
    assert first.startswith(mixed.split("{window_start}")[0])
    assert "private entries" in first
    [merge] = [s for s in stubs["submitted"]
               if s["custom_id"].startswith("intm-")]
    assert merge["messages"][-1]["content"][0]["text"].startswith(
        iw.prompt_text(iw.MERGE_PROMPT_FILE_MIXED).split("{n_windows}")[0])


def test_the_mixed_prompts_change_only_the_sentences_about_the_writing():
    """The evaluated prompts stay as they were; the mixed ones differ from
    them in the first paragraph's first sentence (with the one that says
    what "tweet" means) and the sentence about public writing, nothing
    else."""
    import difflib
    iw = _iw()
    for public, mixed in ((iw.WINDOW_PROMPT_FILE, iw.WINDOW_PROMPT_FILE_MIXED),
                          (iw.MERGE_PROMPT_FILE, iw.MERGE_PROMPT_FILE_MIXED)):
        a = iw.prompt_text(public).splitlines()
        b = iw.prompt_text(mixed).splitlines()
        changed = [(i1, i2) for tag, i1, i2, _j1, _j2 in difflib.SequenceMatcher(
            None, a, b, autojunk=False).get_opcodes() if tag != "equal"]
        assert changed == [(0, 1), (2, 3)], (public, changed)
        assert a[2].startswith("This is public writing")
        assert b[2].startswith("Public tweets are a performed register")
        assert 'Here "tweet" means any one piece of this writing' in b[0]
    merge = iw.merge_template("mixed", own=True)
    paragraph = iw.prompt_text(iw.OWN_LISTS_FILE).strip()
    assert merge.count(paragraph) == 1
    assert merge.index(paragraph) < merge.index(iw.OWN_LISTS_BEFORE)
    assert "Don't overindex on it." in paragraph


# ── No AI means no AI ───────────────────────────────────────────────────

def test_an_account_set_to_no_ai_is_never_read(app, stubs, tweets, counted):
    tweets.rows = _Tweets(40).rows
    user = _account("wren_n")
    user.default_ai_usage = "none"
    _db.session.commit()
    with pytest.raises(_iw().Refused, match="opted out"):
        _iw().start_run(user)
    assert IntentionsRun.query.count() == 0
    assert stubs["window_batches"] == [] and counted == []


def test_an_account_switched_to_no_ai_while_the_windows_run_sends_no_merge(
        app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    user = _account("wren_s")
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent"
    _db.session.get(User, user.id).default_ai_usage = "none"
    _db.session.commit()
    iw.poll()
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert run.state == "failed" and "opted out" in run.details["error"]
    assert not [s for s in stubs["submitted"]
                if s["custom_id"].startswith("intm-")]
    assert UserArtifact.latest_for(user.id, "intentions") is None


def test_entries_marked_none_never_reach_a_request(app, stubs, counted):
    """The real window render (no stand-in): an entry marked None is not
    in any window request; an entry the model may read is."""
    user = _account("wren_e", private=False)
    for text, usage in (("READABLE-ENTRY about the harbour", "chat"),
                        ("NONE-ENTRY about a secret", "none")):
        node = Node(user_id=user.id, human_owner_id=user.id,
                    node_type="user", privacy_level="private",
                    ai_usage=usage, token_count=50)
        node.set_content(text)
        _db.session.add(node)
    _db.session.commit()
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent", iw.run_of(run.id).details
    texts = [m["content"][0]["text"] for b in stubs["window_batches"]
             for r in b["requests"] for m in r["messages"]]
    assert texts and any("READABLE-ENTRY" in t for t in texts)
    assert not any("NONE-ENTRY" in t for t in texts)


# ── The person's own versions ───────────────────────────────────────────

V1 = "# Endorsed\n## Sail across\n## Build boats"
V2 = "# Endorsed\n## Sail across the ocean\n## Build boats\n## Write a book"
V3 = ("# Endorsed\n## Sail across the ocean\n## Build boats\n"
      "## Write a book\n## Teach strangers")
V4 = ("# Endorsed\n## Sail across the ocean\n## Build boats\n"
      "## Write two books\n## Teach strangers")


def _version(user, text, by, tokens, at):
    a = UserArtifact(user_id=user.id, kind="intentions", title="Intentions",
                     generated_by=by, tokens_used=tokens, created_at=at)
    a.set_content(text)
    _db.session.add(a)
    _db.session.commit()
    return a


def test_the_merge_reads_the_persons_own_lists_at_their_dates(
        app, stubs, tweets):
    """Two rounds of the person's edits, each after an inferred list: the
    newer is read whole at the end, the older at its date without the line
    the newer round changed (#421, option (c)). The merge prompt gets the
    own-lists paragraph. The earlier versions all stay."""
    tweets.rows = _Tweets(300).rows          # 2024-01-01 to 2024-10-26
    user = _account("wren_v")
    _version(user, V1, "claude-opus-5.5", 900, datetime(2024, 1, 2))
    _version(user, V2, "user", 0, datetime(2024, 3, 15))
    _version(user, V3, "claude-opus-5.5", 900, datetime(2024, 6, 1))
    _version(user, V4, "user", 0, datetime(2025, 1, 1))
    iw = _iw()
    own = iw.own_lists(_db.session.get(User, user.id))
    assert [(o.text, o.saved_at.date().isoformat(), o.reduced) for o in own] \
        == [("# Endorsed\n## Sail across the ocean\n## Build boats",
             "2024-03-15", True),
            (V4, "2025-01-01", False)]
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent"
    iw.poll()
    run = iw.run_of(run.id)
    assert run.details["merge"]["own_lists"] == 2
    [merge] = [s for s in stubs["submitted"]
               if s["custom_id"].startswith("intm-")]
    texts = [m["content"][0]["text"] for m in merge["messages"]]
    heads = [t.split("\n")[0] for t in texts[:-1]]
    windows = [w for w in run.details["windows"]]
    # The older list after every window that ends by 2024-03-15; the
    # newer one after all of them.
    before = sum(1 for w in windows if w["last"][:10] <= "2024-03-15")
    assert heads[before] == "Their own list"
    assert texts[before] == ("Their own list\n- Saved on 2024-03-15\n"
                             "- Only the lines that no later list of theirs "
                             "changed\n\n# Endorsed\n## Sail across the ocean"
                             "\n## Build boats")
    assert texts[-2] == f"Their own list\n- Saved on 2025-01-01\n\n{V4}"
    assert heads.count("Their own list") == 2
    assert len(heads) == len(windows) + 2
    assert iw.prompt_text(iw.OWN_LISTS_FILE).strip() in texts[-1]
    _merge_done(stubs)
    iw.poll()
    assert iw.run_of(run.id).state == "done"
    assert UserArtifact.version_count(user.id, "intentions") == 5


def test_a_list_saved_while_the_merge_is_out_is_kept(app, stubs, tweets):
    """The profile drops a step whose base moved; a run drops its list the
    same way when the person saved theirs after the merge read them: their
    version stays current, the cost is logged, the run ends "kept"."""
    from backend.utils.intentions_versions import KEPT_USER_EDIT_REF
    tweets.rows = _Tweets(40).rows
    user = _account("wren_k")
    _version(user, V1, "claude-opus-5.5", 900, datetime(2024, 1, 2))
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent"
    iw.poll()
    assert iw.run_of(run.id).details["phase"] == "merge"
    mine = _version(user, V2, "user", 0, datetime.utcnow())
    _merge_done(stubs)
    iw.poll()
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert run.state == "kept" and run.details["error"] == iw.KEPT
    assert UserArtifact.latest_for(user.id, "intentions").id == mine.id
    assert APICostLog.query.filter_by(
        user_id=user.id, request_type="intentions_infer").one().request_ref \
        == KEPT_USER_EDIT_REF


def test_an_in_place_edit_of_their_list_while_the_merge_is_out_is_kept(
        app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    user = _account("wren_i")
    mine = _version(user, V2, "user", 0, datetime(2024, 3, 15))
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent"
    iw.poll()
    mine.set_content(V2.replace("a book", "a short book"))
    mine.updated_at = datetime.utcnow()
    _db.session.commit()
    _merge_done(stubs)
    iw.poll()
    assert iw.run_of(run.id).state == "kept"
    assert UserArtifact.version_count(user.id, "intentions") == 1


# ── One run at a time, cancel, the beat ─────────────────────────────────

def test_one_run_at_a_time_and_the_admins_cancel(app, stubs, tweets):
    from backend.tasks import intentions as it
    tweets.rows = _Tweets(40).rows
    user = _account("wren_c")
    iw = _iw()
    run = iw.start_run(user)
    with pytest.raises(iw.Refused) as e:
        iw.start_run(user)
    assert e.value.code == "intentions_running"
    assert iw.render(run.id, 0) == "sent"
    assert it.cancel_pending_intentions(user.id) == {"cancelled": 1,
                                                     "errors": []}
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert run.state == "cancelled" and run.details["batches"] == []
    # Its Anthropic window batch is cancelled and registered for the sweep.
    assert stubs["cancelled"] == ["winbatch_1"]
    # The beat leaves it; a new run may start.
    assert iw.poll() == {}
    assert iw.start_run(user).state == "running"


def test_delete_all_my_content_cancels_a_run_that_read_before_it(
        app, stubs, tweets, monkeypatch):
    """The run's batches are cancelled at the provider, the run left as it
    is; what came back is collected, costed and not saved."""
    from backend.models import UserDataPurge
    from backend.tests.test_letter_drafts import _purge_stubs
    cancelled = []
    up = _purge_stubs(monkeypatch, cancelled)
    tweets.rows = _Tweets(40).rows
    user = _account("wren_d")
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent"
    now = datetime.utcnow() + timedelta(seconds=1)
    job = UserDataPurge(user_id=user.id, source="user", scope="content",
                        status="scheduled", requested_at=now,
                        scheduled_for=now + timedelta(days=30))
    _db.session.add(job)
    _db.session.commit()
    assert up.cancel_batches_read_before(user.id, job.id, now) == 1
    assert cancelled == [("anthropic", "winbatch_1")]
    assert iw.run_of(run.id).state == "running"
    # A run that read after the request is left to run.
    cancelled.clear()
    assert up.cancel_batches_read_before(
        user.id, job.id, now - timedelta(hours=1)) == 0
    assert cancelled == []


def test_a_letter_step_from_before_the_runs_is_ended_and_dropped(
        app, stubs):
    """A step 5 under way at the deploy kept its work on the draft: the
    letter screen's beat ends it with a sentence and drops what it had
    out; nothing of it is collected."""
    from backend.models import LetterDraft
    from backend.tests.test_letter_drafts import _cohort, _find, _prepared
    import backend.utils.letter_drafts as ld
    cid = _cohort()
    _prepared()
    did = _find(app, cid).get_json()["draft"]["id"]
    draft = _db.session.get(LetterDraft, did)
    draft.steps = dict(draft.steps or {}, intentions={
        "state": "running", "path": "windows", "run_id": "abc",
        "phase": "windows", "started_at": datetime.utcnow().isoformat(),
        "batches": [{"key": "openai:gpt-6-luna", "id": "winbatch_old"}],
        "windows": [], "merge": None})
    _db.session.commit()
    ld.poll()
    step = _db.session.get(LetterDraft, did).steps["intentions"]
    assert step["state"] == "failed" and step["error"] == _iw().LEGACY
    assert step["batches"] == [] and stubs["dropped"] == ["winbatch_old"]
    assert stubs["window_batches"] == []


def test_a_run_ends_after_its_timeout(app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    user = _account("wren_t")
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent"
    stubs["windows_ended"] = False
    run.started_at = datetime.utcnow() - iw.STEP_TIMEOUT - timedelta(minutes=1)
    _db.session.commit()
    assert iw.poll() == {"failed": 1}
    run = iw.run_of(run.id)
    assert run.state == "failed" and "48 hours" in run.details["error"]
