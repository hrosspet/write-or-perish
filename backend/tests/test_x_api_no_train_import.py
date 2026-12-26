"""Tweets fetched through the X API are never stored at Train (#689).

- create_twitter_nodes (every pre-fill and the user's own upload): the X
  API pre-fill creates them at Chat at most; None stays None.
- The user's own archive upload at Train leaves the X API copies it
  skips at Chat, lowers one stored at Train before the rule, and says so
  in its result (``kept_from_train``); its own new tweets get Train.
- backend/scripts/cap_x_api_train.py: lowers stored Train to Chat on the
  X API entries (dry run by default, counts only, idempotent), reports
  the unlabelled tweets of accounts with an X API pre-fill, labels them
  only for the accounts named, and gives shares made from a marked reply
  the reply's mark.

Uses the minimal Flask app of test_twitter_import.
"""
import os
import sys
from datetime import datetime

from backend.tests.test_twitter_import import (  # noqa: F401 (fixture)
    app, _make_user, _rows,
)
from backend.extensions import db as _db
from backend.models import APICostLog, Node, ShareDraft
from backend.utils.privacy import shown_ai_usage


def _import(user, provenance, ai_usage, include_replies=True,
            on_deleted=None):
    from backend.routes.import_data import create_twitter_nodes
    return create_twitter_nodes(
        user_id=user.id, rows=iter(_rows()), total=3,
        import_type="separate_nodes", include_replies=include_replies,
        privacy_level="private", ai_usage=ai_usage, on_deleted=on_deleted,
        provenance=provenance,
    )


def _usage(user):
    return {n.source_key: (n.provenance, n.ai_usage)
            for n in Node.query.filter_by(human_owner_id=user.id)}


def test_an_x_api_pre_fill_never_creates_train(app):  # noqa: F811
    u = _make_user("alice")

    result = _import(u, "prefill_x", "train")

    assert result["created"] == 3
    assert result["kept_from_train"] == 3
    assert {usage for _, usage in _usage(u).values()} == {"chat"}


def test_an_x_api_pre_fill_keeps_none(app):  # noqa: F811
    """Control: an account set to None keeps None."""
    u = _make_user("alice")

    _import(u, "prefill_x", "none")

    assert {usage for _, usage in _usage(u).values()} == {"none"}


def test_the_users_own_upload_can_be_train(app):  # noqa: F811
    """Control: the user's own archive upload goes to Train."""
    u = _make_user("alice")

    result = _import(u, "archive_upload", "train")

    assert result["created"] == 3
    assert {usage for _, usage in _usage(u).values()} == {"train"}


def test_an_own_upload_at_train_never_leaves_an_x_api_copy_at_train(app):  # noqa: F811
    """The pre-fill brought in tweets 1 and 3 (no replies) through the X
    API; the user's own upload at Train adds the reply (4) at Train. The
    tweets it skips as already imported are never X API copies at Train:
    here they stay at Chat and the result counts them. (With #662 the
    upload claims them as the user's own, provenance archive_upload,
    and they may take Train; the count is then 0. Either way holds.)"""
    u = _make_user("alice")
    _import(u, "prefill_x", "chat", include_replies=False)

    result = _import(u, "archive_upload", "train")

    usage = _usage(u)
    assert result["created"] == 1
    assert usage["twitter:4"] == ("archive_upload", "train")
    for key in ("twitter:1", "twitter:3"):
        assert usage[key] in {("prefill_x", "chat"), ("archive_upload", "train")}
    assert result["kept_from_train"] == sum(
        usage[k][0] == "prefill_x" for k in ("twitter:1", "twitter:3"))


