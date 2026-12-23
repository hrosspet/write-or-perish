"""Introductions (INTRODUCTIONS_V1) on Postgres: somebody asks to be left
out while something about them is being written, changes a setting while a
result is stored, or answers while the other person acts.

Two requests really run at once, in two threads, each pausing where the
other could get in between. sqlite runs one at a time and ignores SELECT
... FOR UPDATE, so this runs only against a throwaway Postgres database
named by LOORE_TEST_POSTGRES_URL (it creates and drops every table in
it); skipped otherwise, as test_invites_postgres.py. The people and their
posts are made up.
"""
import os
import threading
import time

import pytest

PG_URL = os.environ.get("LOORE_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not PG_URL, reason="needs LOORE_TEST_POSTGRES_URL (a throwaway database)")

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("ENCRYPTION_DISABLED", "true")

from flask_login import AnonymousUserMixin  # noqa: E402

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    ExternalItem, Introduction, IntroductionSearch, PublicPerson, User,
)
from backend.tests import test_payments as tp  # noqa: E402
from backend.tests.test_introductions import _publish  # noqa: E402
from backend.utils import intention_matching as matching  # noqa: E402
from backend.utils import introduction_jobs as jobs  # noqa: E402
from backend.utils import introduction_notes as notes  # noqa: E402
from backend.utils import introduction_requests as requests  # noqa: E402
from backend.utils import introductions as pipeline  # noqa: E402
from backend.utils import public_people as pool  # noqa: E402

PAUSE = 0.8
TEXTS = [getattr(Introduction, name) for name in (
    "content", "message", "message_state", "page", "page_token",
    "page_made_at", "note", "answer_note")]


@pytest.fixture
def pg_app():
    app = tp._make_app(db_uri=PG_URL)
    with app.app_context():
        _db.drop_all()
        _db.create_all()
    yield app
    with app.app_context():
        _db.session.remove()
        _db.drop_all()


def _import(facts=4):
    return pool.import_rows([{
        "account_id": "1001", "handle": "someone1001",
        "display_name": "Someone", "facts": [
            {"kind": "making", "text": f"fact {n}", "tweet_id": f"1001{n}",
             "date": f"2026-05-0{n}", "quote": f"post {n}"}
            for n in range(1, facts + 1)]}])


def _shown_to(*users):
    """One person, shown to each of *users*, who wrote to them."""
    _import()
    person = PublicPerson.query.one()
    ids = []
    for user in users:
        _db.session.add(user)
        _db.session.flush()
        search = IntroductionSearch(user_id=user.id, state="done")
        _db.session.add(search)
        _db.session.flush()
        row = Introduction(user_id=user.id, search_id=search.id,
                           public_person_id=person.id, own_share_id=0,
                           state="written")
        row.set_json("content", {
            **{k: k for k in pipeline.TEXT_FIELDS}, "guess": "a guess",
            "posts": [{"tweet_id": "10011", "text": "post 1",
                       "date": "2026-05-01"}]})
        _db.session.add(row)
        _db.session.flush()
        ids.append((user.id, row.id))
    _db.session.commit()
    return ids


def _make_page(user_id, introduction_id):
    return jobs.make_page(_db.session.get(User, user_id), introduction_id,
                          "Dear you", "Your hall").page_token


def _leave(token):
    return jobs.answer_page(token, "leave_out", None,
                            AnonymousUserMixin()).state


