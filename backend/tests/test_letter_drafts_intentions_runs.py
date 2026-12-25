"""Intentions runs (A.167, utils/intentions_windows): the one path that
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
    # One slice went out before the no; none after it, and it is
    # cancelled (kept until what ran is costed, then deleted).
    assert [b["id"] for b in stubs["window_batches"]] == ["winbatch_1"]
    assert stubs["kept"] == ["winbatch_1"]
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


# ── What the person deleted (Introductions) ─────────────────────────────

def _deleted(user, name, first="A sentence.", **kw):
    from backend.models import DeletedIntention
    row = DeletedIntention(user_id=user.id, **kw)
    row.set_entry({"name": name, "first": first, "block": f"## {name}",
                   "line": 1, "after": ""})
    _db.session.add(row)
    _db.session.commit()
    return row


def _merge_of(run_id, stubs):
    """The merge's messages, once the windows are read."""
    iw = _iw()
    assert iw.render(run_id, 0) == "sent"
    iw.poll()
    [merge] = [s for s in stubs["submitted"]
               if s["custom_id"].startswith("intm-")]
    return [m["content"][0]["text"] for m in merge["messages"]]


@pytest.mark.parametrize("on", [True, False])
def test_a_run_does_not_infer_again_what_the_person_deleted(
        app, stubs, tweets, on):
    """The merge gets the names and first sentences of the deleted ones a
    model may read and that are not on the list again; the windows' steps
    do not. A model that writes one all the same: it is not saved. With
    Introductions off nothing of it happens, to the byte."""
    from backend.utils.deleted_intentions import paragraph
    tweets.rows = _Tweets(40).rows
    user = _account("wren_del")
    app.config.update(INTRODUCTIONS_V1=on, INTRODUCTIONS_USER_IDS={user.id})
    _version(user, V2, "user", 0, datetime(2024, 3, 15))
    _deleted(user, "Teach strangers the water", "Teaching keeps coming.")
    _deleted(user, "Kept from AI", ai_usage="none")
    _deleted(user, "write a BOOK")          # on the list again (V2)
    iw = _iw()
    run = iw.start_run(user)
    texts = _merge_of(run.id, stubs)
    plain = iw.merge_template("mixed", own=True)
    if on:
        assert texts[-2] == ("Deleted by the person\n\n"
                             "- Teach strangers the water: Teaching keeps "
                             "coming.")
        at = plain.index(iw.OWN_LISTS_BEFORE)
        assert iw.merge_template("mixed", own=True, deleted=True) == (
            plain[:at] + paragraph() + "\n\n" + plain[at:])
        assert paragraph() in texts[-1]
    else:
        assert texts[-2].startswith("Their own list")
        assert paragraph() not in texts[-1]
        assert texts[-1].startswith(plain.split("{n_windows}")[0])
    everything = "\n".join(texts + _window_texts(stubs))
    assert "Kept from AI" not in everything
    assert "Teach strangers" not in "\n".join(_window_texts(stubs))
    _merge_done(stubs)
    iw.poll()
    assert iw.run_of(run.id).state == "done"
    saved = UserArtifact.latest_for(user.id, "intentions").get_content()
    if on:
        assert saved == MERGED.split("## Teach")[0].rstrip("\n")
    else:
        assert saved == MERGED