def test_a_re_import_at_train_lowers_an_x_api_copy_stored_at_train(app):  # noqa: F811
    """An X API tweet stored at Train before the rule is lowered to Chat
    by a re-import asking Train that would otherwise have left it as it
    was, and the result counts every X API tweet it kept at Chat."""
    u = _make_user("alice")
    _import(u, "prefill_x", "chat")
    Node.query.filter_by(source_key="twitter:1").update({"ai_usage": "train"})
    _db.session.commit()

    result = _import(u, "prefill_x", "train")

    assert result["updated"] == 1 and result["kept_from_train"] == 3
    assert {usage for _, usage in _usage(u).values()} == {"chat"}


def test_an_own_upload_at_chat_says_nothing_about_train(app):  # noqa: F811
    """Control: an import that doesn't ask for Train reports nothing."""
    u = _make_user("alice")
    _import(u, "prefill_x", "chat")

    result = _import(u, "archive_upload", "none")

    assert result.get("kept_from_train", 0) == 0
    assert {usage for _, usage in _usage(u).values()} == {"none"}


def test_a_restore_from_the_users_own_upload_is_theirs(app):  # noqa: F811
    """Control: a deleted X API tweet that the user's own upload restores
    comes back as the upload's copy, so it may be Train."""
    u = _make_user("alice")
    _import(u, "prefill_x", "chat")
    Node.query.filter_by(source_key="twitter:1").update(
        {"deleted_at": datetime.utcnow()})
    _db.session.commit()

    result = _import(u, "archive_upload", "train", on_deleted="restore")

    assert result["restored"] == 1
    assert _usage(u)["twitter:1"] == ("archive_upload", "train")


def test_a_restore_of_an_x_api_copy_comes_back_at_chat(app):  # noqa: F811
    from backend.routes.import_data import _restore_node
    u = _make_user("alice")
    n = Node(user_id=u.id, human_owner_id=u.id, node_type="user",
             source_key="twitter:1", deleted_at=datetime.utcnow(),
             ai_usage="none", provenance="archive_upload")
    n.set_content("stale")
    _db.session.add(n)
    _db.session.commit()

    _restore_node(n.id, "fresh", "private", "train", provenance="prefill_x")

    assert Node.query.get(n.id).ai_usage == "chat"


# ── the admin command ────────────────────────────────────────────────────

def _script():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                    "scripts"))
    import cap_x_api_train
    return cap_x_api_train


def _row(user, key, provenance, ai_usage, origin="twitter"):
    n = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
             privacy_level="private", ai_usage=ai_usage, origin=origin,
             source_key=key, provenance=provenance,
             updated_at=datetime(2026, 9, 1))
    n.set_content("text")
    _db.session.add(n)
    _db.session.flush()
    return n


def _seed():
    """alice: X API tweets (2 at Train, 1 at Chat), her own upload at
    Train, two unlabelled tweets; she had an X API pre-fill. bob: an
    unlabelled tweet at Train and no X API pre-fill."""
    alice, bob = _make_user("alice"), _make_user("bob")
    x1 = _row(alice, "twitter:1", "prefill_x", "train")
    x2 = _row(alice, "twitter:2", "prefill_x", "train")
    _row(alice, "twitter:3", "prefill_x", "chat")
    own = _row(alice, "twitter:4", "archive_upload", "train")
    old = _row(alice, "twitter:5", None, "train")
    _row(alice, "twitter:6", None, "chat")
    bobs = _row(bob, "twitter:7", None, "train")
    _db.session.add(APICostLog(user_id=alice.id, model_id="x-api/timeline",
                               request_type="x_prefill", cost_microdollars=1))
    _db.session.commit()
    return alice, bob, x1, x2, own, old, bobs