def _run(app, *work):
    """Start each of (delay, function) after its delay, at the same time."""
    out = {}

    def run(name, delay, fn):
        time.sleep(delay)
        with app.app_context():
            try:
                out[name] = fn()
            except Exception as e:  # noqa: BLE001 - what the test looks at
                out[name] = e
            finally:
                _db.session.remove()
    threads = [threading.Thread(target=run, args=(n, *w))
               for n, w in enumerate(work)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return [out.get(n) for n in range(len(work))]


@pytest.mark.parametrize("x_id", [None, "77"])
def test_leaving_while_another_user_saves_a_page(pg_app, monkeypatch, x_id):
    """Bea's request looks the posts up when the person answers on Ann's
    page. Nothing of Bea's may stay, her new link included, and neither
    request may end in a deadlock. (With an X account Bea's row is written
    once, without one twice, which also locks the person's row.)"""
    with pg_app.app_context():
        ann, bea = _shown_to(
            User(username="ann", approved=True),
            User(username="bea", approved=True, twitter_id=x_id,
                 twitter_handle="bea_x" if x_id else None))
        token = _make_page(*ann)
        _db.session.remove()

    def slow(tweet_ids):
        time.sleep(PAUSE)
        return set(tweet_ids), "export-2"
    monkeypatch.setattr(pool, "posts_held", slow)
    monkeypatch.setattr(pool, "current_export_id", lambda: "export-2")
    made, left = _run(pg_app, (0, lambda: _make_page(*bea)),
                      (PAUSE / 2, lambda: _leave(token)))
    assert left == "left_out", repr(left)
    assert isinstance(made, str), repr(made)
    with pg_app.app_context():
        assert _db.session.query(*TEXTS).filter(
            Introduction.id == bea[1]).one() == (None,) * len(TEXTS)
        assert jobs.page_by_token(made) is None
        assert jobs.answer_page(made, "yes", None,
                                AnonymousUserMixin()) is None
        assert [i["state"] for i in jobs.overview(
            _db.session.get(User, bea[0]))["introductions"]] == ["left_out"]


def test_leaving_while_a_new_build_is_imported(pg_app, monkeypatch):
    """The import has read the person's row and not yet written it."""
    with pg_app.app_context():
        ann, = _shown_to(User(username="ann", approved=True))
        token = _make_page(*ann)
        _db.session.remove()
    valid = pool._valid_fact

    def slow(fact):
        time.sleep(PAUSE / 5)   # for each of the five
        return valid(fact)
    monkeypatch.setattr(pool, "_valid_fact", slow)
    imported, left = _run(pg_app, (0, lambda: _import(facts=5)),
                          (PAUSE / 2, lambda: _leave(token)))
    assert left == "left_out", repr(left)
    assert imported["updated"] == 1
    with pg_app.app_context():
        person = PublicPerson.query.one()
        assert person.excluded_at and person.facts is None
        assert person.display_name is None


MODEL = "claude-opus-5.5"


def _two(pg_app):
    """Ann and Ben, who take part and have published one intention each,
    and a search of Ann's that is about to be stored: (ids of the two, of
    the search, what the job holds)."""
    pg_app.config.update(
        INTRODUCTIONS_V1=True, INTRODUCTIONS_FOR_ALL=True, SHARE_V1=True,
        ANTHROPIC_API_KEY="test-key", ANTHROPIC_API_KEY_CHAT=None)
    users = [User(**{"username": name, "approved": True, "plan": "alpha",
                     "default_ai_usage": "chat", "preferred_model": MODEL,
                     "public_sharing_enabled": True,
                     "intention_matching_enabled": True})
             for name in ("ann", "ben")]
    _db.session.add_all(users)
    _db.session.flush()
    for user in users:
        _publish(user, f"What {user.username} wants")
    search = IntroductionSearch(user_id=users[0].id, state="choosing")
    _db.session.add(search)
    _db.session.commit()
    said = [matching.own(u)[0].said() for u in users]
    held = ([said[0]], [{"user_id": users[1].id, "said": [said[1]],
                         "intentions": [said[1].text]}])
    return [u.id for u in users], search.id, held


PICK = {"person": 0, "own": 1, "items": [1],
        **{k: k for k in pipeline.TEXT_FIELDS},
        "their_side": {k: k for k in pipeline.TEXT_FIELDS}}


def _storing(user_id, search_id, held):
    class Calls:
        @staticmethod
        def allowed_to_store(others=()):
            jobs.lock_accounts([user_id, *others])
            jobs._still_allowed(user_id, True, MODEL)
    jobs._store(search_id, *held, [PICK], Calls)


@pytest.mark.parametrize("who", [0, 1])
def test_ai_usage_set_to_none_while_a_result_is_stored(
        pg_app, monkeypatch, who):
    """The settings of both people are looked at under a lock on their
    accounts: the change waits for the result, so nothing is stored after
    it. (One that is saved before the look: test_intention_matching.py.)"""
    with pg_app.app_context():
        ids, search_id, held = _two(pg_app)
        _db.session.remove()
    met = matching.met_already

    def slow(user_id):
        time.sleep(PAUSE)
        return met(user_id)
    monkeypatch.setattr(matching, "met_already", slow)

    def none():
        user = _db.session.get(User, ids[who])
        user.default_ai_usage = "none"
        _db.session.commit()
        return _db.session.get(IntroductionSearch, search_id).state
    stored, seen = _run(
        pg_app, (0, lambda: _storing(ids[0], search_id, held)),
        (PAUSE / 2, none))
    assert stored is None, repr(stored)
    assert seen == "done", repr(seen)
    with pg_app.app_context():
        # Stored, and from now on not shown.
        row = Introduction.query.one()
        assert row.other_user_id == ids[1]
        assert matching.shown([row]) == []


def _introduced(ids, search_id):
    """An introduction of each to the other."""
    rows = []
    for me, them in (ids, ids[::-1]):
        users = [_db.session.get(User, i) for i in (me, them)]
        said = [matching.own(u)[0].said() for u in users]
        row = Introduction(
            user_id=me, other_user_id=them, search_id=search_id,
            own_share_id=said[0].share_id, other_share_id=said[1].share_id)
        row.set_json("content", {
            **{k: k for k in pipeline.TEXT_FIELDS},
            "their_side": PICK["their_side"],
            "rests_on": {"own": jobs._digests(said[:1]),
                         "other": jobs._digests(said[1:])}})
        _db.session.add(row)
        requests.save_card(users[0], {
            "name": "", "about": "", "contact": f"{users[0].username} at 1"})
        rows.append(row)
    _db.session.commit()
    return [r.id for r in rows]


def _asks(name, other_id, search_id):
    """One more person, who asks for *other_id*: (their id, the
    introduction's)."""
    user = User(username=name, approved=True, plan="alpha",
                default_ai_usage="chat", preferred_model=MODEL,
                public_sharing_enabled=True, intention_matching_enabled=True)
    _db.session.add(user)
    _db.session.commit()
    _publish(user, f"What {name} wants")
    row, _ = _introduced((user.id, other_id), search_id)
    requests.ask(user, row)
    return user.id, row


def test_two_people_ask_for_each_other_at_once(pg_app, monkeypatch):
    """One of them has asked, the other is told so; never both, and never
    a deadlock."""
    with pg_app.app_context():
        ids, search_id, _ = _two(pg_app)
        rows = _introduced(ids, search_id)
        _db.session.remove()
    notify = requests._notify

    def slow(*args):
        time.sleep(PAUSE)
        notify(*args)
    monkeypatch.setattr(requests, "_notify", slow)

    def ask(n):
        return requests.ask(_db.session.get(User, ids[n]), rows[n]).state
    first, second = _run(pg_app, (0, lambda: ask(0)),
                         (PAUSE / 2, lambda: ask(1)))
    assert first == "asked", repr(first)
    assert getattr(second, "code", None) == "asked_you", repr(second)


def test_taken_back_while_the_other_says_yes(pg_app, monkeypatch):
    """Whichever comes first holds: a yes that was given is not taken
    back."""
    with pg_app.app_context():
        ids, search_id, _ = _two(pg_app)
        rows = _introduced(ids, search_id)
        requests.ask(_db.session.get(User, ids[0]), rows[0])
        _db.session.remove()
    notify = requests._notify

    def slow(*args):
        time.sleep(PAUSE)
        notify(*args)
    monkeypatch.setattr(requests, "_notify", slow)
    said, taken = _run(
        pg_app,
        (0, lambda: requests.answer(_db.session.get(User, ids[1]), rows[0],
                                    "yes")["state"]),
        (PAUSE / 2, lambda: requests.withdraw(
            _db.session.get(User, ids[0]), rows[0])))
    assert said == "met", repr(said)
    assert getattr(taken, "code", None) == "not_asked", repr(taken)
    with pg_app.app_context():
        assert requests.outcome(_db.session.get(
            Introduction, rows[0])) == "met"


@pytest.mark.parametrize("first", [0, 1])
def test_not_for_me_while_the_other_one_asks(pg_app, monkeypatch, first):
    """Whichever comes first: Ben's "Not for me" is his answer, and he is
    not told that Ann asked."""
    with pg_app.app_context():
        ids, search_id, _ = _two(pg_app)
        rows = _introduced(ids, search_id)
        _db.session.remove()
    other_way = requests._other_way

    def slow(*args):
        time.sleep(PAUSE)
        return other_way(*args)
    monkeypatch.setattr(requests, "_other_way", slow)
    delays = (0, PAUSE / 2) if first == 0 else (PAUSE / 2, 0)
    asked, marked = _run(
        pg_app,
        (delays[0], lambda: requests.ask(
            _db.session.get(User, ids[0]), rows[0]).state),
        (delays[1], lambda: requests.mark(
            _db.session.get(User, ids[1]), rows[1], "set_aside").state))
    assert (asked, marked) == ("asked", "set_aside"), (asked, marked)
    with pg_app.app_context():
        row = _db.session.get(Introduction, rows[0])
        assert row.answer == "no" and requests.outcome(row) == "asked"
        assert requests.for_user(_db.session.get(User, ids[1])) == []


def test_a_contact_emptied_while_the_other_says_yes(pg_app, monkeypatch):
    """The yes that comes second finds no request, and no contact."""
    with pg_app.app_context():
        ids, search_id, _ = _two(pg_app)
        rows = _introduced(ids, search_id)
        requests.ask(_db.session.get(User, ids[0]), rows[0])
        _db.session.remove()
    take_back = requests._take_back

    def slow(row):
        time.sleep(PAUSE)
        take_back(row)
    monkeypatch.setattr(requests, "_take_back", slow)
    _, said = _run(
        pg_app,
        (0, lambda: requests.save_card(
            _db.session.get(User, ids[0]),
            {"name": "", "about": "", "contact": ""})),
        (PAUSE / 2, lambda: requests.answer(
            _db.session.get(User, ids[1]), rows[0], "yes")))
    assert getattr(said, "code", None) == "gone", repr(said)
    with pg_app.app_context():
        row = _db.session.get(Introduction, rows[0])
        assert (row.state, row.contact, row.answer) == ("new", None, None)


def _slow_copy(monkeypatch):
    """The introduction is read, and its copy not stored yet."""
    body = notes._body

    def slow(*args):
        text = body(*args)
        time.sleep(PAUSE)
        return text
    monkeypatch.setattr(notes, "_body", slow)


def _copies():
    return [i.get_content() for i in ExternalItem.query.filter_by(
        source="introduction")]


def _think(user_id, introduction_id):
    return notes.attach(_db.session.get(User, user_id), introduction_id)


@pytest.mark.parametrize("first", ["think", "leave"])
def test_leaving_while_another_user_writes_about_the_person(
        pg_app, monkeypatch, first):
    """Bea's entry is being sent when the person answers "Leave me out" on
    Ann's page: no copy with their posts may be there afterwards."""
    with pg_app.app_context():
        ann, bea = _shown_to(User(username="ann", approved=True),
                             User(username="bea", approved=True))
        token = _make_page(*ann)
        _db.session.remove()
    exclude = pool.exclude

    def slow(*args):
        exclude(*args)
        time.sleep(PAUSE)
    if first == "think":
        _slow_copy(monkeypatch)
    else:
        monkeypatch.setattr(pool, "exclude", slow)
    delays = (0, PAUSE / 2) if first == "think" else (PAUSE / 2, 0)
    thought, left = _run(pg_app, (delays[0], lambda: _think(*bea)),
                         (delays[1], lambda: _leave(token)))
    assert left == "left_out", repr(left)
    with pg_app.app_context():
        assert "post 1" not in "".join(_copies())
        if first == "think":
            assert "id" in thought, repr(thought)
            assert _copies() == [f"*By Loore*\n\n{notes.FORGOTTEN}"]
        else:
            assert getattr(thought, "code", None) == "left_out", repr(thought)
            assert _copies() == []


def test_deleting_all_while_the_other_one_writes_about_it(
        pg_app, monkeypatch):
    """The same between two accounts: Ben's content is deleted while Ann's
    entry with his words is being sent."""
    with pg_app.app_context():
        ids, search_id, _ = _two(pg_app)
        rows = _introduced(ids, search_id)
        _db.session.remove()
    _slow_copy(monkeypatch)

    def delete():
        gone = requests.forget_account(ids[1])
        _db.session.commit()
        return gone
    thought, gone = _run(pg_app, (0, lambda: _think(ids[0], rows[0])),
                         (PAUSE / 2, delete))
    assert gone == {"introduction.other_user_id": 1,
                    "introduction": 1}, repr(gone)
    assert "id" in thought, repr(thought)
    with pg_app.app_context():
        assert _copies() == [f"*By Loore*\n\n{notes.FORGOTTEN}"]


def test_a_yes_while_the_same_person_writes_something_else(
        pg_app, monkeypatch):
    """Ben's other request has saved an entry (its row checks that his
    account exists) and then changes his account, while his yes opens the
    thread. The yes takes no stronger lock on the accounts than it has:
    neither request stops the other for good."""
    from backend.models import Node
    pg_app.config.update(CIRCLES_V1=True, CIRCLES_USER_IDS=set())
    with pg_app.app_context():
        ids, search_id, _ = _two(pg_app)
        first, _ = _introduced(ids, search_id)
        requests.ask(_db.session.get(User, ids[0]), first)
        _db.session.remove()
    meet = requests._meet

    def slow(*args):
        time.sleep(PAUSE)
        return meet(*args)
    monkeypatch.setattr(requests, "_meet", slow)

    def write():
        _db.session.add(Node(
            user_id=ids[1], human_owner_id=ids[1], node_type="user",
            privacy_level="private", ai_usage="none"))
        _db.session.flush()
        time.sleep(PAUSE * 2)
        User.query.filter_by(id=ids[1]).update(
            {"last_seen_at": requests._now()})
        _db.session.commit()
        return "written"
    try:
        out = _run(pg_app, (0.1, lambda: requests.answer(
            _db.session.get(User, ids[1]), first, "yes")["state"]),
            (0, write))
    finally:
        pg_app.config.update(CIRCLES_V1=False)
    assert out == ["met", "written"], out


@pytest.mark.parametrize("reader", [0, 1, 2])
def test_a_page_opens_while_the_others_accounts_are_changed(
        pg_app, monkeypatch, reader):
    """Ann's request to Ben ran out, and Cy's waits behind it. While the
    accounts of the two others are being changed (the strongest lock there
    is on a row), each of the three opens every page there is."""
    from datetime import timedelta
    from sqlalchemy import text
    from backend.routes import dashboard
    from backend.routes.intentions import intentions_bp
    from backend.routes.introductions import introductions_bp
    from backend.routes.updates import updates_bp
    from backend.tests.test_payments_gate import _client
    monkeypatch.setattr(dashboard, "_terms_up_to_date", lambda user: True)
    for blueprint, prefix in ((introductions_bp, "/api/introductions"),
                              (updates_bp, "/api/updates"),
                              (intentions_bp, "/api/intentions")):
        pg_app.register_blueprint(blueprint, url_prefix=prefix)
    with pg_app.app_context():
        ids, search_id, _ = _two(pg_app)
        first, second = _introduced(ids, search_id)
        requests.ask(_db.session.get(User, ids[0]), first)
        Introduction.query.filter_by(id=first).update(
            {"reached_at": requests._now() - timedelta(days=15)})
        cy, third = _asks("cy", ids[1], search_id)
        # As it was before the job came by.
        Introduction.query.filter_by(id=third).update({"reached_at": None})
        _db.session.commit()
        people = [*ids, cy]
        reads = people.pop(reader)
        numbers = (first, second, third)
        _db.session.remove()
        engine = _db.engine
    with engine.connect() as holds:
        holds.execute(text('SELECT id FROM "user" WHERE id IN (:a, :b) '
                           "FOR UPDATE"), dict(zip("ab", people)))
        out = []

        def opens():
            with pg_app.app_context():
                client = _client(pg_app, _db.session.get(User, reads))
                for path in ("/api/introductions", "/api/updates",
                             "/api/intentions",
                             *(f"/api/introductions/{i}" for i in numbers)):
                    out.append((path, client.get(path).status_code))
                _db.session.remove()
        page = threading.Thread(target=opens, daemon=True)
        page.start()
        page.join(20)
        waits = page.is_alive()
        holds.rollback()
        page.join(30)
    assert not waits, f"it waited after {out}"
    assert [code for _, code in out[:3]] == [200] * 3 and len(out) == 6, out
    assert {code for _, code in out[3:]} <= {200, 404}, out


@pytest.mark.parametrize("first", ["job", "deletion"])
def test_the_next_request_while_the_person_deletes_everything(pg_app, first):
    """Three people asked for Ben, and the one who asked first has the
    highest number: the order they asked in and the order of the rows are
    opposite. Two other connections hold the rows for a moment, so that
    the job and the deletion both stand in the middle of theirs."""
    from datetime import timedelta
    from sqlalchemy import text
    with pg_app.app_context():
        ids, search_id, _ = _two(pg_app)
        row, _ = _introduced(ids, search_id)
        requests.ask(_db.session.get(User, ids[0]), row)
        people = [(ids[0], row)] + [
            _asks(name, ids[1], search_id) for name in ("cy", "dee")]
        rows = [r for _, r in people]
        for n, r in enumerate(rows):
            Introduction.query.filter_by(id=r).update({
                "asked_at": requests._now() - timedelta(days=15, minutes=n),
                "reached_at": None})
        # The one that was with him has run out.
        Introduction.query.filter_by(id=rows[-1]).update(
            {"reached_at": requests._now() - timedelta(days=15)})
        _db.session.commit()
        _db.session.remove()
        engine = _db.engine

    def deletes():
        gone = requests.forget_account(ids[1])
        _db.session.commit()
        return gone
    out = []
    late = 0.3
    with engine.connect() as ends, engine.connect() as middle:
        hold = text("SELECT id FROM introduction WHERE id IN (:a, :b) "
                    "FOR UPDATE")
        middle.execute(hold, {"a": rows[1], "b": rows[1]})
        ends.execute(hold, {"a": rows[0], "b": rows[-1]})
        both = threading.Thread(target=lambda: out.extend(_run(
            pg_app, (0 if first == "job" else late,
                     lambda: requests.give_next(ids[1])),
            (late if first == "job" else 0, deletes))))
        both.start()
        time.sleep(1.5)
        ends.rollback()
        time.sleep(0.5)
        middle.rollback()
        both.join(30)
    # Neither was ended by the database.
    handed, gone = out
    assert handed is None, repr(handed)
    assert gone == {"introduction.other_user_id": 3,
                    "introduction": 3}, repr(gone)
    with pg_app.app_context():
        assert Introduction.query.filter_by(other_user_id=ids[1]).count() == 0
        # Whoever asked reads in two weeks that it did not come about.
        assert {r.user_id for r in Introduction.query.filter_by(
            state="asked")} == {i for i, _ in people}


def test_somebody_new_while_the_accounts_are_locked(pg_app, monkeypatch):
    """An introduction with one more person is saved between the look at
    who is named and the locks: the deletion starts again, and takes it
    along."""
    with pg_app.app_context():
        ids, search_id, _ = _two(pg_app)
        _introduced(ids, search_id)
        _db.session.remove()
    lock, tries = requests.lock_accounts, []

    def and_one_more(user_ids):
        tries.append(set(user_ids))
        if len(tries) == 1:
            def another():
                with pg_app.app_context():
                    _asks("cy", ids[1], search_id)
                    _db.session.remove()
            other = threading.Thread(target=another)
            other.start()
            other.join(20)
        return lock(user_ids)

    def deletes():
        monkeypatch.setattr(requests, "lock_accounts", and_one_more)
        gone = requests.forget_account(ids[1])
        _db.session.commit()
        return gone
    gone, = _run(pg_app, (0, deletes))
    assert gone == {"introduction.other_user_id": 2,
                    "introduction": 2}, repr(gone)
    assert len(tries) >= 2 and len(tries[-1]) == 3