def test_the_name_alone_is_dropped_also_when_no_model_may_be_told(
        app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    user = _account("wren_none")
    app.config.update(INTRODUCTIONS_V1=True, INTRODUCTIONS_USER_IDS={user.id})
    _deleted(user, "Teach  strangers the WATER", ai_usage="none")
    iw = _iw()
    run = iw.start_run(user)
    assert "strangers" not in "\n".join(_merge_of(run.id, stubs)[:-1])
    _merge_done(stubs)
    iw.poll()
    assert "Teach strangers" not in UserArtifact.latest_for(
        user.id, "intentions").get_content()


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
    from backend.models import AnthropicBatchDeletion
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert run.state == "cancelled" and run.details["batches"] == []
    # Its Anthropic window batch is cancelled, kept for its cost row (the
    # sweep leaves it while the run is closing) and then deleted.
    assert stubs["cancelled"] == ["winbatch_1"]
    assert AnthropicBatchDeletion.query.filter_by(
        batch_id="winbatch_1").one().source == "intentions_run"
    from backend.utils import anthropic_batch_deletion as abd
    assert abd.still_needed(AnthropicBatchDeletion.query.filter_by(
        batch_id="winbatch_1").one()) is True
    assert iw.poll() == {"closed": 1}
    assert APICostLog.query.filter_by(
        user_id=user.id, request_type="intentions_window").count() == 1
    assert ((["winbatch_1"], "intentions_run"), {}) in stubs["deleted"].items
    run = iw.run_of(run.id)
    assert run.closing_since is None and run.state == "cancelled"
    assert iw.poll() == {}
    # A new run may start.
    assert iw.start_run(user).state == "running"


def test_two_starts_at_once_make_one_run(app, stubs, tweets, monkeypatch):
    """The admin's click and the letter screen at the same moment: the
    database holds one run under way per account, and the second start
    gets the run in flight."""
    tweets.rows = _Tweets(40).rows
    user = _account("wren_2")
    iw = _iw()
    first = iw.start_run(user)
    # The second start passed its own look before the first committed.
    monkeypatch.setattr(iw, "running_run", lambda user_id: (
        None if not getattr(iw, "_looked", False)
        else IntentionsRun.query.filter_by(user_id=user_id,
                                           state="running").first()))
    iw._looked = False
    real_models_for = iw.models_for

    def models_for(user, mark=False):
        iw._looked = True
        return real_models_for(user, mark=mark)
    monkeypatch.setattr(iw, "models_for", models_for)
    with pytest.raises(iw.Refused) as e:
        iw.start_run(user)
    assert e.value.code == "intentions_running"
    assert e.value.run.id == first.id
    assert IntentionsRun.query.filter_by(user_id=user.id).count() == 1
    del iw._looked


def test_the_letter_step_joins_a_run_the_admin_started(app, stubs, tweets):
    from backend.models import LetterDraft
    from backend.tests.test_letter_drafts import (
        _base, _client, _cohort, _find)
    from backend.tests.test_letter_drafts import _prepared_public
    tweets.rows = _Tweets(40).rows
    cid = _cohort()
    user = _prepared_public()
    admin_run = _iw().start_run(user)
    did = _find(app, cid).get_json()["draft"]["id"]
    r = _client(app, "peter").post(f"{_base(cid)}/{did}/steps/intentions")
    assert r.status_code == 202, r.get_json()
    step = _db.session.get(LetterDraft, did).steps["intentions"]
    assert step["run"] == admin_run.id and step["state"] == "running"
    assert IntentionsRun.query.filter_by(user_id=user.id).count() == 1


def test_a_part_that_finds_the_lock_held_is_queued_again(
        app, stubs, tweets, monkeypatch):
    """A beat's look holds the run's lock when the render task starts:
    the part runs again shortly, and the run follows that task; the beat
    does not take the first task's end for a render that sent nothing."""
    from contextlib import contextmanager
    from backend.utils import run_locks
    tweets.rows = _Tweets(40).rows
    user = _account("wren_r")
    iw = _iw()
    run = iw.start_run(user)
    assert run.details["task_id"] == "task-render-0"

    @contextmanager
    def held(key, ttl):
        yield False
    with monkeypatch.context() as m:
        m.setattr(run_locks, "single_run", held)
        assert iw.render(run.id, 0) == "requeued"
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert run.state == "running" and run.details["phase"] == "rendering"
    assert run.details["task_id"] == "task-render-0-again"
    assert stubs["requeued"] == [(run.id, 0, iw.RENDER_RETRY_SECONDS)]
    stubs["task_states"]["task-render-0"] = ("SUCCESS", "requeued")
    assert iw.poll() == {"rendering": 1}
    assert iw.run_of(run.id).state == "running"
    assert stubs["window_batches"] == []


# ── Ending while a part renders ─────────────────────────────────────────

def test_cancel_while_a_part_renders_sends_nothing_more_and_costs_what_went(
        app, stubs, tweets, monkeypatch):
    """The admin's cancel lands while a slice goes out: that batch is not
    added to the run but cancelled at the provider (its files kept until
    what ran is costed, then deleted), and no further slice goes out."""
    from backend.tasks import intentions as it
    from backend.utils import llm_batch
    tweets.rows = _Tweets(400, 5_000).rows
    app.config["PROFILE_BATCH_MAX_BYTES"] = 1     # every window its own slice
    user = _account("wren_x", model="gpt-6.2-astra")
    uid = user.id
    iw = _iw()
    run = iw.start_run(user)
    assert run.details["models"]["windows"] == "gpt-6-luna"
    stub = llm_batch.batch_submit

    def submit_then_cancel(*a, **kw):
        out = stub(*a, **kw)
        it.cancel_pending_intentions(uid)
        return out
    _patch_all(monkeypatch, "backend.utils.llm_batch", "batch_submit",
               submit_then_cancel)
    assert iw.render(run.id, 0) == "stopped"
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert [b["id"] for b in stubs["window_batches"]] == ["winbatch_1"]
    assert run.state == "cancelled" and run.details["batches"] == []
    assert stubs["kept"] == ["winbatch_1"]
    assert [c["id"] for c in run.details["closing"]] == ["winbatch_1"]
    assert stubs["dropped"] == []
    # The beat costs what ran and deletes the batch's files.
    assert iw.poll() == {"closed": 1}
    assert stubs["files_deleted"] == ["file-winbatch_1"]
    assert APICostLog.query.filter_by(
        user_id=uid, request_type="intentions_window").count() == 1


def test_cancel_between_slices_stops_before_the_next_count(
        app, stubs, tweets, monkeypatch):
    from backend.tasks import intentions as it
    tweets.rows = _Tweets(400, 5_000).rows
    user = _account("wren_z")
    uid = user.id
    iw = _iw()
    run = iw.start_run(user)
    import backend.llm_providers as lp
    calls = []

    def count_then_cancel(model_id, messages, keys):
        calls.append(model_id)
        if len(calls) == 1:
            it.cancel_pending_intentions(uid)
        return None
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(count_then_cancel))
    assert iw.render(run.id, 0) == "stopped"
    assert calls == ["claude-haiku-5.5"]
    assert stubs["window_batches"] == []
    assert iw.run_of(run.id).state == "cancelled"


