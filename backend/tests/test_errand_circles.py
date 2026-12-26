"""Errands (A.240) and Circles together: where other people's words would be
read for it, no errand is offered, no note is written and nothing goes out.
That is a thread shared with people, a person's own branch, which only they
read, below somebody's reply in their thread, and a session of their own that
quotes such a reply."""
import json

import pytest

from backend.models import Draft, Errand, Node, NodeReader
from backend.tests.errand_world import (  # noqa: F401
    NOTE, REPLY, User, _db, app, entry, ines, offer, play, real_app, says,
    text_of, workers)
from backend.tests.test_errand_places import client  # noqa: F401
from backend.utils import errands


@pytest.fixture
def matis(app, ines, monkeypatch):  # noqa: F811
    monkeypatch.setitem(app.config, "CIRCLES_V1", True)
    user = User(username="matis", twitter_id="t-matis", approved=True,
                plan="alpha", default_ai_usage="chat")
    _db.session.add(user)
    _db.session.commit()
    return user


def _shared(node, *readers):
    node.privacy_level, node.audience_root_id = "circles", node.id
    _db.session.add_all(
        NodeReader(node_id=node.id, user_id=r.id) for r in readers)
    _db.session.commit()
    return node


def _threads(ines, matis):  # noqa: F811
    """What Ines says in four places: (her words, whether other people's
    words are above them)."""
    alone = entry(ines, "The letter again.")
    letter = _shared(entry(ines, "The town wrote."), matis)
    his = entry(matis, "Don't sign it yet.", letter,
                privacy_level="circles", audience_root_id=letter.id)
    in_thread = entry(ines, "What if I do?", his, privacy_level="circles",
                      audience_root_id=letter.id)
    only_me = entry(ines, "I don't know whether he's right.", his)
    under_hers = entry(ines, "Nobody has answered yet.", letter)
    assert only_me.audience_root_id is None
    return [(alone, False), (in_thread, True), (only_me, True),
            (under_hers, False)]


def test_an_offer_only_where_nobody_elses_words_are(ines, matis):  # noqa: F811
    from backend.tasks.llm_completion import _auto_create_drafts
    for said, others in _threads(ines, matis):
        reply = entry(ines, REPLY, said, "claude-opus-5.6",
                      audience_root_id=said.audience_root_id)
        made = _auto_create_drafts(REPLY, reply, [said], ines.id)
        assert [r["name"] for r in made] == (
            [] if others else ["propose_errand"]), said.get_content()
        assert Draft.query.filter_by(parent_id=reply.id).count() == (
            0 if others else 1)


def test_the_note_is_refused_with_a_sentence(
        ines, matis, client, workers):  # noqa: F811
    for said, others in _threads(ines, matis):
        # An offer that is there all the same: from before, or by hand.
        node = entry(ines, REPLY, said, "claude-opus-5.6",
                     audience_root_id=said.audience_root_id,
                     tool_calls_meta=json.dumps([{
                         "name": errands.OFFER_TOOL, "status": "success",
                         "apply_status": "pending_approval"}]))
        got = client.post("/api/errands", json={"node_id": node.id})
        if others:
            assert (got.status_code, got.json["code"], got.json["error"]) == (
                409, "shared", errands.FAILURES["shared"])
        else:
            assert got.status_code < 300, got.json
    assert Errand.query.count() == len(workers.queue) == 2


def test_an_errand_ends_when_its_session_is_shared(
        ines, offer, client, workers):  # noqa: F811
    client.post("/api/errands", json={"node_id": offer.id})
    assert Errand.query.one().state == "writing"
    _shared(_db.session.get(Node, offer.id))
    workers.step()      # no request is made: nobody plays one here
    errand = Errand.query.one()
    assert (errand.state, errand.error) == ("failed", "shared")


HIS = "My brother signed one and paid for the floor."


@pytest.fixture
def his(ines, matis):  # noqa: F811
    """What Matis wrote below the letter that Ines shared with him."""
    letter = _shared(entry(ines, "The town wrote."), matis)
    return entry(matis, HIS, letter, privacy_level="circles",
                 audience_root_id=letter.id)


def _errand_from(client, ines, words):  # noqa: F811
    """"Write the note" under the reply to *words* in a session of hers."""
    node = entry(ines, REPLY, entry(ines, words), "claude-opus-5.6",
                 tool_calls_meta=json.dumps([{
                     "name": errands.OFFER_TOOL, "status": "success",
                     "apply_status": "pending_approval"}]))
    got = client.post("/api/errands", json={"node_id": node.id})
    assert got.status_code < 300, got.json


@pytest.mark.parametrize("nested", [False, True])
def test_no_note_from_a_quoted_reply(
        ines, his, client, workers, play, nested):  # noqa: F811
    quote = f"He may be right: {{quote:{his.id}}}"
    if nested:      # she quotes an entry of hers that quotes his
        quote = f"As I said: {{quote:{entry(ines, quote).id}}}"
    _errand_from(client, ines, quote)
    fake = play(*[says(NOTE)] * 3)
    workers.step()
    errand = Errand.query.one()
    assert (errand.state, errand.error) == ("failed", "shared")
    assert not fake.requests
    assert client.get(f"/api/errands/{errand.id}").json[
        "message"] == errands.FAILURES["shared"]


def test_no_note_from_a_document_that_quotes_it(
        ines, his, client, workers, play, monkeypatch):  # noqa: F811
    """The stored prompt of a session can hold what a document of hers
    quotes: it names the entries in it."""
    import backend.utils.prompt_cache as pc
    from backend.tasks import llm_completion as lc
    from backend.utils import errand_private
    monkeypatch.setattr(pc, "get_cached_render", lambda *a, **k: (
        pc.CachedRender("The prompt.", None, nodes=(his.id,))))
    prompt = entry(ines, "The prompt.")
    assert lc.system_render(prompt, ines.id)[3] == (his.id,)
    monkeypatch.setattr(Node, "has_artifact", lambda self, kind: (
        kind == "prompt" and self.id == prompt.id))
    said = entry(ines, "I don't know what I'd be signing.", prompt)
    with pytest.raises(errand_private.NoAnswer) as refused:
        errand_private._context(said, ines)
    assert refused.value.code == "shared"


def test_a_public_entry_may_be_quoted(
        ines, matis, client, workers, play):  # noqa: F811
    public = entry(matis, HIS, privacy_level="public")
    _errand_from(client, ines, f"I read this: {{quote:{public.id}}}")
    fake = play(says(NOTE))
    workers.step()
    assert Errand.query.one().state == "note"
    assert HIS in text_of(fake.requests[0])
