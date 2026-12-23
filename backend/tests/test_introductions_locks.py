"""Introductions and the rows they lock: a page that is opened locks
nothing, whatever changes something locks in one order (utils/row_locks),
and no data key is asked for while a row is locked.

sqlite ignores SELECT ... FOR UPDATE, so the statements are read where the
session runs them; two connections that really wait for each other are in
test_introductions_postgres. The people are those of
test_introduction_requests.
"""
import types

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from backend.models import Introduction, PublicPerson
from backend.tests.test_introduction_requests import two  # noqa: F401
from backend.tests.test_introductions import (  # noqa: F401 - fixtures
    API, _ann, _client, _db, _found, _pool, _publish, _stranger, app, export,
    model, queued, real_app,
)
from backend.utils import encryption
from backend.utils import intention_matching as matching
from backend.utils import introduction_jobs as jobs
from backend.utils import introduction_requests as requests
from backend.utils.row_locks import locked

# The order of utils/row_locks; every other table comes after these.
ORDER = {"public_person": 0, "user": 1}


class Locks:
    """The rows locked so far by the open transaction, and by all of
    them."""

    def __init__(self):
        self.held, self.all, self.wrong = [], [], []

    def ran(self, state):
        arg = getattr(state.statement, "_for_update_arg", None)
        if not state.is_select or arg is None:
            return
        table = state.bind_mapper.local_table.name
        sql = state.statement.compile()
        ids = {i for v in sql.params.values()
               for i in (v if isinstance(v, (list, tuple, set)) else [v])}
        again = any(t == table and ids <= i for t, i in self.held)
        if not again and any(ORDER.get(t, 2) > ORDER.get(table, 2)
                             for t, _ in self.held):
            self.wrong.append((table, "after", [t for t, _ in self.held]))
        if table == "user":
            if not arg.key_share:
                self.wrong.append("an account is locked in full")
            if len(ids) > 1 and "ORDER BY \"user\".id" not in str(sql):
                self.wrong.append("accounts in no order")
            if any(t == "user" and not ids <= i for t, i in self.held):
                self.wrong.append("accounts one after the other")
        self.held.append((table, ids))
        self.all.append(table)


@pytest.fixture
def locks():
    seen = Locks()

    def ended(session, transaction):
        if transaction.parent is None:
            seen.held = []
    event.listen(Session, "do_orm_execute", seen.ran)
    event.listen(Session, "after_transaction_end", ended)
    yield seen
    event.remove(Session, "do_orm_execute", seen.ran)
    event.remove(Session, "after_transaction_end", ended)


class KeyService:
    """In the place of the key service: what is asked of it while a row
    is locked is noted."""

    def __init__(self, locks):  # noqa: F811
        self.locks, self.asked, self.under_lock = locks, 0, []

    def _asked(self, what):
        self.asked += 1
        if self.locks.held:
            self.under_lock.append((what, [t for t, _ in self.locks.held]))

    def encrypt(self, request):
        self._asked("a new key")
        return types.SimpleNamespace(ciphertext=b"w:" + request["plaintext"])

    def decrypt(self, request):
        self._asked("a key")
        return types.SimpleNamespace(plaintext=request["ciphertext"][2:])


@pytest.fixture
def keys(monkeypatch, locks):
    monkeypatch.setenv("ENCRYPTION_DISABLED", "false")
    monkeypatch.setenv("GCP_KMS_KEY_NAME",
                       "projects/t/locations/l/keyRings/r/cryptoKeys/k")
    service = KeyService(locks)
    monkeypatch.setattr(encryption, "_kms_encrypt", service.encrypt)
    monkeypatch.setattr(encryption, "_kms_decrypt", service.decrypt)
    encryption._clear_dek_cache()
    yield service
    encryption._clear_dek_cache()


def _send(app, user, method, url, status=200, **body):  # noqa: F811
    """A request in a process that has read nothing yet."""
    encryption._clear_dek_cache()
    client = _client(app, user) if user is not None else _stranger(app)
    res = client.open(url, method=method, json=body)
    assert res.status_code == status, (method, url, res.get_json())
    return res.get_json()


@pytest.mark.parametrize("circles", [False, True])
def test_between_two_accounts(keys, locks, two, circles):  # noqa: F811
    app = two.app  # noqa: F811
    app.config.update(CIRCLES_V1=circles, CIRCLES_USER_IDS=set())
    own = two.shown_to_daniel()
    try:
        def send(who, method, path, status=200, **body):
            return _send(app, getattr(two, who), method, API + path, status,
                         **body)
        mine, his = f"/{two.row.id}", f"/{own.id}"
        assert keys.asked and not keys.under_lock   # the search
        send("ines", "PUT", "/card", contact="ines@cafe.example", about="I")
        send("ines", "POST", f"{mine}/ask")
        # With a request that has to get the new contact.
        send("ines", "PUT", "/card", contact="ines@hall.example")
        send("ines", "POST", f"{mine}/think", 201)
        send("ines", "DELETE", f"{mine}/ask")
        send("daniel", "PATCH", his, state="set_aside", note="Not now")
        send("ines", "POST", f"{mine}/ask")
        send("daniel", "PATCH", his, state="new")
        send("daniel", "POST", f"{mine}/answer", kind="no")
        send("daniel", "PUT", "/card", contact="daniel@hut.example")
        send("daniel", "POST", f"{mine}/think", 201)
        assert send("daniel", "POST", f"{mine}/answer", kind="yes")[
            "theirs"]["state"] == "met"
        send("ines", "POST", "/search", 409)
    finally:
        app.config.update(CIRCLES_V1=False)
    assert keys.under_lock == [] and locks.wrong == []
    assert {"user", "introduction"} <= set(locks.all)