def test_a_provider_switch_during_a_part_stops_before_the_next_count(
        app, stubs, tweets, monkeypatch):
    """The account moves to OpenAI while its Anthropic windows render: no
    further token count goes to Anthropic, nothing is sent, the run ends
    with its sentence."""
    from sqlalchemy.orm import Session
    import backend.llm_providers as lp
    tweets.rows = _Tweets(400, 5_000).rows
    user = _account("wren_w")
    uid = user.id
    iw = _iw()
    run = iw.start_run(user)
    assert run.details["models"]["windows"] == "claude-haiku-5.5"
    calls = []

    def count_then_switch(model_id, messages, keys):
        calls.append(model_id)
        if len(calls) == 1:
            with Session(_db.engine) as elsewhere:
                elsewhere.get(User, uid).preferred_model = "gpt-6.2-astra"
                elsewhere.commit()
        return None
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(count_then_switch))
    assert iw.render(run.id, 0) == "failed"
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert calls == ["claude-haiku-5.5"]
    assert stubs["window_batches"] == []
    assert run.state == "failed" and "another provider" in run.details["error"]


# ── A deletion of the writing while a run is out ────────────────────────

def _content_deletion(user_id):
    """A real "Delete all my content" request: a hidden-scope purge job,
    waiting its grace period."""
    from backend.models import UserDataPurge
    now = datetime.utcnow() + timedelta(seconds=1)
    job = UserDataPurge(user_id=user_id, source="self", scope="hidden",
                        status="scheduled", requested_at=now,
                        first_requested_at=now,
                        scheduled_for=now + timedelta(days=30))
    _db.session.add(job)
    _db.session.commit()
    return job