def test_the_command_lowers_x_api_train_and_nothing_else(app):  # noqa: F811
    script = _script()
    alice, bob, x1, x2, own, old, bobs = _seed()

    assert script.cap(apply=False) == 2                   # dry run
    assert Node.query.get(x1.id).ai_usage == "train"

    assert script.cap(apply=True, batch_size=1) == 2
    _db.session.expire_all()
    assert Node.query.get(x1.id).ai_usage == "chat"
    assert Node.query.get(x2.id).ai_usage == "chat"
    assert Node.query.get(x1.id).updated_at == datetime(2026, 9, 1)
    assert Node.query.get(own.id).ai_usage == "train"     # her own upload
    assert Node.query.get(old.id).ai_usage == "train"     # unlabelled
    assert Node.query.get(bobs.id).ai_usage == "train"
    assert script.cap(apply=True) == 0                    # idempotent


def test_the_command_reports_unlabelled_tweets_of_x_prefilled_accounts(app):  # noqa: F811
    script = _script()
    _seed()

    labelled, unlabelled = script.survey()

    assert labelled == {"train": 2, "chat": 1}
    # bob had no X API pre-fill: his unlabelled tweet is not counted.
    assert unlabelled == {"train": (1, 1), "chat": (1, 1)}
    alice_id = Node.query.filter_by(source_key="twitter:5").one().human_owner_id
    assert script.unlabelled_by_account() == [
        (alice_id, "never", {"train": 1, "chat": 1})]


def test_a_run_labels_accounts_nobody_signed_into_and_lists_the_rest(app):  # noqa: F811
    """alice was pre-filled and never signed in: her unlabelled tweets came
    from a pre-fill and are labelled. carol signed in, so her unlabelled
    tweet may be her own upload: it keeps Train and is listed."""
    script = _script()
    alice, bob, x1, x2, own, old, bobs = _seed()
    carol = _make_user("carol")
    carol.last_seen_at = datetime(2026, 10, 1)
    carols = _row(carol, "twitter:8", None, "train")
    _db.session.add(APICostLog(user_id=carol.id, model_id="x-api/timeline",
                               request_type="x_prefill", cost_microdollars=1))
    _db.session.commit()
    lines = []

    script.run(apply=False, out=lines.append)
    assert Node.query.get(old.id).provenance is None      # dry run
    assert lines[-1].startswith("dry run")

    lines.clear()
    script.run(apply=True, out=lines.append)
    _db.session.expire_all()
    assert (Node.query.get(old.id).provenance,
            Node.query.get(old.id).ai_usage) == ("prefill_x", "chat")
    assert (Node.query.get(carols.id).provenance,
            Node.query.get(carols.id).ai_usage) == (None, "train")
    assert Node.query.get(bobs.id).provenance is None     # no X pre-fill
    assert any(f"account(s) {carol.id}" in line for line in lines)


def test_the_command_labels_only_the_accounts_named(app):  # noqa: F811
    script = _script()
    alice, bob, x1, x2, own, old, bobs = _seed()

    dry = script.label_user(alice.id, apply=False)
    assert dict(dry) == {"train": 1, "chat": 1}
    assert Node.query.get(old.id).provenance is None

    script.label_user(alice.id, apply=True)
    _db.session.expire_all()
    assert (Node.query.get(old.id).provenance,
            Node.query.get(old.id).ai_usage) == ("prefill_x", "chat")
    assert Node.query.get(own.id).provenance == "archive_upload"
    assert Node.query.get(bobs.id).provenance is None
    assert dict(script.label_user(alice.id, apply=True)) == {}


