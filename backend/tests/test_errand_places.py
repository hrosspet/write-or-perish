"""Everything that must know about an errand besides itself (A.240): the
prompt that may offer one, the reply that does, the spoken yes, speech, the
approval of writes, the profile, the person's download, and the routes."""
import json
from datetime import datetime

import pytest
from flask import g

from backend.models import Draft, Errand, Node
from backend.tests.errand_world import (  # noqa: F401
    ENOUGH, LAW, MEANING, NOTE, OFFER, REPLY, RESULT, RULE, SENT, User, _db,
    app, entry, ines, offer, pages, play, real_app, row, says, text_of,
    workers)
from backend.utils import errand_text as et
from backend.utils import errands


@pytest.fixture
def client(app, ines):  # noqa: F811
    return signed_in(app, ines)


def signed_in(app, user):  # noqa: F811
    client = app.test_client()
    with client.session_transaction() as s:
        s["_user_id"], s["_fresh"] = str(user.id), True
    return client


def meta(node, name="propose_errand"):
    from backend.utils.tool_meta import get_tool_meta_entry
    return get_tool_meta_entry(
        _db.session.get(Node, node.id, populate_existing=True), name)


@pytest.fixture
def back(ines, offer):  # noqa: F811
    """An errand that is back: (errand, the result's entry, Loore's)."""
    result = {**et.read_result(json.dumps(RESULT))}
    errand = Errand(user_id=ines.id, node_id=offer.id, offer_node_id=offer.id,
                    state="away", step="meaning", model_id="claude-opus-5.6",
                    sent_at=datetime.utcnow())
    errand.note = Errand.seal({
        "text": SENT, "sent": SENT, "hers": "Whether you sign.",
        "left_out": ["the name of your town"],
        "questions": [{"q": "A club?", "a": "No"}]})
    errand.trail = Errand.seal([{
        "kind": "search", "line": "The rule itself",
        "words": "liability volunteers", "url": ""}])
    errand.result = Errand.seal(result)
    _db.session.add(errand)
    _db.session.commit()
    first = errands.entry_for(errand, et.result_entry(result),
                              errands.RESULT_ENTRY)
    errands.place(errand.id, first, errands.RESULT_ENTRY)
    errand.result_node_id = first.id
    _db.session.commit()
    second = errands.entry_for(errand, MEANING, errands.MEANING_ENTRY)
    errands.place(errand.id, second, errands.MEANING_ENTRY)
    errand.meaning_node_id = second.id
    errands.finish(errand, "back")
    return errand, first, second


# ── The offer ───────────────────────────────────────────────────────────

def test_only_who_has_errands_is_offered_one(app, ines, monkeypatch):  # noqa
    from backend.tasks import llm_completion as lc
    from backend.utils.external_guidance import render_external_guidance
    rule = et.prompt("offer")
    assert rule in render_external_guidance(app.config, ines.id)
    with_them = lc._render_variant(ines.id)
    assert "apply_errand" in [
        t["name"] for t in lc.gated_voice_tools(app.config)]
    for name, value in (("ERRANDS_FOR_ALL", False), ("ERRANDS_V1", False)):
        with monkeypatch.context() as m:
            m.setitem(app.config, name, value)
            assert rule not in render_external_guidance(app.config, ines.id)
            # A cached prompt with the rule is not used any more.
            assert lc._render_variant(ines.id) != with_them
    monkeypatch.setitem(app.config, "ERRANDS_V1", False)
    assert "apply_errand" not in [
        t["name"] for t in lc.gated_voice_tools(app.config)]
    ines.default_ai_usage = "none"
    assert not errands.offered_to(ines)


@pytest.mark.parametrize("text, line", [
    (REPLY, OFFER), ("x\n\n## errand \n" + OFFER + "\n", OFFER),
    ("### Errand\n\n### Note\nx", ""), ("### Errands I ran\nx", ""),
    ("An errand", ""), ("", ""), (None, ""),
])
def test_an_offer_is_the_line_under_its_heading(text, line):
    assert errands.offer_in(text) == line