def test_after_delete_all_my_content_no_merge_is_sent(app, stubs, tweets):
    """The review's probe: the windows are back, then the person asks to
    delete all their content; the next look sends no merge (its window
    lists are read from that writing), the run fails with a plain
    sentence, and nothing is saved."""
    tweets.rows = _Tweets(40).rows
    user = _account("wren_h")
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent"
    _content_deletion(user.id)
    iw.poll()
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert not [s for s in stubs["submitted"]
                if s["custom_id"].startswith("intm-")]
    assert run.state == "failed" and run.details["error"] == iw.DELETION
    assert UserArtifact.latest_for(user.id, "intentions") is None
    # The window batches that came back are costed and deleted.
    assert ((["winbatch_1"], "intentions_run"), {}) in stubs["deleted"].items


def test_a_deletion_request_while_a_part_renders_stops_its_slices(
        app, stubs, tweets, monkeypatch):
    from backend.utils import llm_batch
    tweets.rows = _Tweets(400, 5_000).rows
    app.config["PROFILE_BATCH_MAX_BYTES"] = 1     # every window its own slice
    user = _account("wren_q", model="gpt-6.2-astra")
    uid = user.id
    iw = _iw()
    run = iw.start_run(user)
    stub = llm_batch.batch_submit

    def submit_then_delete(*a, **kw):
        out = stub(*a, **kw)
        if len(stubs["window_batches"]) == 1:
            _content_deletion(uid)
        return out
    _patch_all(monkeypatch, "backend.utils.llm_batch", "batch_submit",
               submit_then_delete)
    assert iw.render(run.id, 0) == "failed"
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    # The slice that went out before the request is cancelled; none after.
    assert [b["id"] for b in stubs["window_batches"]] == ["winbatch_1"]
    assert stubs["kept"] == ["winbatch_1"]
    assert run.state == "failed" and run.details["error"] == iw.DELETION


def test_no_run_starts_while_a_deletion_waits(app, stubs, tweets):
    tweets.rows = _Tweets(40).rows
    user = _account("wren_g")
    _content_deletion(user.id)
    with pytest.raises(_iw().Refused, match="deletion"):
        _iw().start_run(user)
    assert stubs["window_batches"] == []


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


# ── The account read again before each step that sends (#864) ──────────
# Each change is written as another request writes it (its own session),
# so the run's loaded account keeps the value it began with until it reads
# the account again.

def _elsewhere(uid, **values):
    from sqlalchemy.orm import Session
    with Session(_db.engine) as other:
        user = other.get(User, uid)
        for name, value in values.items():
            setattr(user, name, value)
        other.commit()


def _account_deletion(user_id):
    """A requested account deletion, waiting its grace period."""
    from backend.models import UserDataPurge
    now = datetime.utcnow() + timedelta(seconds=1)
    job = UserDataPurge(user_id=user_id, source="self", scope="all",
                        delete_account=True, status="scheduled",
                        requested_at=now, first_requested_at=now,
                        scheduled_for=now + timedelta(days=30))
    _db.session.add(job)
    _db.session.commit()
    return job


# (what the change does, a word of the sentence the run ends with)
CHANGES = {
    "AI usage None": (
        lambda uid: _elsewhere(uid, default_ai_usage="none"), "opted out"),
    "provider": (
        lambda uid: _elsewhere(uid, preferred_model="gpt-6.2-astra"),
        "another provider"),
    "account deletion": (_account_deletion, "deleted or being deleted"),
    "Delete all my content": (_content_deletion, "deletion of this account"),
}


@pytest.mark.parametrize("where", ["between windows", "inside a fitting"])
@pytest.mark.parametrize("change", ["AI usage None", "provider"])
def test_a_change_while_a_part_renders_stops_before_the_next_count(
        app, stubs, tweets, monkeypatch, change, where):
    """The account is set to AI usage None, or moves to another provider,
    right after a window's first token count: no further count goes out,
    also not the count of the same window rendered smaller to fit its cap
    ("inside a fitting"), nothing is sent, and the run ends with its
    sentence."""
    import backend.llm_providers as lp
    tweets.rows = _Tweets(400, 5_000).rows
    user = _account("wren_rc")
    uid = user.id
    iw = _iw()
    run = iw.start_run(user)
    assert run.details["models"]["windows"] == "claude-haiku-5.5"
    calls = []

    def count_then_change(model_id, messages, keys):
        calls.append(model_id)
        if len(calls) == 1:
            CHANGES[change][0](uid)
            if where == "inside a fitting":
                return 10**9    # over the cap: rendered smaller, counted again
        return None
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(count_then_change))
    assert iw.render(run.id, 0) == "failed"
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert calls == ["claude-haiku-5.5"]
    assert stubs["window_batches"] == []
    assert run.state == "failed" and CHANGES[change][1] in run.details["error"]