def test_the_command_gives_older_shares_the_mark_of_their_reply(app):  # noqa: F811
    """Published before a share kept the mark: the share and its public
    entry get it from the reply. A share of an unmarked reply, and one
    whose reply is gone, stay as they are."""
    script = _script()
    alice = _make_user("alice")
    marked, plain = _row(alice, "r1", None, "chat"), _row(alice, "r2", None, "chat")
    marked.unlicensed_input = "x_api"
    out = {}
    for name, reply in (("marked", marked), ("plain", plain), ("gone", None)):
        entry = _row(alice, f"p-{name}", None, "train")
        entry.privacy_level = "public"
        share = ShareDraft(user_id=alice.id, status="published",
                           source_node_id=reply and reply.id,
                           public_node_id=entry.id)
        share.set_content("text")
        _db.session.add(share)
        out[name] = (share, entry)
    draft = ShareDraft(user_id=alice.id, source_node_id=marked.id)
    draft.set_content("text")
    _db.session.add(draft)
    _db.session.commit()

    def marks():
        _db.session.expire_all()
        return {name: [row.unlicensed_input for row in rows]
                for name, rows in out.items()}

    assert script.mark_shares() == (2, 1)                 # dry run
    assert marks()["marked"] == [None, None]
    entry = out["marked"][1]
    changed_at = entry.updated_at

    assert script.mark_shares(apply=True) == (2, 1)
    assert marks() == {"marked": ["x_api", "x_api"],
                       "plain": [None, None], "gone": [None, None]}
    assert draft.unlicensed_input == "x_api"
    assert shown_ai_usage(entry) == "chat"
    assert entry.updated_at == changed_at
    assert script.mark_shares(apply=True) == (0, 0)       # idempotent


# ── review of #691: a claim replaces the text; dumps; --label-user ───────

def _upload(user, rows, ai_usage="train"):
    from backend.routes.import_data import create_twitter_nodes
    return create_twitter_nodes(
        user_id=user.id, rows=iter(rows), total=len(rows),
        import_type="separate_nodes", include_replies=True,
        privacy_level="private", ai_usage=ai_usage, on_deleted=None,
        provenance="archive_upload")


def _crafted(tweet_id, text):
    """A row of a made-up archive: only a tweet id and any text."""
    return {"id_str": str(tweet_id), "full_text": text,
            "created_at": "Mon Aug 24 10:00:00 +0000 2026",
            "is_reply": False}


def test_an_upload_claims_an_x_api_post_only_with_its_own_text(app):  # noqa: F811
    """The review's probe 4: a zip holding only data/tweets.js with the
    post's id and other text turned the X API copy into archive_upload at
    Train with the X API text still stored. The upload's text now replaces
    it: what Loore keeps under the upload's provenance is the upload's."""
    u = _make_user("alice")
    _import(u, "prefill_x", "chat", include_replies=False)
    x_text = Node.query.filter_by(source_key="twitter:1").one().get_content()

    _upload(u, [_crafted(1, "anything at all")])

    node = Node.query.filter_by(source_key="twitter:1").one()
    assert node.get_content() == "anything at all" != x_text
    assert (node.provenance, node.ai_usage) == ("archive_upload", "train")


def test_an_upload_leaves_an_x_api_post_the_person_edited(app):  # noqa: F811
    """The person's edit wins: the post stays the pre-fill's, at Chat,
    with their text."""
    from backend.models import NodeVersion
    u = _make_user("alice")
    _import(u, "prefill_x", "chat", include_replies=False)
    node = Node.query.filter_by(source_key="twitter:1").one()
    version = NodeVersion(node_id=node.id)
    version.set_content(node.get_content())
    _db.session.add(version)
    node.set_content("my edit")
    _db.session.commit()

    result = _upload(u, [_crafted(1, "anything at all")])

    node = Node.query.filter_by(source_key="twitter:1").one()
    assert node.get_content() == "my edit"
    assert (node.provenance, node.ai_usage) == ("prefill_x", "chat")
    assert result["kept_from_train"] == 1


def _dump(folder, user_id, tweet_ids):
    import json
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / f"handle{user_id}-2026-09-01T00-00-00Z.jsonl", "w",
              encoding="utf-8") as f:
        f.write(json.dumps({"_meta": "loore x-api pre-fill",
                            "for_user_id": user_id}) + "\n")
        for i in tweet_ids:
            f.write(json.dumps({"id": str(i), "text": "public post"}) + "\n")