def test_a_reply_with_an_offer_gets_its_card(app, ines, offer,  # noqa: F811
                                             monkeypatch):
    from backend.tasks.llm_completion import _auto_create_drafts
    said = entry(ines, "Do it for the letter, please.", offer)
    reply = entry(ines, REPLY, said, "claude-opus-5.6")
    chain = [offer, said]
    made = _auto_create_drafts(REPLY, reply, chain, ines.id)
    assert [m["name"] for m in made] == ["propose_errand"]
    # The older offer waits no longer.
    assert meta(offer)["apply_status"] == "superseded"
    assert [d.parent_id for d in Draft.query.all()] == [reply.id]
    assert _auto_create_drafts(REPLY, reply, chain, ines.id) == []
    monkeypatch.setitem(app.config, "ERRANDS_V1", False)
    other = entry(ines, REPLY, said, "claude-opus-5.6")
    assert _auto_create_drafts(REPLY, other, chain, ines.id) == []


def test_a_spoken_yes_writes_the_note_and_sends_nothing(
        app, ines, offer, workers, monkeypatch):  # noqa: F811
    from backend.tasks.llm_completion import (
        _action_result_text, _execute_tool_calls)
    said = entry(ines, "Yes, do that.", offer)
    reply = entry(ines, "(on it)", said, "claude-opus-5.6")
    last = entry(ines, "The note is waiting.", reply, "claude-opus-5.6")
    reply.continuation_node_id = last.id
    _db.session.commit()
    chain = [offer, said]
    call = [{"id": "t1", "name": "apply_errand", "input": {}}]
    results = _execute_tool_calls(call, reply, chain, ines.id)
    errand = Errand.query.one()
    assert results[0]["status"] == "success", results
    assert results[0]["errand_id"] == errand.id
    assert (errand.state, errand.offer_node_id, errand.node_id) == (
        "writing", offer.id, reply.id)
    assert "Nothing has gone out" in _action_result_text(results[0])
    assert meta(offer)["errand_id"] == errand.id
    # What comes back goes under the last step of that turn.
    assert errands._under(errand, errands.RESULT_ENTRY) == last.id
    # There is nothing left to say yes to.
    again = _execute_tool_calls(call, reply, chain, ines.id)
    assert again[0]["status"] == "error"
    assert Errand.query.count() == 1


# ── Speech ──────────────────────────────────────────────────────────────

def test_the_offer_is_spoken_without_its_heading(offer):  # noqa: F811
    from backend.tasks.tts import _node_spoken_text
    from backend.utils.tts_stream_text import SpokenTextProjector
    spoken = "The form has been lying there since the second.\n\n" + OFFER
    assert _node_spoken_text(REPLY, offer.tool_calls_meta) == spoken
    speaker = SpokenTextProjector()
    events = [e for part in (REPLY[i:i + 7] for i in range(
        0, len(REPLY), 7)) for e in speaker.feed(part)] + speaker.close()
    assert "".join(t for kind, t in events if kind == "text").split() == (
        spoken.split())


def test_the_result_is_spoken_as_words(back):
    from backend.tasks.tts import _node_spoken_text
    _errand, first, _second = back
    said = _node_spoken_text(first.get_content(), first.tool_calls_meta)
    assert RULE in said and "Dear Ms [name]," in said
    assert "\\" not in said and "https:" not in said


# ── Outside text ────────────────────────────────────────────────────────

def test_writes_wait_for_approval_below_an_errand(ines, offer, back):  # noqa
    from backend.utils.foreign_text import history_by_others
    _errand, first, second = back
    root = _db.session.get(Node, offer.parent_id)
    assert history_by_others([root, offer], ines.id) == set()
    assert history_by_others([root, offer, first], ines.id) == {"errand"}
    assert history_by_others([second], ines.id) == {"errand"}
    quote = entry(ines, f"Look: {{quote:{first.id}}}")
    assert history_by_others([quote], ines.id) == {"errand"}