@pytest.mark.parametrize("change", [
    "AI usage None", "account deletion", "Delete all my content"])
def test_a_change_while_the_windows_are_out_cancels_them_and_costs_what_ran(
        app, stubs, tweets, change):
    """The account changes while its window batches run: the beat's next
    look ends the run with its sentence and cancels them at the provider,
    keeping them until what ran is read; once they end, each result's cost
    is logged, the batch is collected as Loore's cancel (not a provider
    failure) and deleted. No merge is sent and nothing is saved."""
    tweets.rows = _Tweets(40).rows
    user = _account("wren_wo")
    uid = user.id
    iw = _iw()
    run = iw.start_run(user)
    stubs["windows_ended"] = False
    assert iw.render(run.id, 0) == "sent"
    assert iw.poll() == {"waiting": 1}    # out, and nothing changed
    CHANGES[change][0](uid)
    assert iw.poll() == {"failed": 1}
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert run.state == "failed" and CHANGES[change][1] in run.details["error"]
    assert stubs["cancelled"] == ["winbatch_1"]
    assert [c["id"] for c in run.details["closing"]] == ["winbatch_1"]
    stubs["windows_ended"] = True
    assert iw.poll() == {"closed": 1}
    assert stubs["collected_as_cancelled"] == ["winbatch_1"]
    assert APICostLog.query.filter_by(
        user_id=uid, request_type="intentions_window").count() == 1
    assert not [s for s in stubs["submitted"]
                if s["custom_id"].startswith("intm-")]
    assert UserArtifact.latest_for(uid, "intentions") is None


@pytest.mark.parametrize("change", ["AI usage None", "Delete all my content"])
def test_a_change_while_the_merge_is_out_cancels_it_and_costs_what_ran(
        app, stubs, tweets, change):
    """The account changes while the merge runs: the next look ends the
    run and cancels the merge, kept until it is read; it ran before the
    cancel landed, so its cost is logged, and nothing is saved."""
    tweets.rows = _Tweets(40).rows
    user = _account("wren_mo")
    uid = user.id
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent"
    iw.poll()
    assert iw.run_of(run.id).details["phase"] == "merge"
    assert iw.poll() == {"waiting": 1}
    CHANGES[change][0](uid)
    assert iw.poll() == {"failed": 1}
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert run.state == "failed" and CHANGES[change][1] in run.details["error"]
    assert stubs["cancelled"] == ["msgbatch_merge_1"]
    _merge_done(stubs)
    assert iw.poll() == {"closed": 1}
    assert stubs["collected_as_cancelled"] == ["msgbatch_merge_1"]
    assert APICostLog.query.filter_by(
        user_id=uid, request_type="intentions_infer").count() == 1
    assert UserArtifact.latest_for(uid, "intentions") is None


@pytest.mark.parametrize("change", ["AI usage None", "provider"])
def test_a_change_after_the_merges_count_sends_no_merge(
        app, stubs, tweets, monkeypatch, change):
    """The account changes between the merge's token count and its
    request: the request does not go out, to either provider."""
    import backend.llm_providers as lp
    tweets.rows = _Tweets(400, 5_000).rows
    user = _account("wren_mc")
    uid = user.id
    iw = _iw()
    run = iw.start_run(user)
    assert run.details["models"] == {"windows": "claude-haiku-5.5",
                                     "merge": "claude-opus-5.5"}
    assert iw.render(run.id, 0) == "sent"
    merge_counts = []

    def count(model_id, messages, keys):
        if model_id == "claude-opus-5.5":
            merge_counts.append(model_id)
            CHANGES[change][0](uid)
        return None
    monkeypatch.setattr(lp.LLMProvider, "count_tokens", staticmethod(count))
    assert iw.poll() == {"failed": 1}
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert merge_counts == ["claude-opus-5.5"]
    assert not [s for s in stubs["submitted"]
                if s["custom_id"].startswith("intm-")]
    assert run.state == "failed" and CHANGES[change][1] in run.details["error"]