def test_with_somebody_of_the_archive(keys, locks, app, model, queued):  # noqa: F811,E501
    ann = _ann(app)
    first, second, _ = _found(app, ann, model, queued)
    url = f"{API}/{first.id}"
    run = first.id
    _send(app, ann, "PATCH", url, state="set_aside", note="Not now")
    _send(app, ann, "PATCH", url, state="new")
    _send(app, ann, "POST", f"{url}/message/draft", 202)
    task, args = queued[-1]
    assert task == "draft_message" and args[0] == run
    encryption._clear_dek_cache()
    assert jobs.run_message(*args) == "done"
    _send(app, ann, "PUT", f"{url}/message", message="Dear you")
    _send(app, ann, "POST", f"{url}/think", 201)
    made = _send(app, ann, "POST", f"{url}/page", message="Dear you")
    _send(app, ann, "DELETE", f"{url}/page")
    made = _send(app, ann, "POST", f"{url}/page", message="Dear you")
    token = made["page"]["url"].rsplit("/", 1)[1]
    _send(app, None, "POST", f"{API}/page/{token}/answer", kind="no",
          note="Thank you")
    _send(app, None, "POST", f"{API}/page/{token}/answer", kind="leave_out")
    assert PublicPerson.query.filter(
        PublicPerson.excluded_at.isnot(None)).count() == 1
    assert keys.under_lock == [] and locks.wrong == []
    assert {"public_person", "user", "introduction"} <= set(locks.all)


def test_the_job_locks_one_account_and_only_to_hand_over(
        keys, locks, two):  # noqa: F811
    from backend.tests.test_introduction_one_at_a_time import Asker, _pass
    vera = Asker(two, "vera")
    two.ask()
    vera.call("POST", "/ask")
    locks.all.clear()
    encryption._clear_dek_cache()
    assert requests.move_on() == 1 and locks.all == []
    _pass(15)
    encryption._clear_dek_cache()
    assert requests.move_on() == 1
    assert set(locks.all) == {"user", "introduction"}
    assert keys.under_lock == [] and locks.wrong == []


@pytest.mark.parametrize("who", ["ines", "daniel"])
def test_a_deletion_locks_in_the_same_order(keys, locks, two, who):  # noqa: F811,E501
    """Each of them has a copy in an entry, which gets a new text."""
    two.shown_to_daniel()
    two.ask()
    for one in ("ines", "daniel"):
        two.call(one, "POST", "/think", 201)
    keys.under_lock.clear()
    locks.all.clear()
    encryption._clear_dek_cache()
    gone = requests.forget_account(getattr(two, who).id)
    assert gone == {"introduction.other_user_id": 1, "introduction": 1}
    from backend.models import ExternalItem
    from backend.utils.introduction_notes import FORGOTTEN
    assert [FORGOTTEN in i.get_content() for i in ExternalItem.query] == [
        True, True]
    assert keys.under_lock == [] and locks.wrong == []
    assert locks.all == ["user", "introduction"]


def test_whoever_is_left_out_goes_from_every_copy(
        keys, locks, app, model, queued):  # noqa: F811
    """Nobody has counted the copies before: the work begins again a few
    times, and not once for each."""
    from backend.models import ExternalItem
    users = [_ann(app)]
    rows = _found(app, users[0], model, queued)[:1]
    for name in ("bea", "cyd", "dov", "eli"):
        user = _ann(app, name)
        row = Introduction(
            user_id=user.id, search_id=rows[0].search_id, state="new",
            own_share_id=_publish(user, f"What {name} wants").id,
            public_person_id=rows[0].public_person_id)
        row.set_json("content", {
            **rows[0].get_json("content"), "rests_on": {
                "own": jobs._digests([matching.own(user)[0].said()])}})
        _db.session.add(row)
        _db.session.commit()
        users.append(user)
        rows.append(row)
    for user, row in zip(users, rows):
        _send(app, user, "POST", f"{API}/{row.id}/think", 201)
    made = _send(app, users[0], "POST", f"{API}/{rows[0].id}/page",
                 message="Dear you")
    token = made["page"]["url"].rsplit("/", 1)[1]
    keys.under_lock.clear()
    asked = keys.asked
    _send(app, None, "POST", f"{API}/page/{token}/answer", kind="leave_out")
    assert ExternalItem.query.count() == 5
    assert keys.under_lock == [] and locks.wrong == []
    # 1, 1, 2, then 4 new keys at the most, and what the page itself reads.
    assert keys.asked - asked <= 12


