"""What goes when an entry goes for good (A.240, docs/ERRANDS.md): the
errand's row holds the note, what was left out of it, the questions and
answers, the conversation with the provider and the result, and none of it
may outlive the entry it belongs to."""
from datetime import datetime, timedelta

import pytest

from backend.tests.test_sign_in_links import (  # noqa: F401
    real_app, _db, User)
from backend.models import Errand, Node

LONG_AGO = datetime.utcnow() - timedelta(days=31)
TEXTS = {
    "note": {"questions": [{"q": "Q-SECRET", "a": "A-SECRET"}],
             "text": "NOTE-SECRET", "left_out": ["LEFT-SECRET"]},
    "trail": [{"words": "TRAIL-SECRET"}],
    "work": {"turns": [{"by": "us", "text": "WORK-SECRET"}]},
    "result": {"answer": "RESULT-SECRET"},
}


@pytest.fixture
def thread(real_app, monkeypatch, tmp_path):  # noqa: F811
    """An entry, the reply in which an errand was agreed (*said*), what it
    brought back and Loore's words about it."""
    monkeypatch.setenv("AUDIO_STORAGE_PATH", str(tmp_path / "audio"))
    with real_app.app_context():
        ines = User(username="ines", email="ines@example.org")
        model = User(username="m", twitter_id="llm-m")
        _db.session.add_all([ines, model])
        _db.session.flush()

        def entry(parent, by=model, **kw):
            node = Node(user_id=by.id, human_owner_id=ines.id,
                        parent_id=parent and parent.id, content="words",
                        node_type="user" if by is ines else "llm", **kw)
            _db.session.add(node)
            _db.session.flush()
            return node
        root = entry(None, ines)
        said = entry(root)
        result = entry(said)
        meaning = entry(result)
        errand = Errand(user_id=ines.id, node_id=said.id,
                        offer_node_id=said.id, state="back",
                        result_node_id=result.id, meaning_node_id=meaning.id)
        for column, value in TEXTS.items():
            setattr(errand, column, Errand.seal(value))
        _db.session.add(errand)
        _db.session.commit()
        yield {"root": root.id, "said": said.id, "result": result.id,
               "meaning": meaning.id, "errand": errand.id, "entry": entry}


def delete(*ids):
    Node.query.filter(Node.id.in_(ids)).update({"deleted_at": LONG_AGO})
    _db.session.commit()


def clean_up():
    from backend.tasks.node_cleanup import finalize_deleted_nodes
    assert finalize_deleted_nodes()["errors"] == 0
    _db.session.expire_all()


def texts_left():
    """Every text of every errand in the database, decrypted."""
    return repr([[e.read(c) for c in TEXTS] for e in Errand.query])


def test_an_errand_stays_while_its_entries_do(thread):
    clean_up()
    for word in ("Q-", "A-", "NOTE-", "LEFT-", "TRAIL-", "WORK-", "RESULT-"):
        assert word + "SECRET" in texts_left()


def test_the_whole_thread_removed(thread):
    delete(*(thread[k] for k in ("root", "said", "result", "meaning")))
    clean_up()
    assert Errand.query.count() == 0


def test_the_entry_of_the_yes_wiped_while_replies_live_below(thread):
    delete(thread["said"])
    clean_up()
    # A tombstone: the row stays for what hangs below it.
    assert _db.session.get(Node, thread["said"]).content is None
    assert Errand.query.count() == 0


def test_the_entry_of_the_yes_deleted_with_nothing_below(thread):
    delete(thread["meaning"])
    clean_up()
    delete(thread["result"])
    clean_up()
    delete(thread["said"])
    clean_up()
    assert _db.session.get(Node, thread["said"]) is None
    assert Errand.query.count() == 0


@pytest.mark.parametrize("with_meaning", [True, False])
def test_what_came_back_goes_with_its_entry(thread, with_meaning):
    """Wiped (Loore's words live below it) or removed with them: the note
    stays with the entry it was agreed in."""
    delete(thread["result"], *([thread["meaning"]] if with_meaning else []))
    clean_up()
    clean_up()
    errand = _db.session.get(Errand, thread["errand"])
    assert errand.result_node_id is None
    assert (errand.result, errand.trail, errand.work) == (None, None, None)
    assert errand.read("note")["text"] == "NOTE-SECRET"
    assert (errand.meaning_node_id is None) == with_meaning


def test_a_repeat_agreed_elsewhere_forgets_the_first(thread):
    other = thread["entry"](_db.session.get(Node, thread["root"]))
    again = Errand(user_id=User.query.filter_by(username="ines").one().id,
                   node_id=other.id, again_of=thread["errand"])
    _db.session.add(again)
    _db.session.commit()
    delete(thread["said"])
    clean_up()
    assert Errand.query.one().again_of is None


def test_an_errand_hidden_by_a_waiting_deletion_goes_too(thread):
    """The entry was deleted long before the account's content was: it
    doesn't wait for the purge."""
    from backend.models import UserDataPurge, UserDataPurgeHidden
    ines = User.query.filter_by(username="ines").one()
    job = UserDataPurge(user_id=ines.id, scope="hidden", source="self",
                        scheduled_for=datetime.utcnow() + timedelta(days=9))
    _db.session.add(job)
    _db.session.flush()
    _db.session.add(UserDataPurgeHidden(job_id=job.id, kind="errand",
                                        row_id=thread["errand"]))
    delete(thread["said"])
    clean_up()
    from backend.utils.hidden_rows import including_hidden_rows
    with including_hidden_rows():
        assert Errand.query.count() == 0


def test_the_database_deletes_the_row_if_no_code_does(thread):
    """A row of ``node`` deleted some other way takes the errand with it
    (sqlite: with foreign keys switched on, as Postgres has them)."""
    table = Errand.__table__
    rules = {c.name: fk.ondelete for c in table.columns
             for fk in c.foreign_keys if fk.column.table.name == "node"}
    assert rules == {"node_id": "CASCADE", "offer_node_id": "SET NULL",
                     "result_node_id": "SET NULL",
                     "meaning_node_id": "SET NULL"}
