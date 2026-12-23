"""Other entries that seem to be about the same, after one was taken back
(A.243, SPEAKS_OF_IT_V1): which are found, for whom it stays silent, and that
nothing is sent, stored or logged.

The vectors are three numbers here: LOAN and what is near it, and OTHER."""
import logging
from datetime import datetime, timedelta

import pytest
from flask import Flask, g

from backend.extensions import db as _db
from backend.models import (
    Node, NodeEmbedding, User, UserArtifact, UserProfile)
from backend.utils import embeddings, same_matter
from backend.utils.embeddings import EMBEDDING_MODEL, pack_vector

LOAN, NEAR, NEARER, OTHER = (
    [1.0, 0.0, 0.0], [0.8, 0.6, 0.0], [0.95, 0.3, 0.0], [0.0, 0.0, 1.0])
T0 = datetime(2026, 12, 1, 8)


@pytest.fixture
def app(monkeypatch):
    from flask_login import LoginManager
    from backend.routes.nodes import nodes_bp
    from backend.routes.same_matter import same_matter_bp
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SECRET_KEY="test",
        TESTING=True, SPEAKS_OF_IT_V1=True, SPEAKS_OF_IT_LIMIT=0.7,
        DEFAULT_LLM_MODEL="gpt-5", SUPPORTED_MODELS={
            "gpt-5": {"provider": "openai", "api_model": "gpt-5"},
            "claude-opus-5.5": {"provider": "anthropic",
                                "api_model": "claude-opus-5-5"}})
    _db.init_app(app)
    LoginManager(app).user_loader(lambda i: _db.session.get(User, int(i)))
    app.register_blueprint(nodes_bp, url_prefix="/api/nodes")
    app.register_blueprint(same_matter_bp, url_prefix="/api/same-matter")

    def nothing_leaves(*a, **k):
        raise AssertionError("a text was sent")
    monkeypatch.setattr(embeddings, "embed_texts", nothing_leaves)
    monkeypatch.setattr("openai.OpenAI", nothing_leaves)
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()


def _user(name, **fields):
    user = User(username=name, twitter_id=name, approved=True,
                **{"default_ai_usage": "chat", **fields})
    _db.session.add(user)
    _db.session.flush()
    return user


@pytest.fixture
def nes(app):
    _user("gpt-5")
    user = _user("nes")
    _db.session.commit()
    return user


def _entry(user, text, vector=None, parent=None, loore=False, **fields):
    author = User.query.filter_by(username="gpt-5").one() if loore else user
    at = T0 + timedelta(hours=Node.query.count())
    node = Node(
        user_id=author.id, human_owner_id=user.id,
        node_type="llm" if loore else "user", llm_model="gpt-5" * loore or None,
        parent_id=parent.id if parent else None,
        **{"privacy_level": "private", "ai_usage": "chat", "created_at": at,
           "updated_at": at, "token_count": len(text), **fields})
    node.set_content(text)
    _db.session.add(node)
    _db.session.flush()
    if vector:
        _db.session.add(NodeEmbedding(
            node_id=node.id, user_id=user.id, model=EMBEDDING_MODEL,
            content_hash="x", vector=pack_vector(vector),
            node_updated_at=at))
    _db.session.commit()
    return node


def _client(app, user):
    g.pop("_login_user", None)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"], sess["_fresh"] = str(user.id), True
    return client


def _take_back(app, user, node, **params):
    """Delete *node* through the route; what is found then."""
    client = _client(app, user)
    deleted = client.delete(f"/api/nodes/{node.id}", query_string=params)
    assert deleted.status_code == 200
    answer = client.get(f"/api/same-matter/{node.id}")
    assert answer.status_code == 200
    return answer.get_json()


NOTHING = {"ids": [], "replies": 0, "more": False}


def test_the_nearest_stand_first_and_only_the_persons_own(app, nes):
    near = _entry(nes, "the 18,000 again", NEAR)
    nearer = _entry(nes, "dad and the loan", NEARER)
    _entry(nes, "a good perm", OTHER)
    _entry(_user("somebody"), "my own loan", LOAN)
    loan = _entry(nes, "I have not told dad about the loan", LOAN)
    assert _take_back(app, nes, loan) == {
        "ids": [nearer.id, near.id], "replies": 0, "more": False}


def test_loores_replies_are_named_apart_and_not_under_a_found_entry(app, nes):
    found = _entry(nes, "the 18,000 again", NEAR)
    _entry(nes, "You owe 18,000.", LOAN, parent=found, loore=True)
    alone = _entry(nes, "dentist", OTHER)
    reply = _entry(nes, "And the loan?", [0.75, 0.66, 0.0], parent=alone,
                   loore=True)
    loan = _entry(nes, "the loan", LOAN)
    assert _take_back(app, nes, loan) == {
        "ids": [found.id, reply.id], "replies": 1, "more": False}


