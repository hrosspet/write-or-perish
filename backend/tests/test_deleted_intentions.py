"""An inferred intention the person deleted is not inferred again in a
conversation (utils/deleted_intentions.py): the assistant reads what is
gone, and cannot add it as inferred. (A run over the whole writing:
test_letter_drafts_intentions_runs.py. Storage: test_introductions_stored.
py.)

Runs the real task through test_retrieval_loop's harness with a scripted
provider. The person and their intentions are made up.
"""
from datetime import datetime, timedelta

import pytest

from backend.extensions import db as _db
from backend.models import (
    DeletedIntention, Node, User, UserArtifact, UserPrompt,
)
from backend.tests.test_artifact_write_replay import _texts, _turn
from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    app, _llm_task_mod, _mk_artifact, _mk_user, _resp, _ScriptedProvider,
)
from backend.utils import deleted_intentions as deleted
from backend.utils.context_artifacts import attach_context_artifacts

PROMPT = ("SYSTEM PROMPT\n<user_intentions>\n{user_intentions}\n"
          "</user_intentions>")
LIST = "# Endorsed\n## Sail across\n*active*\nOne long trip."
NAME = "Teach strangers the water"
AGAIN = f"\n\n# Inferred\n## {NAME}\n*inferred, unconfirmed*\nAgain."


def _delete(user, name=NAME, minutes=-5, **kw):
    row = DeletedIntention(
        user_id=user.id, created_at=datetime.utcnow() + timedelta(
            minutes=minutes), **kw)
    row.set_entry({"name": name, "first": "Teaching keeps coming back.",
                   "block": f"## {name}", "line": 1, "after": ""})
    _db.session.add(row)
    _db.session.commit()
    return row


@pytest.fixture
def ann(app):  # noqa: F811
    user = _mk_user("ann", approved=True, plan="alpha")
    _mk_user("gpt-5", twitter_id="llm-gpt-5")
    _mk_artifact(user.id, "intentions", LIST, title="Intentions")
    _db.session.commit()
    app.config.update(INTRODUCTIONS_V1=True, INTRODUCTIONS_USER_IDS={user.id})
    return user


def _thread(user):
    prompt = UserPrompt(user_id=user.id, prompt_key="textmode",
                        title="Text", generated_by="default")
    prompt.set_content(PROMPT)
    _db.session.add(prompt)
    _db.session.flush()
    system = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                  privacy_level="private", ai_usage="chat")
    system.set_content(PROMPT)
    _db.session.add(system)
    _db.session.flush()
    attach_context_artifacts(system.id, user.id, prompt_record=prompt)
    _db.session.commit()
    return system


def _write(text, base_version=1):
    return {"id": "w1", "name": "update_artifact", "input": {
        "kind": "intentions", "updated_content": text,
        "base_version": base_version}}


def _current(user):
    return UserArtifact.latest_for(user.id, "intentions").get_content()


def test_the_assistant_reads_what_was_deleted_before(app, ann):  # noqa: F811
    _delete(ann)
    _delete(ann, "Kept from AI", ai_usage="none")
    _delete(ann, "sail ACROSS")                 # on the list again
    system = _thread(ann)
    _turn(ann, system, "Hello", [_resp("Hi.")])
    text = _texts()
    assert f"- {NAME}: Teaching keeps coming back." in text
    assert "deleted them" in text
    assert "Kept from AI" not in text and "sail ACROSS" not in text
    # The pre-warm sends the same bytes.
    warm = _llm_task_mod.render_system_message(system, ann.id)
    assert _ScriptedProvider.calls[0]["messages"][0]["text"].startswith(warm)


def test_a_later_delete_does_not_change_a_thread(app, ann):  # noqa: F811
    """The prompt's start stays the same in every reply of a thread, so
    that the provider's cache is read; the write is refused all the
    same."""
    system = _thread(ann)
    _, last = _turn(ann, system, "Hello", [_resp("Hi.")])
    first = _ScriptedProvider.calls[0]["messages"][0]["text"]
    _delete(ann, minutes=5)
    _turn(ann, last, "And now?", [_resp("Hm.")])
    assert _ScriptedProvider.calls[0]["messages"][0]["text"] == first
    assert NAME not in _texts()


@pytest.mark.parametrize("config", [
    {"INTRODUCTIONS_V1": False}, {"INTRODUCTIONS_USER_IDS": set()}])