def test_the_profile_gets_loores_words_and_not_the_pages(
        ines, offer, back):  # noqa: F811
    from backend.routes.export_data import (
        build_user_export_content, iter_user_export)
    _errand, first, _second = back
    for budget in (None, 50_000):
        text = build_user_export_content(
            ines, max_tokens=budget, filter_ai_usage=True)
        text = text["content"] if isinstance(text, dict) else text
        assert RULE not in text and RESULT["answer"] not in text
        assert errands.RESULT_LINE in text and MEANING in text
    # The person's own download has everything.
    own = "".join(iter_user_export(ines))
    assert RULE in own and errands.RESULT_LINE not in own
    part = own[own.index("# Errands"):]
    for words in (SENT, "the name of your town", "Whether you sign.",
                  "A club?", "You answered: No", "The rule itself",
                  "**State:** back"):
        assert words in part, words
    assert own.endswith("*End of Export*")


def test_another_persons_download_has_no_errands(app, back):  # noqa: F811
    from backend.routes.export_data import iter_user_export
    bob = User.query.filter_by(username="bob").one()
    assert "# Errands" not in "".join(iter_user_export(bob))


# ── The routes ──────────────────────────────────────────────────────────

def test_the_way_over_the_routes(app, ines, offer, client, workers,  # noqa
                                 pages, play):  # noqa: F811
    fake = play(says(NOTE), ENOUGH, says(RESULT), says(MEANING))
    made = client.post("/api/errands", json={"node_id": offer.id})
    assert made.status_code == 201
    at = f"/api/errands/{made.json['id']}"
    workers.run()
    note = client.get(at).json
    assert note["state"] == "note" and note["text"] == SENT
    changed = client.put(at, json={"text": SENT + "!", "hers": ""}).json
    assert changed["text"] == SENT + "!" and changed["hers"] == ""
    # Exactly what is sent goes, also when the saved text is another one.
    mine = "Only this: what does one person sign for?"
    assert client.post(at + "/send", json={"text": "  "}).status_code == 400
    assert client.post(at + "/send", json={"text": mine}).json[
        "state"] == "away"
    assert client.post(at + "/send", json={"text": mine}).status_code == 409
    assert client.delete(at).status_code == 409
    workers.run()
    assert fake.requests[1]["body"]["messages"][0]["content"][0][
        "text"] == mine
    from backend.models import UserNotification
    assert UserNotification.query.one().status == "unread"
    done = client.get(at).json
    # They have it before them: no window tells them of it any more.
    assert UserNotification.query.one().status == "read"
    assert done["state"] == "back" and done["sent"] == mine
    assert done["result"]["findings"][0]["found"] == "there"
    assert done["result"]["findings"][0]["host"] == "law.example"
    assert client.post(at + "/fine").json["fine"]
    new = client.post(at + "/again", json={"missing": "And minors?"})
    assert new.status_code == 201 and new.json["again_of"] == done["id"]
    assert client.delete(f"/api/errands/{new.json['id']}").status_code == 200
    assert client.get(at).json["next_id"] is None


def test_put_aside(ines, offer, client):  # noqa: F811
    assert client.post("/api/errands/aside",
                       json={"node_id": offer.id}).status_code == 200
    assert meta(offer)["apply_status"] == "dismissed"
    assert not Draft.query.count()