def test_what_loore_no_longer_reads_is_not_named(app, nes):
    _entry(nes, "at None", LOAN, ai_usage="none")
    _entry(nes, "deleted before", LOAN, deleted_at=T0)
    _entry(nes, "a session's instructions", LOAN, prompt_key="textmode")
    edited = _entry(nes, "edited after its vector was made", LOAN)
    edited.updated_at = edited.updated_at + timedelta(minutes=1)
    other_model = _entry(nes, "of an older model", LOAN)
    other_model.embedding.model = "older"
    _db.session.commit()
    loan = _entry(nes, "the loan", LOAN)
    assert _take_back(app, nes, loan) == NOTHING


def test_what_goes_along_and_what_stands_below_does_not_count(app, nes):
    # The dialog has asked about the replies below it.
    loan = _entry(nes, "the loan", LOAN)
    reply = _entry(nes, "Does he know?", LOAN, parent=loan, loore=True)
    _entry(nes, "no", LOAN, parent=reply)
    assert _take_back(app, nes, loan) == NOTHING
    loan = _entry(nes, "the loan", LOAN)
    _entry(nes, "Does he know?", LOAN, parent=loan, loore=True)
    found = _take_back(app, nes, loan, delete_descendants="true")
    assert not {loan.id, loan.id + 1} & set(found["ids"])


def test_a_whole_thread_is_compared_by_what_the_person_wrote_in_it(app, nes):
    elsewhere = _entry(nes, "dad and the loan", NEAR)
    _entry(nes, "a good perm", OTHER)
    root = _entry(nes, "instructions", OTHER, prompt_key="textmode")
    first = _entry(nes, "the loan", LOAN, parent=root)
    # Loore's words about another matter lead nowhere.
    _entry(nes, "How was the perm?", OTHER, parent=first, loore=True)
    found = _take_back(app, nes, root, delete_descendants="true")
    assert found == {"ids": [elsewhere.id], "replies": 0, "more": False}


def test_a_reply_of_loores_that_was_chosen_itself_is_compared(app, nes):
    elsewhere = _entry(nes, "dad and the loan", NEAR)
    entry = _entry(nes, "dentist", OTHER)
    reply = _entry(nes, "And the loan?", LOAN, parent=entry, loore=True)
    assert _take_back(app, nes, reply)["ids"] == [elsewhere.id]


def test_after_ai_usage_none_with_its_replies(app, nes):
    elsewhere = _entry(nes, "dad and the loan", NEAR)
    root = _entry(nes, "a long day", OTHER)
    below = _entry(nes, "and the loan", LOAN, parent=root)
    client = _client(app, nes)
    answer = client.put(f"/api/nodes/{root.id}", json={
        "content": "a long day", "ai_usage": "none",
        "apply_to_descendants": True}).get_json()
    assert answer["ask_same_matter"] is True
    assert _db.session.get(Node, below.id).ai_usage == "none"
    assert client.get(f"/api/same-matter/{root.id}").get_json() == {
        "ids": [elsewhere.id], "replies": 0, "more": False}


def test_only_a_step_back_is_answered(app, nes):
    """No search for similar entries, and nobody else's."""
    entry = _entry(nes, "the loan", LOAN)
    client = _client(app, nes)
    assert client.get(f"/api/same-matter/{entry.id}").status_code == 404
    assert client.post(f"/api/same-matter/{entry.id}/look",
                       json={"ids": []}).status_code == 404
    assert "ask_same_matter" not in client.put(
        f"/api/nodes/{entry.id}", json={
            "content": "the loan", "ai_usage": "train"}).get_json()
    client.delete(f"/api/nodes/{entry.id}")
    stranger = _client(app, _user("somebody"))
    assert stranger.get(f"/api/same-matter/{entry.id}").status_code == 404
    assert stranger.post(f"/api/same-matter/{entry.id}/look",
                         json={"ids": []}).status_code == 404


@pytest.mark.parametrize("config, account", [
    ({"SPEAKS_OF_IT_LIMIT": None}, {}),
    ({}, {"default_ai_usage": "none"}),
    ({}, {"preferred_model": "claude-opus-5.5",
          "profile_both_providers": False,
          "profile_both_providers_answered_at": T0}),
])
def test_for_whom_it_stays_silent(app, nes, config, account):
    app.config.update(config)
    for name, value in account.items():
        assert hasattr(User, name), name
        setattr(nes, name, value)
    _db.session.commit()
    _entry(nes, "the 18,000 again", NEAR)
    loan = _entry(nes, "the loan", LOAN)
    client = _client(app, nes)
    assert "ask_same_matter" not in client.delete(
        f"/api/nodes/{loan.id}").get_json()
    assert client.get(f"/api/same-matter/{loan.id}").get_json() == NOTHING


def test_silent_for_an_entry_without_a_vector(app, nes):
    _entry(nes, "the 18,000 again", NEAR)
    assert _take_back(app, nes, _entry(nes, "just written")) == NOTHING


def test_withheld_tweets_of_a_prefill_stay_out(app, nes):
    from backend.utils.privacy import PREFILL_PROVENANCES
    _entry(nes, "a tweet about it", NEAR,
           provenance=sorted(PREFILL_PROVENANCES)[0])
    nes.prefill_consent = "no"
    _db.session.commit()
    assert _take_back(app, nes, _entry(nes, "the loan", LOAN)) == NOTHING