def test_a_dump_settles_which_old_tweets_came_through_the_x_api(app, tmp_path):  # noqa: F811
    """carol signed in and had both kinds of pre-fill before provenance
    existed. Her X API dump lists tweet 8: it is labelled; tweet 9 (not in
    the dump: the Community Archive's, or her own) is left as it is."""
    script = _script()
    carol = _make_user("carol")
    carol.last_seen_at = datetime(2026, 10, 1)
    listed = _row(carol, "twitter:8", None, "train")
    other = _row(carol, "twitter:9", None, "train")
    _db.session.add(APICostLog(user_id=carol.id, model_id="x-api/timeline",
                               request_type="x_prefill", cost_microdollars=1))
    _db.session.commit()
    _dump(tmp_path / "x-api", carol.id, [8, 7])
    dumps = script.read_dumps(tmp_path / "x-api")
    assert dumps == {carol.id: {"8", "7"}}
    lines = []

    script.run(apply=True, dumps=dumps, out=lines.append)

    _db.session.expire_all()
    assert (Node.query.get(listed.id).provenance,
            Node.query.get(listed.id).ai_usage) == ("prefill_x", "chat")
    assert (Node.query.get(other.id).provenance,
            Node.query.get(other.id).ai_usage) == (None, "train")
    assert any("listed in its X API dump" in line for line in lines)
    assert any("accounts someone has signed into" in line for line in lines)


def test_label_user_refuses_an_account_with_no_x_prefill(app):  # noqa: F811
    """The review's probe 6: an account with no X API pre-fill had its own
    old tweet stamped prefill_x."""
    script = _script()
    dave = _make_user("dave")
    own = _row(dave, "twitter:77", None, "train")
    _db.session.commit()
    lines = []

    ok = script.run(apply=True, label_users=[dave.id], out=lines.append)

    _db.session.expire_all()
    assert ok is False
    assert (Node.query.get(own.id).provenance,
            Node.query.get(own.id).ai_usage) == (None, "train")
    assert any("--label-user refused" in line for line in lines)


def test_a_todo_merge_keeps_the_mark_of_its_proposal_or_list(app):  # noqa: F811
    from backend.models import UserTodo
    from backend.tasks.voice_todo_merge import _merge_input_mark
    u = _make_user("alice")
    proposal = _row(u, None, None, "train", origin=None)
    todo = UserTodo(user_id=u.id, generated_by="t", ai_usage="train")
    todo.set_content("- a")
    _db.session.add(todo)
    _db.session.commit()
    assert _merge_input_mark(proposal, todo) is None          # control
    todo.unlicensed_input = "x_api"
    assert _merge_input_mark(proposal, todo) == "x_api"
    todo.unlicensed_input = None
    proposal.unlicensed_input = "x_api"
    assert _merge_input_mark(proposal, None) == "x_api"


def test_the_x_prefill_lookup_is_one_probe_of_its_partial_index(app):  # noqa: F811
    """privacy.x_api_account runs on every reply: it must not read all of
    an account's cost rows to find none (re-check of #691, 4). The query
    plan names the partial index, and the answer is asked once per
    session."""
    from sqlalchemy import event
    from backend.utils.privacy import x_api_account
    u = _make_user("alice")
    for _ in range(3):
        _db.session.add(APICostLog(user_id=u.id, model_id="m",
                                   request_type="conversation",
                                   cost_microdollars=1))
    _db.session.commit()
    plan = " ".join(str(row) for row in _db.session.execute(_db.text(
        "EXPLAIN QUERY PLAN SELECT id FROM api_cost_log "
        "WHERE user_id = :u AND request_type = 'x_prefill' LIMIT 1"),
        {"u": u.id}))
    assert "ix_api_cost_log_x_prefill_user" in plan

    statements = []
    engine = _db.session.get_bind()
    listener = lambda *a: statements.append(a[2])  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        assert x_api_account(u.id) is False
        assert x_api_account(u.id) is False
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert len([s for s in statements if "api_cost_log" in s]) == 1