# ── An entry changed after its window was rendered (#864) ───────────────

def _entry(user, text, at, tokens=50, usage="chat"):
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level="private", ai_usage=usage, token_count=tokens,
                created_at=at, updated_at=at)
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


def _change_entry(node_id, how):
    from sqlalchemy.orm import Session
    with Session(_db.engine) as other:
        node = other.get(Node, node_id)
        if how == "AI usage None":
            node.ai_usage = "none"
        else:
            node.deleted_at = datetime.utcnow()
        other.commit()


def _window_texts(stubs):
    return [m["content"][0]["text"] for b in stubs["window_batches"]
            for r in b["requests"] for m in r["messages"]]


@pytest.mark.parametrize("how", ["AI usage None", "deleted"])
def test_an_entry_changed_after_its_window_was_rendered_is_not_sent(
        app, stubs, monkeypatch, how):
    """The real render: an entry is marked None (or deleted) right after
    its window was rendered and counted, before the window goes out. The
    window is rendered again without it and counted again; the request
    carries the other entry and not this one."""
    import backend.llm_providers as lp
    user = _account("wren_ec", private=False)
    _entry(user, "KEEP-ENTRY about the harbour", datetime(2024, 1, 1))
    gone = _entry(user, "GONE-ENTRY about a secret", datetime(2024, 1, 2))
    gone_id = gone.id
    calls = []

    def count_then_change(model_id, messages, keys):
        calls.append(messages[0]["content"][0]["text"])
        if len(calls) == 1:
            _change_entry(gone_id, how)
        return None
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(count_then_change))
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent", iw.run_of(run.id).details
    assert len(calls) == 2 and "GONE-ENTRY" in calls[0]
    assert "GONE-ENTRY" not in calls[1]
    texts = _window_texts(stubs)
    assert texts and any("KEEP-ENTRY" in t for t in texts)
    assert not any("GONE-ENTRY" in t for t in texts)


def test_an_entry_only_quoted_in_a_window_and_marked_none_is_not_sent(
        app, stubs, monkeypatch):
    """An older entry, sent in the first window, is quoted by a newer one
    in the second. It is marked None after the second window was rendered
    and before it goes out: the second window is rendered again, and the
    quoted text is not in it."""
    import backend.llm_providers as lp
    app.config["PROFILE_BATCH_MAX_BYTES"] = 1     # every window its own slice
    user = _account("wren_qe", private=False)
    old = _entry(user, "OLDQUOTED secret words", datetime(2024, 1, 1),
                 tokens=150_000)
    old_id = old.id
    _entry(user, f"NEWENTRY quoting {{quote:{old_id}}}",
           datetime(2024, 6, 1), tokens=150_000)
    calls = []

    def count_then_change(model_id, messages, keys):
        text = messages[0]["content"][0]["text"]
        calls.append(text)
        if "NEWENTRY" in text and len(calls) == 2:
            _change_entry(old_id, "AI usage None")
        # Each entry's stored size is large, its text short: the count
        # says it fits.
        return 1_000
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(count_then_change))
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent", iw.run_of(run.id).details
    first, second = stubs["window_batches"]
    first_text = first["requests"][0]["messages"][0]["content"][0]["text"]
    second_text = second["requests"][0]["messages"][0]["content"][0]["text"]
    # The first window went out before the change; the quote in the
    # second was resolved before it, and not when it went out.
    assert "OLDQUOTED" in first_text and "NEWENTRY" not in first_text
    assert "OLDQUOTED" in calls[1]
    assert "NEWENTRY" in second_text and "OLDQUOTED" not in second_text