def test_off(app, nes):
    app.config["SPEAKS_OF_IT_V1"] = False
    _entry(nes, "the 18,000 again", NEAR)
    loan = _entry(nes, "the loan", LOAN)
    client = _client(app, nes)
    assert set(client.delete(f"/api/nodes/{loan.id}").get_json()) == {
        "scheduled", "grace_days", "orphaned_prompt_deleted",
        "deleted_pinned_ids"}
    assert client.get(f"/api/same-matter/{loan.id}").status_code == 404
    assert client.post(f"/api/same-matter/{loan.id}/look",
                       json={"ids": []}).status_code == 404


def test_more_than_the_list_holds(app, nes):
    for _ in range(same_matter.MAX_SHOWN + 1):
        _entry(nes, "the loan again", NEAR)
    found = _take_back(app, nes, _entry(nes, "the loan", LOAN))
    assert len(found["ids"]) == same_matter.MAX_SHOWN
    assert found["more"] is True


def test_the_list_looks_at_each_entry_again(app, nes):
    long = _entry(nes, "The perm took two hours. " * 12
                  + "Dad does not know about the loan yet. "
                  + "Lunch was cold. " * 20, NEAR, privacy_level="public")
    _entry(nes, "Good for you.", OTHER, parent=long, loore=True)
    gone = _entry(nes, "deleted meanwhile", NEAR)
    none = _entry(nes, "set to None meanwhile", NEAR)
    theirs = _entry(_user("somebody"), "my own loan", NEAR)
    loan = _entry(nes, "I have not told dad about the loan", LOAN)
    _take_back(app, nes, loan)
    _db.session.get(Node, gone.id).deleted_at = datetime.utcnow()
    _db.session.get(Node, none.id).ai_usage = "none"
    memory = UserArtifact(user_id=nes.id, kind="memory", title="Memory",
                          generated_by="user")
    memory.set_content("x")
    profile = UserProfile(user_id=nes.id, generated_by="user")
    profile.set_content("x")
    _db.session.add_all([memory, profile])
    _db.session.commit()
    answer = _client(app, nes).post(
        f"/api/same-matter/{loan.id}/look",
        json={"ids": [gone.id, long.id, none.id, theirs.id]}).get_json()
    assert answer["pages"] == ["memory", "profile"]
    [row] = answer["items"]
    assert "Dad does not know about the loan yet." in row.pop("passage")
    assert row == {
        "id": long.id, "by_loore": False,
        "created_at": "2026-12-01T08:00:00Z", "privacy_level": "public",
        "ai_usage": "chat", "cut_before": True, "cut_after": True,
        "has_replies": True, "others_reply": False}


@pytest.mark.parametrize("body", [
    None, [], {}, {"ids": "1"}, {"ids": ["1"]}, {"ids": [True]},
    {"ids": list(range(same_matter.MAX_SHOWN + 1))}])
def test_ids_that_are_none(app, nes, body):
    loan = _entry(nes, "the loan", LOAN)
    _take_back(app, nes, loan)
    assert _client(app, nes).post(
        f"/api/same-matter/{loan.id}/look", json=body).status_code == 400


def test_nothing_is_stored_and_nothing_logged(app, nes, caplog):
    near = _entry(nes, "the 18,000 again", NEAR)
    loan = _entry(nes, "I have not told dad about the loan", LOAN)

    def rows():
        return {t.name: _db.session.execute(t.select()).fetchall()
                for t in _db.metadata.sorted_tables}
    client = _client(app, nes)
    client.delete(f"/api/nodes/{loan.id}")
    before = rows()
    with caplog.at_level(logging.DEBUG):
        client.get(f"/api/same-matter/{loan.id}")
        client.post(f"/api/same-matter/{loan.id}/look",
                    json={"ids": [near.id]})
    assert rows() == before
    assert not [r for r in caplog.records if r.name.startswith("backend")]
    assert "loan" not in caplog.text and "18,000" not in caplog.text


def test_passages():
    passage = same_matter.passage
    assert passage("  Short. ", ["loan"]) == ("Short.", False, False)
    long = ["The perm was fine.", "She was happy with the colour."] * 8
    # Nothing shared: the beginning.
    text, before, after = passage(" ".join(long), ["Kredit"])
    assert text.startswith("The perm") and (before, after) == (False, True)
    assert len(text) <= same_matter.PASSAGE_CHARS
    # Another form of the word, and a word all sentences have counts little.
    text, before, after = passage(
        " ".join([*long, "Two loans now."]), ["the perm and the loan"])
    assert text.endswith("Two loans now.") and (before, after) == (True, False)
    # Without the formatting; lines stay lines.
    assert passage("# Loan\n\n- **18,000**\n{quote:12}\n[dad](/node/3)", [])[0] \
        == "Loan\n18,000\ndad"
    # One sentence without an end.
    text, before, after = passage("word " * 200, [])
    assert len(text) <= same_matter.PASSAGE_CHARS and after and not before
