"""The free period for people who sign up uninvited (Peter, 2026-12-11:
"The same rule for everyone. An uninvited person gets the prepared first
question, then the same dialog, then 14 days with no card. The
protections against abuse that exist stay: the 30-dollar ceiling per
person, an email to you above 10 new uninvited accounts a day, and the
waiting list from 20.").

utils/signup_reflection.py and the "signup" source of utils/free_period.
Dark behind UNINVITED_FREE_PERIOD, on top of COHORT_V1 and
PAYMENTS_ENABLED. Built on the real app (the gate is create_app()'s
before_request), as test_free_period_gate.py.
"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event

from backend.extensions import db as _db
from backend.models import (
    APICostLog, Cohort, CohortInvitation, Node, SignupReflection, TrialAlert,
    User,
)
from backend.tests.test_free_period_gate import (  # noqa: F401
    _client, _gate, real_app,
)

QUESTION_START = "What brought you here, at this point in your life?"


SWITCHED_ON = "2026-01-01T00:00:00Z"
TERMS = "2.0"   # routes/terms.CURRENT_TERMS_VERSION


@pytest.fixture
def app_on(real_app):  # noqa: F811
    real_app.config["UNINVITED_FREE_PERIOD"] = True
    real_app.config["UNINVITED_FREE_PERIOD_SINCE"] = SWITCHED_ON
    return real_app


def _sam(**kw):
    """An account that signed up by itself and was let in by the gate
    while payments are on, after the switch went on, the current terms
    accepted: no subscription, no invitation."""
    fields = dict(username="sam", approved=True,
                  accepted_terms_version=TERMS,
                  accepted_terms_at=datetime.utcnow(),
                  plan="free", let_in_at=datetime.utcnow(),
                  email="sam@example.com")
    fields.update(kw)
    user = User(**fields)
    _db.session.add(user)
    _db.session.commit()
    return user


def _me(app, user):
    r = _client(app, user).get("/api/dashboard/?profile=0")
    assert r.status_code == 200, r.get_json()
    return r.get_json()["user"]


def _write(user, parent_id, text="a turn"):
    node = Node(user_id=user.id, human_owner_id=user.id, parent_id=parent_id,
                node_type="user", privacy_level="private", ai_usage="chat")
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


# ── Off: nothing changes ────────────────────────────────────────────────

def test_with_the_switch_off_the_subscribe_page_is_as_before(real_app):  # noqa: F811
    """UNINVITED_FREE_PERIOD off (the default): the uninvited account gets
    the subscribe page with its card trial exactly as before: the same
    402, no free period in the who-am-I, nothing written, and the offer
    makes no query."""
    assert not real_app.config.get("UNINVITED_FREE_PERIOD")
    sam = _sam()
    c = _client(real_app, sam)
    r = c.get("/api/updates")
    assert r.status_code == 402
    assert r.get_json() == {"error": "no_subscription",
                            "message": "This account has no active "
                                       "subscription yet."}
    me = _me(real_app, sam)
    assert me["free_period"] is None
    assert me["subscription"]["state"] == "none"
    assert me["subscription"]["trial_available"] is True
    assert _db.session.get(User, sam.id).free_period_source is None
    assert SignupReflection.query.count() == 0
    # The first reflection's own routes do nothing for it.
    r = c.post("/api/free-period/reflection", json={"mode": "text"})
    assert r.status_code == 409
    assert SignupReflection.query.count() == 0

    from backend.utils import free_period
    statements = []

    def count(*_a, **_k):
        statements.append(1)
    event.listen(_db.engine, "before_cursor_execute", count)
    try:
        assert free_period.offer_to_uninvited(sam) is False
    finally:
        event.remove(_db.engine, "before_cursor_execute", count)
    assert statements == []


def test_without_payments_or_cohorts_nothing_is_offered(app_on):
    from backend.utils import free_period
    sam = _sam()
    app_on.config["PAYMENTS_ENABLED"] = False
    assert free_period.offer_to_uninvited(sam) is False
    app_on.config["PAYMENTS_ENABLED"] = True
    app_on.config["COHORT_V1"] = False
    assert free_period.offer_to_uninvited(sam) is False
    assert _db.session.get(User, sam.id).free_period_source is None


# ── The offer, the question, the thread ─────────────────────────────────

def test_the_first_request_offers_the_period_and_the_question(app_on):
    sam = _sam()
    me = _me(app_on, sam)
    fp = me["free_period"]
    assert fp["state"] == "not_started"
    assert fp["source"] == "signup"
    assert fp["days"] == 14
    assert fp["question"]["text"].startswith(QUESTION_START)
    assert fp["question"]["audio"] is None
    assert fp["paths"] == {"letter": None, "start": "/first-reflection",
                           "reflection": None}
    user = _db.session.get(User, sam.id)
    assert user.free_period_source == "signup"
    assert user.free_period_started_at is None
    # Held like an invited person before the start: no subscribe page,
    # the dialog's code everywhere else.
    r = _client(app_on, sam).get("/api/updates")
    assert r.status_code == 402
    assert r.get_json()["error"] == "free_period_not_started"


def test_the_press_makes_the_thread_with_the_question_and_no_model_call(
        app_on):
    from backend.utils import signup_reflection as sr
    sam = _sam()
    c = _client(app_on, sam)
    r = c.post("/api/free-period/reflection", json={"mode": "voice"})
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    qid, rid = body["question_node_id"], body["reflection_node_id"]
    assert body["open"] == {"text": f"/node/{qid}",
                            "voice": f"/voice?parent={qid}"}
    root = _db.session.get(Node, rid)
    question = _db.session.get(Node, qid)
    assert root.prompt_key == "cohort_first_reflection"
    assert root.privacy_level == "private"
    assert (root.human_owner_id, root.user_id) == (sam.id, sam.id)
    assert question.parent_id == rid and question.node_type == "llm"
    assert question.llm_task_status == "completed"
    assert question.get_content() == sr.QUESTION
    assert question.privacy_level == "private"
    # No model call and no speech request.
    assert APICostLog.query.count() == 0
    assert question.tts_task_status is None
    assert Node.query.filter(Node.llm_task_status.in_(
        ["pending", "processing"])).count() == 0
    # The prompt: the question and the line on cost filled in, nothing
    # of a founder or a letter.
    from backend.models import NodeContextArtifact, UserPrompt
    link = NodeContextArtifact.query.filter_by(
        node_id=rid, artifact_type="prompt").one()
    text = _db.session.get(UserPrompt, link.artifact_id).get_content()
    assert sr.QUESTION in text
    assert "{first_question}" not in text and "{free_period_cost}" not in text
    assert "{founder_name}" not in text and "letter" not in text.lower()
    assert "14 days of everything, with no card" in text
    # A second press opens the same thread.
    again = c.post("/api/free-period/reflection", json={"mode": "text"})
    assert again.status_code == 200
    assert again.get_json()["reflection_node_id"] == rid
    assert Node.query.filter_by(prompt_key="cohort_first_reflection").count() == 1
    me = _me(app_on, sam)
    assert me["free_period"]["paths"]["reflection"] == f"/node/{qid}"
    assert me["free_period"]["question"]["node_id"] == qid


def test_the_gate_opens_the_thread_and_counts_turns_from_the_first_write(
        app_on):
    from backend.utils import free_period
    sam = _sam()
    c = _client(app_on, sam)
    body = c.post("/api/free-period/reflection", json={"mode": "text"}).get_json()
    qid = body["question_node_id"]
    user = _db.session.get(User, sam.id)
    # In the thread: read, reply, write; outside: closed.
    assert _gate(app_on, user, "GET", f"/api/nodes/{qid}") is None
    assert _gate(app_on, user, "POST", "/api/nodes/",
                 json={"parent_id": qid, "content": "x"}) is None
    assert _gate(app_on, user, "POST", "/api/nodes/",
                 json={"content": "a new thread"})["error"] == \
        "free_period_not_started"
    # The question is the first message: the first write is a turn.
    app_on.config["FIRST_REFLECTION_TURNS"] = 2
    first = _write(user, qid)
    usage = free_period.reflection_usage(user)
    assert usage.turns == 1 and not usage.reached
    assert free_period.reply_allowed(user, first.id)
    reply = Node(user_id=user.id, human_owner_id=user.id, parent_id=first.id,
                 node_type="llm", llm_task_status="completed",
                 privacy_level="private", ai_usage="chat")
    reply.set_content("a reply")
    _db.session.add(reply)
    _db.session.commit()
    second = _write(user, reply.id)
    # The second turn's reply closes the reflection; after it, no write.
    assert free_period.reply_allowed(user, second.id)
    assert free_period.reflection_note(user.id, second.id) == \
        free_period.LIMIT_NOTE_LAST
    body = _gate(app_on, user, "POST", "/api/nodes/",
                 json={"parent_id": second.id, "content": "x"})
    assert body["reason"] == "first_reflection_limit"
    record = SignupReflection.query.filter_by(user_id=user.id).one()
    assert record.reflection_limit_at is not None


def test_new_entries_in_it_stay_private(app_on):
    sam = _sam()
    qid = _client(app_on, sam).post(
        "/api/free-period/reflection", json={"mode": "text"}).get_json()[
        "question_node_id"]
    user = _db.session.get(User, sam.id)
    body = _gate(app_on, user, "POST", "/api/nodes/",
                 json={"parent_id": qid, "content": "x",
                       "privacy_level": "public"})
    assert body["code"] == "first_reflection_private"


def test_no_ai_means_no_reflection_and_the_dialog_directly(app_on):
    """An account set to No AI: no first reflection (no model may hold
    it), so no page whose cards both refuse: the payload sends no page
    and says why (``ai_off``), and the clients show the dialog."""
    sam = _sam(default_ai_usage="none")
    fp = _me(app_on, sam)["free_period"]
    assert fp["state"] == "not_started"
    assert fp["ai_off"] is True
    assert fp["paths"] == {"letter": None, "start": None, "reflection": None}
    r = _client(app_on, sam).post("/api/free-period/reflection",
                                  json={"mode": "text"})
    assert r.status_code == 403
    assert r.get_json()["code"] == "ai_usage_none"
    assert Node.query.count() == 0
    # Start works without a reflection.
    r = _client(app_on, sam).post("/api/free-period/start", json={})
    assert r.get_json()["free_period"]["state"] == "running"
    # With AI allowed, no ai_off and the page.
    other = _sam(username="ai", email="ai@x.com")
    fp = _me(app_on, other)["free_period"]
    assert fp["ai_off"] is False and fp["paths"]["start"] == "/first-reflection"


def _failed_reply(user, parent_id, cost=None):
    """A reply of Loore's that failed; with *cost*, after a billed call
    (its conversation cost row, "node:<id>")."""
    failed = Node(user_id=user.id, human_owner_id=user.id,
                  parent_id=parent_id, node_type="llm",
                  llm_task_status="failed", privacy_level="private",
                  ai_usage="chat")
    failed.set_content("")
    _db.session.add(failed)
    _db.session.flush()
    if cost is not None:
        _db.session.add(APICostLog(
            user_id=user.id, model_id="claude-opus-5.5",
            request_type="conversation", request_ref=f"node:{failed.id}",
            cost_microdollars=cost, input_tokens=1000, output_tokens=4000))
    _db.session.commit()
    return failed


def test_repeated_billed_failures_stop_before_the_start(app_on):
    from backend.utils import free_period
    sam = _sam()
    qid = _client(app_on, sam).post(
        "/api/free-period/reflection", json={"mode": "text"}).get_json()[
        "question_node_id"]
    user = _db.session.get(User, sam.id)
    write = _write(user, qid)
    # Failures that cost nothing (an outage, a 429, a spend-limit refusal)
    # never count, however many.
    for _ in range(free_period.MAX_FAILED_REPLIES + 2):
        _failed_reply(user, write.id)
        _failed_reply(user, write.id, cost=0)
    assert free_period.reply_allowed(user, write.id)
    for i in range(free_period.MAX_FAILED_REPLIES):
        assert free_period.reply_allowed(user, write.id), i
        _failed_reply(user, write.id, cost=120_000)
    assert not free_period.reply_allowed(user, write.id)


# ── Start and end ───────────────────────────────────────────────────────

def test_start_runs_fourteen_days_with_no_card_trial_after(app_on):
    from backend.utils import spend
    sam = _sam()
    c = _client(app_on, sam)
    c.post("/api/free-period/reflection", json={"mode": "text"})
    r = c.post("/api/free-period/start", json={})
    assert r.status_code == 200, r.get_json()
    fp = r.get_json()["free_period"]
    assert fp["state"] == "running" and fp["source"] == "signup"
    user = _db.session.get(User, sam.id)
    assert user.free_period_ends_at - user.free_period_started_at == \
        timedelta(days=14)
    assert _client(app_on, sam).get("/api/updates").status_code == 200
    me = _me(app_on, sam)
    assert me["subscription"]["trial_available"] is False
    # The per-person ceiling: the trial's 30 dollars, from the start.
    assert spend.trial_limit_usd(user, app_on.config) == 30.0
    assert spend.trial_ceiling_start(user) == user.free_period_started_at
    from backend.utils.cohort import free_access_user_ids
    assert user.id in free_access_user_ids()
    # Its own setting, when set above 0; 0, negative or unreadable mean the
    # trial's, never no ceiling.
    app_on.config["SIGNUP_FREE_PERIOD_SPEND_LIMIT_USD"] = 12.0
    assert spend.trial_limit_usd(user, app_on.config) == 12.0
    for unset in (0, 0.0, -5, None, "x"):
        app_on.config["SIGNUP_FREE_PERIOD_SPEND_LIMIT_USD"] = unset
        assert spend.trial_limit_usd(user, app_on.config) == 30.0, unset
    from backend.utils.cohort import free_cap_message
    assert "info@loore.org" in free_cap_message(user)


def test_at_the_end_the_subscribe_page(app_on):
    sam = _sam()
    c = _client(app_on, sam)
    c.post("/api/free-period/start", json={})
    user = _db.session.get(User, sam.id)
    user.free_period_started_at = datetime.utcnow() - timedelta(days=15)
    user.free_period_ends_at = datetime.utcnow() - timedelta(days=1)
    _db.session.commit()
    r = _client(app_on, sam).get("/api/updates")
    assert r.status_code == 402
    assert r.get_json()["error"] == "no_subscription"
    me = _me(app_on, sam)
    assert me["free_period"]["state"] == "ended"
    assert me["subscription"]["trial_available"] is False
    # Never offered again.
    from backend.utils import free_period
    assert free_period.offer_to_uninvited(user) is False


def test_turning_the_switch_off_ends_no_running_period(app_on):
    from backend.utils import free_period
    sam = _sam()
    _client(app_on, sam).post("/api/free-period/start", json={})
    waiting = _sam(username="wait", email="w@example.com")
    _me(app_on, waiting)
    app_on.config["UNINVITED_FREE_PERIOD"] = False
    started = _db.session.get(User, sam.id)
    assert free_period.state(started) == "running"
    assert _client(app_on, sam).get("/api/updates").status_code == 200
    # One not started is no longer held: the subscribe page, as before.
    not_started = _db.session.get(User, waiting.id)
    assert free_period.state(not_started) is None
    assert _client(app_on, waiting).get("/api/updates").get_json()[
        "error"] == "no_subscription"


# ── Who is not offered it ───────────────────────────────────────────────

def test_who_is_not_offered_it(app_on):
    from backend.utils import free_period
    founder = User(username="founder", approved=True, is_admin=True)
    _db.session.add(founder)
    _db.session.flush()
    cohort = Cohort(name="December", owner_user_id=founder.id, free_days=14)
    _db.session.add(cohort)
    _db.session.flush()
    closed = _sam(username="closed", email="c@example.com")
    _db.session.add(CohortInvitation(
        cohort_id=cohort.id, code="d" * 32, x_handle="closed",
        user_id=closed.id, claimed_at=datetime.utcnow(),
        closed_at=datetime.utcnow()))
    # Letters written for these X accounts, not opened yet.
    by_id = _sam(username="byid", email="i@x.com", twitter_id="9001",
                 twitter_handle="ByIdHandle")
    by_handle = _sam(username="byh", email="h@x.com", twitter_id="9002",
                     twitter_handle="Letterless")
    _db.session.add(CohortInvitation(
        cohort_id=cohort.id, code="e" * 32, x_handle="somebody",
        x_id="9001"))
    _db.session.add(CohortInvitation(
        cohort_id=cohort.id, code="f" * 32, x_handle="letterless"))
    _db.session.commit()
    cases = {
        "an invitation of its own, closed": closed,
        "a letter open for its X id": by_id,
        "a letter open for its handle": by_handle,
        "an admin": _sam(username="adm", email="a@x.com", is_admin=True),
        "a trial used": _sam(username="tri", email="t@x.com",
                             subscription_trial_used=True),
        "the alpha plan": _sam(username="alp", email="p@x.com", plan="alpha"),
        "not approved": _sam(username="wai", email="n@x.com", approved=False),
        "held as spam": _sam(username="spa", email="s@x.com", spam=True),
        "prepared in advance": _sam(username="pre", email="r@x.com",
                                    prefilled_handle="pre",
                                    prefilled_at=datetime.utcnow()),
        "older terms": _sam(username="old", email="o@x.com",
                            accepted_terms_version="1.0"),
        "let in before the switch": _sam(
            username="early", email="e@x.com",
            let_in_at=datetime(2025, 12, 31, 23, 0),
            approved_at=datetime(2025, 12, 31, 23, 0)),
    }
    for why, user in cases.items():
        assert free_period.offer_to_uninvited(user) is False, why
        assert _db.session.get(User, user.id).free_period_source is None, why
    # A declined letter for another X account changes nothing.
    other = _sam(username="other", email="x@x.com", twitter_id="9003",
                 twitter_handle="other")
    _db.session.add(CohortInvitation(
        cohort_id=cohort.id, code="g" * 32, x_handle="other", x_id="9003",
        declined_at=datetime.utcnow()))
    _db.session.commit()
    assert free_period.offer_to_uninvited(other) is True


def test_the_offer_is_for_accounts_that_arrive_after_the_switch(app_on):
    """UNINVITED_FREE_PERIOD_SINCE: accounts let in (or approved by hand)
    at or after it are offered the period; the others keep the subscribe
    page. Unset with the switch on, nobody is, and the app says so once
    at start."""
    from backend.utils import free_period
    app_on.config["UNINVITED_FREE_PERIOD_SINCE"] = ""
    unset = _sam(username="unset", email="u@x.com")
    assert free_period.offer_to_uninvited(unset) is False
    assert "UNINVITED_FREE_PERIOD_SINCE" in free_period.signup_config_warning(
        app_on.config)
    app_on.config["UNINVITED_FREE_PERIOD_SINCE"] = "not a date"
    assert free_period.offer_to_uninvited(unset) is False
    app_on.config["UNINVITED_FREE_PERIOD_SINCE"] = SWITCHED_ON
    assert free_period.signup_config_warning(app_on.config) is None
    assert free_period.offer_to_uninvited(unset) is True
    # Activated by hand after the switch (no let_in_at): offered.
    by_hand = _sam(username="hand", email="hd@x.com", let_in_at=None,
                   approved_at=datetime.utcnow())
    assert free_period.offer_to_uninvited(by_hand) is True
    # The moment's forms.
    assert free_period.parse_since("2026-12-20") == datetime(2026, 12, 20)
    assert free_period.parse_since("2026-12-20T10:00:00+01:00") == \
        datetime(2026, 12, 20, 9, 0)
    assert free_period.parse_since("2026-12-20T09:00:00Z") == \
        datetime(2026, 12, 20, 9, 0)
    assert free_period.parse_since(None) is None
    # Off: no warning whatever the moment.
    app_on.config["UNINVITED_FREE_PERIOD"] = False
    app_on.config["UNINVITED_FREE_PERIOD_SINCE"] = ""
    assert free_period.signup_config_warning(app_on.config) is None


def test_the_reflection_and_start_need_the_current_terms(app_on):
    sam = _sam()
    _me(app_on, sam)
    user = _db.session.get(User, sam.id)
    assert user.free_period_source == "signup"
    user.accepted_terms_version = "1.0"
    _db.session.commit()
    c = _client(app_on, user)
    for path in ("/api/free-period/reflection", "/api/free-period/start"):
        r = c.post(path, json={"mode": "text"})
        assert r.status_code == 403, path
        assert r.get_json()["code"] == "terms_not_accepted", path
    assert SignupReflection.query.count() == 0
    assert _db.session.get(User, sam.id).free_period_started_at is None


def test_the_waiting_list_holds_a_new_account_before_any_offer(app_on):
    """From OUTSIDE_TRIALS_HOLD_PER_DAY places in 24 hours a new account
    waits for the admin's approval at its first request: no offer, no
    thread, nothing that costs."""
    app_on.config["OUTSIDE_TRIALS_HOLD_PER_DAY"] = 1
    _sam(username="first", email="f@x.com")   # a place taken today
    new = User(username="new", approved=False, accepted_terms_version="x",
               plan="alpha", email="new@x.com")
    _db.session.add(new)
    _db.session.commit()
    c = _client(app_on, new)
    me = c.get("/api/dashboard/?profile=0").get_json()["user"]
    assert me["approved"] is False
    user = _db.session.get(User, new.id)
    assert user.approval_hold_at is not None
    assert user.free_period_source is None
    r = c.post("/api/free-period/reflection", json={"mode": "text"})
    assert r.status_code == 403
    assert SignupReflection.query.count() == 0
    assert Node.query.count() == 0


def test_an_invitation_accepted_before_the_start_takes_its_place(app_on):
    from backend.utils import free_period
    sam = _sam()
    _me(app_on, sam)
    user = _db.session.get(User, sam.id)
    assert user.free_period_source == "signup"
    assert free_period.take_over_for_invitation(user, 21)
    assert (user.free_period_source, user.free_period_days) == ("cohort", 21)
    started = _sam(username="go", email="g@x.com")
    _client(app_on, started).post("/api/free-period/start", json={})
    started = _db.session.get(User, started.id)
    assert started.free_period_source == "signup"
    assert not free_period.take_over_for_invitation(started, 21)


# ── The question's audio: one file, never a speech request ──────────────

def test_the_question_has_no_audio_until_the_file_is_there(
        app_on, tmp_path, monkeypatch):
    from backend.utils import audio_storage
    from backend.utils import signup_reflection as sr
    # Where the server keeps stored audio (an absolute path, resolved once
    # at start), not the working directory of the request.
    monkeypatch.setattr(audio_storage, "AUDIO_STORAGE_ROOT", tmp_path)
    assert sr.question_audio_path().is_absolute()
    assert str(sr.question_audio_path()).startswith(str(tmp_path))
    sam = _sam()
    c = _client(app_on, sam)
    qid = c.post("/api/free-period/reflection", json={"mode": "text"}).get_json()[
        "question_node_id"]
    assert c.get("/api/free-period/question.mp3").status_code == 404
    r = c.post(f"/api/nodes/{qid}/tts")
    assert r.status_code == 409
    assert r.get_json()["code"] == "question_audio_missing"
    assert _db.session.get(Node, qid).tts_task_status is None
    assert c.get(f"/api/nodes/{qid}/audio").status_code == 404

    path = sr.question_audio_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"ID3 question")
    url = f"/api/free-period/question.mp3?v={sr.audio_key()}"
    assert _me(app_on, sam)["free_period"]["question"]["audio"] == url
    got = c.get("/api/free-period/question.mp3")
    assert got.status_code == 200 and got.data == b"ID3 question"
    assert c.get(f"/api/nodes/{qid}/audio").get_json()["tts_url"] == url
    r = c.post(f"/api/nodes/{qid}/tts")
    assert r.status_code == 200 and r.get_json()["tts_url"] == url
    assert _db.session.get(Node, qid).tts_task_status is None
    # A new wording looks for another file.
    assert sr.audio_key("Another question?") != sr.audio_key()


# ── The email above 10 new accounts a day ───────────────────────────────

def test_the_email_counts_new_accounts_let_in_while_the_switch_is_on(app_on):
    from backend.utils import trial_alerts
    for i in range(11):
        _sam(username=f"u{i}", email=f"u{i}@x.com")
    sent = []
    summary = trial_alerts.check_trials_started(
        app_on.config, send_email=lambda **kw: sent.append(kw))
    assert summary["alerted"] is True and summary["accounts"] == 11
    assert sent[0]["accounts"] == 11 and sent[0]["alert_above"] == 10
    assert sent[0]["limit_usd"] == 30.0 and sent[0]["free_days"] == 14
    assert TrialAlert.query.count() == 1
    # Off: the trials started at Stripe, as before (none here).
    TrialAlert.query.delete()
    _db.session.commit()
    app_on.config["UNINVITED_FREE_PERIOD"] = False
    summary = trial_alerts.check_trials_started(
        app_on.config, send_email=lambda **kw: sent.append(kw))
    assert summary == {"status": "ok", "trials": 0, "alert_above": 10,
                       "alerted": False}
    assert len(sent) == 1


def test_the_new_accounts_email_names_no_account(app_on, monkeypatch):
    from backend.utils import email as email_mod
    captured = {}

    def fake_send(to, subject, text, html, ok, fail):
        captured.update(to=to, subject=subject, text=text, html=html)
    monkeypatch.setattr(email_mod, "_send", fake_send)
    email_mod.send_new_accounts_email(
        "admin@example.com", accounts=12, alert_above=10, hold_from=20,
        free_days=14, limit_usd=30.0, trials=0)
    assert captured["subject"] == "Loore: 12 new accounts in the last 24 hours"
    assert "12" in captured["text"] and "From 20" in captured["text"]
    assert "@" not in captured["text"].replace("admin@example.com", "")


def test_the_purge_takes_the_record(app_on):
    from backend.utils.signup_reflection import forget_for_purge
    sam = _sam()
    _client(app_on, sam).post("/api/free-period/reflection",
                              json={"mode": "text"})
    assert SignupReflection.query.count() == 1
    assert forget_for_purge(sam.id) == 1


# ── The cap before the start ────────────────────────────────────────────

def _opened(app):
    sam = _sam()
    qid = _client(app, sam).post(
        "/api/free-period/reflection", json={"mode": "text"}).get_json()[
        "question_node_id"]
    return _db.session.get(User, sam.id), qid


def _caps(caps):
    return None if caps is None else (caps.conversation, caps.reply,
                                      caps.thinking, caps.output)


def test_a_reply_before_the_start_has_the_length_cap(app_on):
    """A first reflection before the start: the conversation at most
    FIRST_REFLECTION_CONVERSATION_TOKENS, the visible reply at most
    FIRST_REFLECTION_REPLY_TOKENS, after FIRST_REFLECTION_THINKING_TOKENS
    of room to think (60,000, 4,000 and 28,000 by default); every other
    thread, and the same thread after the start, no cap."""
    from backend.utils import free_period
    user, qid = _opened(app_on)
    assert _caps(free_period.reflection_caps(user.id, qid)) == (
        60_000, 4_000, 28_000, 32_000)
    app_on.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 5_000
    app_on.config["FIRST_REFLECTION_REPLY_TOKENS"] = 0   # unset: default
    app_on.config["FIRST_REFLECTION_THINKING_TOKENS"] = 12_000
    assert _caps(free_period.reflection_caps(user.id, qid)) == (
        5_000, 4_000, 12_000, 16_000)
    elsewhere = Node(user_id=user.id, human_owner_id=user.id,
                     node_type="user", privacy_level="private")
    elsewhere.set_content("a thread of its own")
    _db.session.add(elsewhere)
    _db.session.commit()
    assert free_period.reflection_caps(user.id, elsewhere.id) is None
    _client(app_on, user).post("/api/free-period/start", json={})
    user = _db.session.get(User, user.id)
    assert free_period.reflection_caps(user.id, qid) is None


def test_a_reply_is_ended_at_a_sentence():
    from backend.utils.free_period import end_reply_cleanly
    short = "A short reply. It stays."
    assert end_reply_cleanly(short, 4_000) == short
    long_text = "One. Two sentences here! A third one goes on and on"
    # 6 tokens = 24 characters: up to the last sentence within them.
    assert end_reply_cleanly(long_text, 6) == "One. Two sentences here!"
    # Cut by the output ceiling, even when short: the last full sentence.
    assert end_reply_cleanly("Yes. And then the", 4_000,
                             truncated=True) == "Yes."
    # A closing quote stays with its sentence.
    assert end_reply_cleanly('He said "go." Then more text', 4) == \
        'He said "go."'
    # No sentence end at all: at a word, with an ellipsis.
    assert end_reply_cleanly("words without any end at all", 4) == \
        "words without…"


def test_a_write_that_would_take_the_conversation_over_the_cap_is_refused(
        app_on):
    """Only the conversation counts: the thread's prompt (here alone
    about 1,000 tokens, over the 400 set below) is not."""
    from backend.utils import free_period
    user, qid = _opened(app_on)
    app_on.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 400
    assert free_period.conversation_tokens(_db.session.get(Node, qid)) < 100
    small = _gate(app_on, user, "POST", "/api/nodes/",
                  json={"parent_id": qid, "content": "A short answer."})
    assert small is None
    body = _gate(app_on, user, "POST", "/api/nodes/",
                 json={"parent_id": qid, "content": "word " * 600})
    assert body["error"] == "free_period_not_started"
    assert body["reason"] == "first_reflection_limit"
    assert SignupReflection.query.filter_by(
        user_id=user.id).one().reflection_limit_at is not None
    # A thread already at the cap: no recording starts either.
    big = _write(user, qid, "x" * 4000)
    big.token_count = 1000
    _db.session.commit()
    body = _gate(app_on, user, "POST", "/api/drafts/streaming/init",
                 json={"parent_id": big.id})
    assert body["reason"] == "first_reflection_limit"


def test_an_entry_longer_than_the_apps_send_is_refused_before_the_start(
        app_on):
    """Before the start, one write in the uninvited first reflection is at
    most 100,000 characters (no long entry saved in parts there)."""
    user, qid = _opened(app_on)
    long_text = "a" * 100_001
    for path, body in (("/api/nodes/", {"parent_id": qid,
                                        "content": long_text}),
                       ("/api/voice/", {"parent_id": qid,
                                        "content": long_text}),
                       ("/api/drafts/", {"parent_id": qid,
                                         "content": long_text})):
        got = _gate(app_on, user, "POST", path, json=body)
        assert got["code"] == "first_reflection_entry_too_long", path
    assert _gate(app_on, user, "POST", "/api/nodes/",
                 json={"parent_id": qid, "content": "a" * 100_000}) is None


def test_an_invited_reflection_has_the_same_entry_size(real_app):  # noqa: F811
    """Any source: an invited person's first reflection before the start
    takes the same 100,000 characters per write."""
    from backend.tests.test_free_period_gate import _held
    mara, _root, opening = _held()
    got = _gate(real_app, mara, "POST", "/api/nodes/",
                json={"parent_id": opening.id, "content": "a" * 100_001})
    assert got["code"] == "first_reflection_entry_too_long"
    assert _gate(real_app, mara, "POST", "/api/nodes/",
                 json={"parent_id": opening.id, "content": "an answer"}) \
        is None


def test_every_path_that_adds_to_the_thread_keeps_to_the_cap(app_on):
    """Before the start, nothing grows a first reflection past its length
    cap: a write (text, a Voice turn's text), a recording saved as an
    entry with text of the client's, a recording's start; an edit cannot
    change an entry's text, and imports and other threads are closed.
    A recording's own transcript (a finalize, a save without text) is
    bounded by the recorded time."""
    from backend.models import Draft
    user, qid = _opened(app_on)
    app_on.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 400
    big = "word " * 600     # about 750 tokens
    draft = Draft(user_id=user.id, session_id="r" * 16, parent_id=qid,
                  content="", streaming_status="recording")
    _db.session.add(draft)
    _db.session.commit()
    save = f"/api/drafts/streaming/{draft.session_id}/save-as-node"
    for method, path, body in (
            ("POST", "/api/nodes/", {"parent_id": qid, "content": big}),
            ("POST", "/api/voice/", {"parent_id": qid, "content": big}),
            ("POST", save, {"content": big})):
        got = _gate(app_on, user, method, path, json=body)
        assert got["reason"] == "first_reflection_limit", path
    # Within the cap, or the recording's own transcript: open.
    assert _gate(app_on, user, "POST", save, json={"content": "short"}) is None
    assert _gate(app_on, user, "POST", save, json={}) is None
    assert _gate(app_on, user, "POST", save,
                 json={"content": "a" * 100_001})["code"] == \
        "first_reflection_entry_too_long"
    # An edit that changes the text, and an import: closed.
    first = _write(user, qid, "An answer.")
    assert _gate(app_on, user, "PUT", f"/api/nodes/{first.id}",
                 json={"content": big})["error"] == "free_period_not_started"
    assert _gate(app_on, user, "POST", "/api/import/confirm",
                 json={})["error"] == "free_period_not_started"


def test_a_recording_saved_without_text_is_measured_by_its_stored_text(
        app_on):
    """A finished recording's row can be written by the form's autosave
    (POST /api/drafts reaches a completed session's row), so a save of
    the recording as an entry without text of its own is measured by the
    text stored on the row: the same size limit and length cap as any
    write. A content that is present but not text is refused."""
    from backend.models import Draft
    user, qid = _opened(app_on)
    draft = Draft(user_id=user.id, session_id="s" * 16, parent_id=qid,
                  streaming_status="completed")
    draft.set_content("The transcript.")
    _db.session.add(draft)
    _db.session.commit()
    save = f"/api/drafts/streaming/{draft.session_id}/save-as-node"
    assert _gate(app_on, user, "POST", save, json={}) is None
    # The path exists: the autosave writes the completed session's row.
    r = _client(app_on, user).post("/api/drafts/", json={
        "parent_id": qid, "content": "word " * 600})
    assert r.status_code in (200, 201), r.get_json()
    _db.session.expire_all()
    stored = _db.session.get(Draft, draft.id).get_content()
    assert stored.startswith("word word")
    app_on.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 400
    got = _gate(app_on, user, "POST", save, json={})
    assert got["reason"] == "first_reflection_limit"
    app_on.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 60_000
    assert _gate(app_on, user, "POST", save, json={}) is None
    row = _db.session.get(Draft, draft.id)
    row.set_content("a" * 100_001)
    _db.session.commit()
    assert _gate(app_on, user, "POST", save, json={})["code"] == \
        "first_reflection_entry_too_long"
    for odd in (None, 5, ["text"]):
        got = _gate(app_on, user, "POST", save, json={"content": odd})
        assert got["code"] == "first_reflection_content_not_text", odd


def test_no_reply_once_the_conversation_is_over_the_cap(app_on):
    """The second check, where the reply is asked for (and again when its
    task runs): content that reached the thread by any path, over the
    cap, gets no reply after the turn that crossed it."""
    from backend.utils import free_period
    user, qid = _opened(app_on)
    app_on.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 400
    w1 = _write(user, qid, "A first answer.")
    r1 = Node(user_id=user.id, human_owner_id=user.id, parent_id=w1.id,
              node_type="llm", llm_task_status="completed",
              privacy_level="private", ai_usage="chat")
    r1.set_content("A reply.")
    _db.session.add(r1)
    _db.session.commit()
    # A write that takes the conversation far over the cap (as if a path
    # had missed the gate): its own reply still comes, as the crossing
    # turn's does.
    crossing = _write(user, r1.id, "word " * 2000)
    crossing.token_count = 2_500
    _db.session.commit()
    assert free_period.reply_allowed(user, crossing.id)
    r2 = Node(user_id=user.id, human_owner_id=user.id, parent_id=crossing.id,
              node_type="llm", llm_task_status="completed",
              privacy_level="private", ai_usage="chat")
    r2.set_content("The closing reply.")
    _db.session.add(r2)
    _db.session.commit()
    after = _write(user, r2.id, "One more.")
    assert not free_period.reply_allowed(user, after.id)
    # The usual limit's settings unchanged: with a larger cap it would come.
    app_on.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 60_000
    assert free_period.reply_allowed(user, after.id)


def test_an_invited_reflection_has_the_length_cap_with_the_switch_off(
        real_app):  # noqa: F811
    """Peter, 2026-12-11: "the length cap needs to be there for both
    invited and not invited people", also with UNINVITED_FREE_PERIOD
    off."""
    from backend.tests.test_free_period_gate import _held
    from backend.utils import free_period
    assert not real_app.config.get("UNINVITED_FREE_PERIOD")
    mara, _root, opening = _held()
    assert _caps(free_period.reflection_caps(mara.id, opening.id)) == (
        60_000, 4_000, 28_000, 32_000)
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 300
    assert _gate(real_app, mara, "POST", "/api/nodes/",
                 json={"parent_id": opening.id,
                       "content": "An ordinary answer."}) is None
    body = _gate(real_app, mara, "POST", "/api/nodes/",
                 json={"parent_id": opening.id, "content": "word " * 400})
    assert body["reason"] == "first_reflection_limit"
    # After the start: no cap.
    _client(real_app, mara).post("/api/free-period/start", json={})
    mara = _db.session.get(User, mara.id)
    assert free_period.reflection_caps(mara.id, opening.id) is None


def test_recorded_time_counts_from_the_earlier_start(app_on):
    """An invitation that takes over an uninvited period not started:
    the minutes recorded since the earlier of the two starts count."""
    from backend.utils import free_period
    user, qid = _opened(app_on)
    record = SignupReflection.query.filter_by(user_id=user.id).one()
    record.created_at = datetime(2026, 12, 1, 10, 0)
    founder = User(username="founder", approved=True, is_admin=True)
    _db.session.add(founder)
    _db.session.flush()
    cohort = Cohort(name="December", owner_user_id=founder.id, free_days=14)
    _db.session.add(cohort)
    _db.session.flush()
    inv = CohortInvitation(cohort_id=cohort.id, code="h" * 32,
                           x_handle="sam", user_id=user.id,
                           claimed_at=datetime(2026, 12, 5, 10, 0))
    _db.session.add(inv)
    _db.session.commit()
    refl = free_period.FirstReflection(qid, "q", inv)
    assert free_period._recorded_since(user, refl) == datetime(
        2026, 12, 1, 10, 0)
    record.created_at = datetime(2026, 12, 9, 10, 0)
    _db.session.commit()
    assert free_period._recorded_since(user, refl) == datetime(
        2026, 12, 5, 10, 0)
    # The uninvited record alone: its own start.
    own = free_period.FirstReflection(qid, "q", record)
    assert free_period._recorded_since(user, own) == datetime(
        2026, 12, 9, 10, 0)