def test_entries_that_keep_changing_stop_the_run_with_nothing_sent(
        app, stubs, monkeypatch):
    """Each render's count is followed by another entry's deletion: after
    ENTRY_RERENDERS renders again the run fails, and nothing of the slice
    is sent."""
    import backend.llm_providers as lp
    user = _account("wren_kc", private=False)
    ids = [_entry(user, f"ENTRY-{i} about the tide",
                  datetime(2024, 1, 1 + i)).id for i in range(5)]
    calls = []

    def count_then_delete(model_id, messages, keys):
        calls.append(model_id)
        _change_entry(ids[len(calls) - 1], "deleted")
        return None
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(count_then_delete))
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "failed"
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert len(calls) == 1 + iw.ENTRY_RERENDERS
    assert stubs["window_batches"] == []
    assert run.details["error"] == iw.ENTRIES_CHANGED

# ── A batch Loore cancelled is no provider failure (#864) ───────────────

def _cancel_asked(monkeypatch):
    """user_purge's provider cancel, recorded with its arguments."""
    from backend.tests.test_letter_drafts import _purge_stubs
    up = _purge_stubs(monkeypatch, [])
    asked = []
    monkeypatch.setattr(up, "_cancel_provider_batch",
                        lambda provider, batch_id, key_type="chat", **kw:
                        asked.append((provider, batch_id, kw)))
    return up, asked


def _restored(job):
    """The person takes the deletion back."""
    job.status = "cancelled"
    job.cancelled_at = datetime.utcnow()
    _db.session.commit()


def test_delete_all_my_content_asks_each_batch_once_and_keeps_what_ran(
        app, stubs, tweets, monkeypatch):
    """"Delete all my content" asks the provider to cancel the run's
    window batch once, keeping its results for the cost rows (an OpenAI
    batch's output stays). The deletion is taken back before the beat
    looks, and the window never ran: the batch is collected as Loore's
    cancel, and the run ends with the deletion's sentence, not as a
    provider's failure ("Missing window lists")."""
    up, asked = _cancel_asked(monkeypatch)
    tweets.rows = _Tweets(40).rows
    user = _account("wren_dc", model="gpt-6.2-astra")
    iw = _iw()
    run = iw.start_run(user)
    stubs["windows_ended"] = False
    assert iw.render(run.id, 0) == "sent"
    key = iw.run_of(run.id).details["batches"][0]["key"]
    assert key.startswith("openai")
    job = _content_deletion(user.id)
    assert up.cancel_batches_read_before(user.id, job.id,
                                         job.requested_at) == 1
    assert asked == [(key, "winbatch_1", {"keep_results": True,
                                          "where": "content deletion"})]
    # Asked once: a second request does not reach the batch again.
    assert up.cancel_batches_read_before(user.id, job.id,
                                         job.requested_at) == 0
    assert len(asked) == 1
    _restored(job)
    stubs["windows_ended"] = True
    stubs["window_result"] = lambda cid: None      # it never ran
    assert iw.poll() == {"failed": 1}
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert run.details["error"] == iw.DELETION
    assert stubs["collected_as_cancelled"] == ["winbatch_1"]
    assert not [s for s in stubs["submitted"]
                if s["custom_id"].startswith("intm-")]


def test_a_merge_loore_cancelled_is_not_a_provider_failure(
        app, stubs, tweets, monkeypatch):
    """"Delete all my content" cancels the merge before it ran; the
    deletion is taken back before the beat looks. The run ends with the
    deletion's sentence, not "did not come back from the provider", and
    nothing is costed for a merge that never ran."""
    from backend.utils.llm_batch import BatchItemCancelled
    up, asked = _cancel_asked(monkeypatch)
    tweets.rows = _Tweets(40).rows
    user = _account("wren_mx")
    iw = _iw()
    run = iw.start_run(user)
    assert iw.render(run.id, 0) == "sent"
    iw.poll()
    assert iw.run_of(run.id).details["phase"] == "merge"
    job = _content_deletion(user.id)
    assert up.cancel_batches_read_before(user.id, job.id,
                                         job.requested_at) == 1
    assert [a[1] for a in asked] == ["msgbatch_merge_1"]
    _restored(job)
    stubs["merge_collect"] = BatchItemCancelled("canceled before it ran")
    assert iw.poll() == {"failed": 1}
    run = iw.run_of(run.id)
    _db.session.refresh(run)
    assert run.details["error"] == iw.DELETION
    assert APICostLog.query.filter_by(
        user_id=user.id, request_type="intentions_infer").count() == 0