def test_posts_that_are_gone_go_without_a_key_under_a_lock(
        keys, locks, app, model, queued, export):  # noqa: F811
    """A new export: the job rewrites the copy in an entry."""
    from backend.models import ExternalItem
    ann = _ann(app)
    row = _found(app, ann, model, queued)[0]
    _send(app, ann, "POST", f"{API}/{row.id}/think", 201)
    post = row.get_json("content")["posts"][0]
    assert post["text"] in ExternalItem.query.one().get_content()
    export.id, export.gone = "export-2", {post["tweet_id"]}
    keys.under_lock.clear()
    encryption._clear_dek_cache()
    jobs.after_new_export()
    assert post["text"] not in ExternalItem.query.one().get_content()
    assert keys.under_lock == [] and locks.wrong == []


def test_a_page_that_is_opened_locks_nothing(locks, two):  # noqa: F811
    """Also when something ran out, or waits for its turn."""
    from backend.tests.test_introduction_one_at_a_time import Asker, _pass
    from backend.models import IntroductionSearch
    vera = Asker(two, "vera")
    two.card("daniel", contact="daniel@hut.example")
    two.ask()
    vera.call("POST", "/ask")
    _pass(15)
    search = IntroductionSearch.query.one()
    search.state = "reading"
    search.heartbeat_at = requests._now() - 2 * jobs.SEARCH_TIMEOUT
    _db.session.commit()
    locks.all.clear()
    for user in (two.ines, two.daniel, vera.user):
        _send(two.app, user, "GET", API)
        _send(two.app, user, "GET", f"{API}/line-on-home")
        _send(two.app, user, "GET", "/api/updates")
        _send(two.app, user, "GET", "/api/intentions")
    _send(two.app, two.ines, "GET", two.url)
    _send(two.app, vera.user, "GET", vera.url)
    assert locks.all == []
    assert IntroductionSearch.query.one().state == "failed"


def test_a_lost_search_fails_only_as_it_was_read(app):  # noqa: F811
    """It gives a sign of life at the moment somebody opens the page."""
    from datetime import timedelta
    from backend.models import IntroductionSearch
    ann = _ann(app)
    old = requests._now() - 2 * jobs.SEARCH_TIMEOUT
    search = IntroductionSearch(user_id=ann.id, state="reading",
                                started_at=old, heartbeat_at=old)
    _db.session.add(search)
    _db.session.commit()
    read = types.SimpleNamespace(id=search.id, state="reading",
                                 heartbeat_at=old)
    search.heartbeat_at = old + timedelta(minutes=30)
    _db.session.commit()
    jobs._settle(read)
    assert _db.session.get(IntroductionSearch, search.id).state == "reading"
    search.heartbeat_at = old
    _db.session.commit()
    assert jobs._settle(search).state == "failed"
    assert search.error == jobs.SEARCH_FAILED


# ── locked ──────────────────────────────────────────────────────────────

def test_the_work_begins_again_with_the_key_it_missed(keys, locks, two):  # noqa: F811,E501
    """What an attempt that was given up had written is not there."""
    two.ask()
    encryption._clear_dek_cache()
    seen = []

    def work():
        row = Introduction.query.filter_by(
            id=two.row.id).with_for_update().one()
        seen.append(row.position)
        row.position = (row.position or 0) + 10
        _db.session.flush()
        row.set_text("note", "under the key of its content")
        return row, [encryption.encrypt_content(t) for t in ("one", "two")]
    before, asked = two.row.position, keys.asked
    row, stored = locked(work, new_texts=1)
    # The content's key was missing first, then a second new one.
    assert seen == [before] * 3 and row.position == before + 10
    assert keys.asked == asked + 3 and keys.under_lock == []
    encryption._clear_dek_cache()
    assert [encryption.decrypt_content(t) for t in stored] == ["one", "two"]
    assert row.get_text("note") == "under the key of its content"


def test_an_error_ends_the_transaction(keys, locks, two):  # noqa: F811
    def work():
        Introduction.query.with_for_update().first().position = 99
        raise ValueError("no")
    with pytest.raises(ValueError):
        locked(work)
    assert locks.held == [] and two.row.position != 99
    assert encryption._at_hand.get() is None


def test_a_key_that_can_not_be_had_is_an_error(keys, two, monkeypatch):  # noqa: F811,E501
    def refuse(request):
        raise RuntimeError("no such key")
    encryption._clear_dek_cache()
    monkeypatch.setattr(encryption, "_kms_decrypt", refuse)
    with pytest.raises(RuntimeError):
        locked(lambda: Introduction.query.one().get_json("content"))


def test_an_old_value_encrypted_by_the_service_itself(keys, monkeypatch):
    import base64
    old = encryption.ENCRYPTED_PREFIX_V1 + base64.b64encode(
        b"w:hello").decode()
    with encryption.KeysAtHand() as ready:
        with pytest.raises(encryption.KeyNeeded) as needed:
            encryption.decrypt_content(old)
    ready.fetch(needed.value)
    with ready:
        assert encryption.decrypt_content(old) == "hello"