def test_without_introductions_not_one_byte_changes(
        app, ann, config):  # noqa: F811
    system = _thread(ann)
    before = _llm_task_mod.render_system_message(system, ann.id)
    row = _delete(ann)
    assert _llm_task_mod.render_system_message(system, ann.id) != before
    app.config.update(config)
    assert _llm_task_mod.render_system_message(system, ann.id) == before
    # Nor is a write of the assistant's checked against it.
    _turn(ann, system, "Hello", [
        _resp("Noting it.", tool_calls=[_write(LIST + AGAIN)]),
        _resp("Noted.")])
    assert _current(ann) == LIST + AGAIN
    assert row in _db.session


def test_a_prompt_without_tools_does_not_name_them(app, ann):  # noqa: F811
    """Only a call that can write the list is told."""
    _delete(ann)
    text = _llm_task_mod.get_user_artifacts_context(ann.id)[2]
    assert NAME not in text
    text = _llm_task_mod.get_user_artifacts_context(ann.id, tools=True)[2]
    assert NAME in text


def test_it_cannot_be_inferred_again(app, ann):  # noqa: F811
    _delete(ann, "teach  strangers the WATER")
    system = _thread(ann)
    reply, _ = _turn(ann, system, "Hello", [
        _resp("Noting it.", tool_calls=[_write(LIST + AGAIN)]),
        _resp("I left it out.")])
    assert _current(ann) == LIST
    assert UserArtifact.version_count(ann.id, "intentions") == 1
    # The model reads why, and the stored record does not hold the name.
    assert "deleted it, so it can't be added under Inferred" in _texts(1)
    assert "strangers" not in (reply.tool_calls_meta or "").lower()


def test_when_the_person_says_it_is_theirs_it_is_added(
        app, ann):  # noqa: F811
    _delete(ann)
    system = _thread(ann)
    text = f"{LIST}\n\n## {NAME}\n*active*\nI do want it."
    _turn(ann, system, "It is mine after all", [
        _resp("Adding it.", tool_calls=[_write(text)]), _resp("Added.")])
    assert _current(ann) == text
    # And from then on it is not one of the deleted, also when a run gives
    # it another name.
    assert deleted.message(ann) is None
    _mk_artifact(ann.id, "intentions", text.replace(NAME, "Teach swimming"),
                 title="Intentions")
    _db.session.commit()
    assert deleted.message(ann) is None
    assert DeletedIntention.query.count() == 0


def test_an_inferred_one_that_is_there_may_stay(app, ann):  # noqa: F811
    """Restored through the history: the assistant's next edit elsewhere
    keeps it."""
    _delete(ann)
    _mk_artifact(ann.id, "intentions", LIST + AGAIN, title="Intentions")
    _db.session.commit()
    version = UserArtifact.latest_for(ann.id, "intentions")
    assert deleted.again_error(
        ann.id, version, (LIST + AGAIN).replace("One long", "Two")) is None


def test_a_deleted_one_keeps_the_training_key_rule(app, ann):  # noqa: F811
    """What a deleted intention says counts like the list it stood in: one
    not set to Train keeps the payload off the training key."""
    from backend.utils.api_keys import ContextUsage, rows_lost_licence
    User.query.get(ann.id).default_ai_usage = "train"
    UserArtifact.latest_for(ann.id, "intentions").ai_usage = "train"
    row = _delete(ann, ai_usage="train")
    usage = ContextUsage()
    _llm_task_mod.get_user_artifacts_context(ann.id, usage=usage, tools=True)
    assert usage.reason() is None
    assert usage.rows()["deleted_intention"] == [row.id]
    assert rows_lost_licence(usage.rows()) is None
    row.ai_usage = "chat"
    _db.session.commit()
    assert "deleted_intention" in rows_lost_licence(usage.rows())
    usage = ContextUsage()
    _llm_task_mod.get_user_artifacts_context(ann.id, usage=usage, tools=True)
    assert "a deleted intention" in usage.reason()


# ── The operator's backfill script ──────────────────────────────────────

def test_the_backfill_reads_them_before_the_archive(
        app, ann, monkeypatch):  # noqa: F811
    from backend.scripts import backfill_intentions as script
    monkeypatch.setattr(script, "build_user_export_content",
                        lambda user, **kw: "THE ARCHIVE \\1")
    template = ("Read.\n\n# The archive\n<user_archive>\n{user_export}\n"
                "</user_archive>")

    def text():
        messages, _, _ = script._build_messages(ann, template, 1000, False)
        return messages[0]["content"][0]["text"]
    plain = text()
    assert plain == template.replace("{user_export}", "THE ARCHIVE \\1")
    _delete(ann)
    head, tail = plain.split("# The archive\n")
    assert text() == (
        f"{head}{deleted.paragraph()}\n\nDeleted by the person\n\n"
        f"- {NAME}: Teaching keeps coming back.\n\n# The archive\n{tail}")
    app.config["INTRODUCTIONS_V1"] = False
    assert text() == plain
