"""The thread of the question Loore asks a person without an invitation
first does not make a later Yes to filling the account fail (A.202,
point 5).

That thread is a root of the person's own with no provenance, and their
answer an entry of theirs, so the bundle load's own-writing rule
(prefill_bundle_load.own_writing_reason) counted them and refused a Yes
given after the person answered ("own_writing"), without a word to them.
Reuses test_prefill_bundles.py's servers and helpers.
"""
from backend.tests.test_prefill_bundles import (  # noqa: F401
    Node, PrefillBundleLoad, _bundle, _login, _run_until_done, _x_user,
    _yes, db, pbl, world)
from backend.models import SignupReflection


def answer_the_first_question(user, text="A long road brought me here."):
    """The question, answered in text: Loore's thread (its prompt node and
    the question, utils/signup_reflection) and the person's answer."""
    from backend.utils import signup_reflection as sr
    root, _ = sr.open_reflection(user, "text")
    record = SignupReflection.query.filter_by(user_id=user.id).one()
    answer = Node(user_id=user.id, human_owner_id=user.id,
                  parent_id=record.reflection_question_node_id,
                  node_type="user", privacy_level="private", ai_usage="chat")
    answer.set_content(text)
    db.session.add(answer)
    db.session.commit()
    return root.id, answer.id


def test_answering_the_first_question_does_not_refuse_a_later_yes(world, monkeypatch):
    _bundle(world, monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user = _x_user(approved=True)
        user_id = user.id
        answer_the_first_question(user)
        assert pbl.own_writing_reason(user_id) is None
        client = prod.test_client()
        _login(client, user_id)
        assert _yes(client).status_code == 200
        assert _run_until_done(world.dispatched[-1]) == "done"
        assert PrefillBundleLoad.query.one().status == "done"
        assert Node.query.filter_by(human_owner_id=user_id,
                                    provenance="prefill_ca").count() == 7
        # The answer stays where it was.
        record = SignupReflection.query.filter_by(user_id=user_id).one()
        assert Node.query.filter_by(
            parent_id=record.reflection_question_node_id).count() == 1