def test_nobody_else_and_nobody_while_it_is_off(
        app, ines, offer, back, client, monkeypatch):  # noqa: F811
    errand = back[0]
    ways = [("get", ""), ("put", ""), ("delete", ""), ("post", "/retry"),
            ("post", "/answers"), ("post", "/send"), ("post", "/stop"),
            ("post", "/again"), ("post", "/fine")]
    bob = signed_in(app, User.query.filter_by(username="bob").one())
    bob_user = User.query.filter_by(username="bob").one()
    bob_user.approved, bob_user.plan = True, "alpha"
    bob_user.accepted_terms_at = datetime.utcnow()
    admin = User.query.filter_by(username="root").one()
    admin.accepted_terms_at = datetime.utcnow()
    _db.session.commit()

    def answers(who):
        g.pop("_login_user", None)      # kept between clients in a test
        out = {getattr(who, how)(
            f"/api/errands/{errand.id}{path}", json={}).status_code
            for how, path in ways}
        return out | {who.post(f"/api/errands{path}", json={
            "node_id": offer.id}).status_code for path in ("", "/aside")}
    assert answers(bob) == {404}
    assert answers(signed_in(app, admin)) == {404}
    with app.test_client() as nobody:
        assert answers(nobody) == {401}
    monkeypatch.setitem(app.config, "ERRANDS_FOR_ALL", False)
    assert answers(client) == {404}
    monkeypatch.setitem(app.config, "ERRANDS_USER_IDS", {ines.id})
    assert client.get(f"/api/errands/{errand.id}").status_code == 200
    monkeypatch.setitem(app.config, "ERRANDS_V1", False)
    assert answers(client) == {404}
    assert row(errand) is not None


@pytest.mark.parametrize("off", ["for them", "for all"])
def test_what_is_left_while_it_is_off(
        app, ines, offer, back, client, monkeypatch, off):  # noqa: F811
    from backend.models import UserNotification
    from backend.routes.terms import CURRENT_TERMS_VERSION
    errand, first = back[:2]
    ines.accepted_terms_version = CURRENT_TERMS_VERSION
    yes = entry(ines, "I'm writing the note.", offer, "claude-opus-5.6",
                tool_calls_meta=json.dumps([
                    {"name": "apply_errand", "status": "success",
                     "errand_id": errand.id}]))
    # Beside the notice of the one that is back: one without a result.
    _db.session.add(UserNotification(
        user_id=ines.id, type="errand", link=f"/errands/{errand.id}",
        title="Your errand ended without a result"))
    _db.session.commit()

    def names(node):
        got = client.get(f"/api/nodes/{node.id}").json
        return got["content"], [
            {k: m[k] for k in ("name", "errand_id") if k in m}
            for m in got.get("tool_calls_meta") or []]

    def links():
        return {n["link"] for n in client.get(
            "/api/updates").json["notifications"]}
    said = [{"name": "apply_errand", "errand_id": errand.id}]
    came = [{"name": "_errand", "errand_id": errand.id}]
    assert names(offer)[1][0]["name"] == "propose_errand"
    assert names(yes)[1] == said and names(first)[1] == came
    assert links() == {f"/node/{first.id}", f"/errands/{errand.id}"}
    stored = offer.tool_calls_meta
    monkeypatch.setitem(app.config, *(
        ("ERRANDS_V1", False) if off == "for all"
        else ("ERRANDS_FOR_ALL", False)))
    # The offer is plain text, for every app; nothing leads to a page that
    # isn't there; what came back is read in the session.
    assert names(offer) == (REPLY, [])
    assert names(yes)[1] == [{"name": "apply_errand"}]
    assert names(first)[1] == came and names(first)[0]
    assert links() == {f"/node/{first.id}", None}
    # On again, everything is as it was.
    assert offer.tool_calls_meta == stored
    monkeypatch.setitem(app.config, "ERRANDS_V1", True)
    monkeypatch.setitem(app.config, "ERRANDS_FOR_ALL", True)
    assert names(offer)[1][0]["name"] == "propose_errand"


def test_a_refusal_is_said_in_words(ines, offer, client):  # noqa: F811
    ines.default_ai_usage = "none"
    _db.session.commit()
    answer = client.post("/api/errands", json={"node_id": offer.id})
    assert answer.status_code == 409 and answer.json["code"] == "ai_off"
    assert answer.json["error"].startswith("Your account is set to No AI")
    assert not Errand.query.count()
