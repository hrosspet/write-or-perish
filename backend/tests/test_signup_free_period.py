"""The free period for people who sign up uninvited (Peter, 2026-12-11:
"The same rule for everyone", then the same day: "uninvited users should
get the decision to start free period right after they sign up. The cost
of the first reflection is not that high in expectation, but it should
count towards their free limit"), and the length cap of a first
reflection before the start ("the length cap needs to be there for both
invited and not invited people"), which since that change applies to the
invited person's.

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
    _client, _gate, _held, real_app,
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


def _started(app, **kw):
    """sam, offered the period at the first request and started it."""
    sam = _sam(**kw)
    r = _client(app, sam).post("/api/free-period/start", json={})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["free_period"]["state"] == "running"
    _db.session.expire_all()
    return _db.session.get(User, sam.id)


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
    # The question's routes are closed to it, as any other.
    for path in ("/api/free-period/reflection",
                 "/api/free-period/question/dismiss"):
        r = c.post(path, json={"mode": "text"})
        assert r.status_code == 402, path
        assert r.get_json()["error"] == "no_subscription", path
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


# ── Before the start: the dialog, nothing else ──────────────────────────

def test_the_first_request_offers_the_period_and_nothing_before_it(app_on):
    """Right after sign-up and the terms: the dialog that starts the
    period. No first reflection, no question, nothing made and nothing
    that costs before the start."""
    sam = _sam()
    me = _me(app_on, sam)
    fp = me["free_period"]
    assert fp["state"] == "not_started"
    assert fp["source"] == "signup"
    assert fp["days"] == 14
    assert fp["paths"] == {"letter": None, "start": None, "reflection": None}
    assert fp["question"]["text"].startswith(QUESTION_START)
    assert fp["question"]["pending"] is False
    user = _db.session.get(User, sam.id)
    assert user.free_period_source == "signup"
    assert user.free_period_started_at is None
    from backend.utils import free_period
    assert free_period.first_reflection(user) is None
    # Held like an invited person before the start: no subscribe page,
    # the dialog's code everywhere else, the question's routes included.
    c = _client(app_on, sam)
    assert c.get("/api/updates").get_json()["error"] == \
        "free_period_not_started"
    for method, path in (("POST", "/api/free-period/reflection"),
                         ("POST", "/api/free-period/question/dismiss"),
                         ("GET", "/api/free-period/question.mp3"),
                         ("POST", "/api/nodes/")):
        r = c.open(path, method=method, json={"mode": "text",
                                              "content": "x"})
        assert r.status_code == 402, path
        assert r.get_json()["error"] == "free_period_not_started", path
    assert SignupReflection.query.count() == 0
    assert Node.query.count() == 0
    assert APICostLog.query.count() == 0
    # GET /api/free-period: no letter, no first reflection.
    body = c.get("/api/free-period").get_json()
    assert body["reflection"]["letter_path"] is None
    assert body["reflection"]["open"] is None


def test_the_refusal_before_the_start_names_no_letter_for_the_uninvited(app_on):
    """The 402 ``free_period_not_started`` an uninvited person gets before
    the start says nothing of a letter or a first reflection (they have
    neither): the request gate's, the question's route's and the
    subscription gate's payload alike. An invited person's sentence is
    unchanged."""
    from backend.utils import free_period
    from backend.utils.subscriptions import subscription_required_payload
    uninvited = "Start your free period to open Loore."
    sam = _sam()
    _me(app_on, sam)
    sam = _db.session.get(User, sam.id)
    assert free_period.before_start(sam)
    c = _client(app_on, sam)
    for method, path in (("GET", "/api/updates"),
                         ("POST", "/api/free-period/reflection"),
                         ("POST", "/api/nodes/")):
        r = c.open(path, method=method, json={"mode": "text",
                                              "content": "x"})
        assert r.status_code == 402, path
        assert r.get_json() == {"error": "free_period_not_started",
                                "message": uninvited}, path
    assert subscription_required_payload(sam)["message"] == uninvited


def test_the_refusal_before_the_start_is_unchanged_for_the_invited(real_app):  # noqa: F811
    from backend.utils import free_period
    from backend.utils.subscriptions import subscription_required_payload
    invited = ("Start your free period to open the rest of Loore. Your "
               "letter and your first reflection stay open.")
    mara, _root, _opening = _held()
    assert free_period.before_start(mara)
    assert _gate(real_app, mara, "GET", "/api/updates") == {
        "error": "free_period_not_started", "message": invited}
    assert subscription_required_payload(mara)["message"] == invited
    assert free_period.not_started_message(None) == invited


# ── After the start: the question, once ─────────────────────────────────

def test_after_the_start_the_question_is_pending_once(app_on):
    user = _started(app_on)
    fp = _me(app_on, user)["free_period"]
    assert fp["state"] == "running"
    assert "paths" not in fp
    assert fp["question"]["pending"] is True
    assert fp["question"]["node_id"] is None
    # The rest of Loore is open.
    assert _client(app_on, user).get("/api/updates").status_code == 200


def test_answering_makes_an_ordinary_thread_with_no_model_call(app_on):
    from backend.models import NodeContextArtifact
    from backend.utils import signup_reflection as sr
    user = _started(app_on)
    c = _client(app_on, user)
    r = c.post("/api/free-period/reflection", json={"mode": "voice"})
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    qid, rid = body["question_node_id"], body["reflection_node_id"]
    assert body["open"] == {"text": f"/node/{qid}",
                            "voice": f"/voice?parent={qid}"}
    assert body["free_period"]["question"]["pending"] is False
    root = _db.session.get(Node, rid)
    question = _db.session.get(Node, qid)
    # Voice's own thread: its prompt, the person's, as Voice makes one.
    assert root.get_prompt_key() == "voice"
    assert root.privacy_level == "private"
    assert (root.human_owner_id, root.user_id) == (user.id, user.id)
    assert NodeContextArtifact.query.filter_by(
        node_id=rid, artifact_type="prompt").count() == 1
    assert question.parent_id == rid and question.node_type == "llm"
    assert question.llm_task_status == "completed"
    assert question.get_content() == sr.QUESTION
    # No model call and no speech request.
    assert APICostLog.query.count() == 0
    assert question.tts_task_status is None
    assert Node.query.filter(Node.llm_task_status.in_(
        ["pending", "processing"])).count() == 0
    # A second press opens the same thread.
    again = c.post("/api/free-period/reflection", json={"mode": "text"})
    assert again.status_code == 200
    assert again.get_json()["reflection_node_id"] == rid
    assert SignupReflection.query.count() == 1
    fp = _me(app_on, user)["free_period"]
    assert fp["question"] == {"text": sr.QUESTION, "audio": None,
                              "node_id": qid, "pending": False}
    # A thread deleted since does not bring the question back.
    root = _db.session.get(Node, rid)
    root.deleted_at = datetime.utcnow()
    _db.session.commit()
    assert _me(app_on, user)["free_period"]["question"]["pending"] is False
    # Text mode's own thread for an answer in text.
    other = _started(app_on, username="tx", email="tx@x.com")
    rid = _client(app_on, other).post(
        "/api/free-period/reflection", json={"mode": "text"}).get_json()[
        "reflection_node_id"]
    assert _db.session.get(Node, rid).get_prompt_key() == "textmode"


def test_the_thread_is_inside_the_period_with_no_first_reflection_limits(
        app_on):
    """Nothing of the before-the-start limits: no length cap, no turn
    limit, tools as in any thread; its replies count toward the period's
    ceiling, which counts from the start."""
    from backend.tasks.llm_completion import _first_reflection_caps
    from backend.utils import free_period, spend
    from backend.utils.session_helpers import TOOLLESS_PROMPT_KEYS
    user = _started(app_on)
    c = _client(app_on, user)
    body = c.post("/api/free-period/reflection", json={"mode": "text"}).get_json()
    qid, rid = body["question_node_id"], body["reflection_node_id"]
    assert free_period.reflection_caps(user.id, qid) is None
    assert _first_reflection_caps(user.id, qid) is None
    assert _db.session.get(Node, rid).get_prompt_key() not in \
        TOOLLESS_PROMPT_KEYS
    assert free_period.before_start(_db.session.get(User, user.id)) is False
    # The request gate lets anything through, a long or public write in
    # the thread included: the period runs.
    from backend.utils.subscriptions import refuse_not_let_in
    user = _db.session.get(User, user.id)
    with app_on.test_request_context(
            "/api/nodes/", method="POST",
            json={"parent_id": qid, "content": "a" * 100_001,
                  "privacy_level": "public"}):
        assert refuse_not_let_in(user) is None
    assert spend.trial_ceiling_start(user) == user.free_period_started_at
    assert spend.trial_limit_usd(user, app_on.config) == 30.0


def test_not_now_skips_the_question_for_good(app_on):
    user = _started(app_on)
    c = _client(app_on, user)
    r = c.post("/api/free-period/question/dismiss", json={})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["free_period"]["question"]["pending"] is False
    record = SignupReflection.query.filter_by(user_id=user.id).one()
    assert record.dismissed_at is not None
    assert record.reflection_node_id is None
    assert Node.query.count() == 0
    assert _me(app_on, user)["free_period"]["question"]["pending"] is False
    # A second press changes nothing.
    assert c.post("/api/free-period/question/dismiss", json={}).status_code \
        == 200
    assert c.post("/api/free-period/question/dismiss",
                  data="x").status_code == 400


def test_no_ai_means_the_dialog_then_no_question(app_on):
    """An account set to No AI: the dialog as for anyone, then no question
    (no model may hold the conversation)."""
    sam = _sam(default_ai_usage="none")
    fp = _me(app_on, sam)["free_period"]
    assert fp["state"] == "not_started"
    assert fp["paths"] == {"letter": None, "start": None, "reflection": None}
    assert fp["question"]["pending"] is False
    user = _started(app_on, username="noai", email="na@x.com",
                    default_ai_usage="none")
    assert _me(app_on, user)["free_period"]["question"]["pending"] is False
    r = _client(app_on, user).post("/api/free-period/reflection",
                                   json={"mode": "text"})
    assert r.status_code == 403
    assert r.get_json()["code"] == "ai_usage_none"
    assert Node.query.count() == 0


# ── Start and end ───────────────────────────────────────────────────────

def test_start_runs_fourteen_days_with_no_card_trial_after(app_on):
    from backend.utils import spend
    user = _started(app_on)
    assert user.free_period_source == "signup"
    assert user.free_period_ends_at - user.free_period_started_at == \
        timedelta(days=14)
    me = _me(app_on, user)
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
    user = _started(app_on)
    user.free_period_started_at = datetime.utcnow() - timedelta(days=15)
    user.free_period_ends_at = datetime.utcnow() - timedelta(days=1)
    _db.session.commit()
    c = _client(app_on, user)
    r = c.get("/api/updates")
    assert r.status_code == 402
    assert r.get_json()["error"] == "no_subscription"
    me = _me(app_on, user)
    assert me["free_period"]["state"] == "ended"
    assert me["free_period"]["question"]["pending"] is False
    assert me["subscription"]["trial_available"] is False
    assert c.post("/api/free-period/reflection",
                  json={"mode": "text"}).get_json()["error"] == \
        "no_subscription"
    # Never offered again.
    from backend.utils import free_period
    assert free_period.offer_to_uninvited(user) is False


def test_turning_the_switch_off_ends_no_running_period(app_on):
    from backend.utils import free_period
    started = _started(app_on)
    waiting = _sam(username="wait", email="w@example.com")
    _me(app_on, waiting)
    app_on.config["UNINVITED_FREE_PERIOD"] = False
    started = _db.session.get(User, started.id)
    assert free_period.state(started) == "running"
    assert _client(app_on, started).get("/api/updates").status_code == 200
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


def test_the_start_needs_the_current_terms(app_on):
    sam = _sam()
    _me(app_on, sam)
    user = _db.session.get(User, sam.id)
    assert user.free_period_source == "signup"
    user.accepted_terms_version = "1.0"
    _db.session.commit()
    r = _client(app_on, user).post("/api/free-period/start", json={})
    assert r.status_code == 403
    assert r.get_json()["code"] == "terms_not_accepted"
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
    r = c.post("/api/free-period/start", json={})
    assert r.status_code in (403, 409)
    assert _db.session.get(User, new.id).free_period_started_at is None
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
    started = _started(app_on, username="go", email="g@x.com")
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
    user = _started(app_on)
    c = _client(app_on, user)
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
    assert _me(app_on, user)["free_period"]["question"]["audio"] == url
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
    # Nothing is paid before the start: no first reflection to pay for.
    assert "first reflection" not in captured["text"]
    assert "Nothing is paid by Loore before they start." in captured["text"]


def test_the_purge_takes_the_record(app_on):
    from backend.utils.signup_reflection import forget_for_purge
    user = _started(app_on)
    _client(app_on, user).post("/api/free-period/reflection",
                               json={"mode": "text"})
    assert SignupReflection.query.count() == 1
    assert forget_for_purge(user.id) == 1


# ── The length cap of an invited person's first reflection ──────────────
# Peter, 2026-12-11: "the length cap needs to be there for both invited and
# not invited people"; since the same day's change an uninvited person has
# no first reflection before the start, so these run on an invited one's,
# with UNINVITED_FREE_PERIOD off (it does not depend on it).

def _caps(caps):
    return None if caps is None else (caps.conversation, caps.reply,
                                      caps.thinking, caps.output)


def test_an_invited_reflection_has_the_length_cap_with_the_switch_off(
        real_app):  # noqa: F811
    """The conversation at most FIRST_REFLECTION_CONVERSATION_TOKENS, the
    visible reply at most FIRST_REFLECTION_REPLY_TOKENS, after
    FIRST_REFLECTION_THINKING_TOKENS of room to think (60,000, 4,000 and
    28,000 by default); every other thread, and the same thread after the
    start, no cap."""
    from backend.utils import free_period
    assert not real_app.config.get("UNINVITED_FREE_PERIOD")
    mara, _root, opening = _held()
    assert _caps(free_period.reflection_caps(mara.id, opening.id)) == (
        60_000, 4_000, 28_000, 32_000)
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 5_000
    real_app.config["FIRST_REFLECTION_REPLY_TOKENS"] = 0   # unset: default
    real_app.config["FIRST_REFLECTION_THINKING_TOKENS"] = 12_000
    assert _caps(free_period.reflection_caps(mara.id, opening.id)) == (
        5_000, 4_000, 12_000, 16_000)
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 300
    assert _gate(real_app, mara, "POST", "/api/nodes/",
                 json={"parent_id": opening.id,
                       "content": "An ordinary answer."}) is None
    body = _gate(real_app, mara, "POST", "/api/nodes/",
                 json={"parent_id": opening.id, "content": "word " * 400})
    assert body["reason"] == "first_reflection_limit"
    elsewhere = Node(user_id=mara.id, human_owner_id=mara.id,
                     node_type="user", privacy_level="private")
    elsewhere.set_content("a thread of its own")
    _db.session.add(elsewhere)
    _db.session.commit()
    assert free_period.reflection_caps(mara.id, elsewhere.id) is None
    # After the start: no cap.
    _client(real_app, mara).post("/api/free-period/start", json={})
    mara = _db.session.get(User, mara.id)
    assert free_period.reflection_caps(mara.id, opening.id) is None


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
        real_app):  # noqa: F811
    """Only the conversation counts: the thread's prompt node is not."""
    from backend.utils import free_period
    mara, _root, opening = _held()
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 400
    assert free_period.conversation_tokens(opening) < 100
    small = _gate(real_app, mara, "POST", "/api/nodes/",
                  json={"parent_id": opening.id, "content": "A short answer."})
    assert small is None
    body = _gate(real_app, mara, "POST", "/api/nodes/",
                 json={"parent_id": opening.id, "content": "word " * 600})
    assert body["error"] == "free_period_not_started"
    assert body["reason"] == "first_reflection_limit"
    inv = CohortInvitation.query.filter_by(user_id=mara.id).one()
    assert inv.reflection_limit_at is not None
    # A thread already at the cap: no recording starts either.
    big = _write(mara, opening.id, "x" * 4000)
    big.token_count = 1000
    _db.session.commit()
    body = _gate(real_app, mara, "POST", "/api/drafts/streaming/init",
                 json={"parent_id": big.id})
    assert body["reason"] == "first_reflection_limit"


def test_an_entry_longer_than_the_apps_send_is_refused_before_the_start(
        real_app):  # noqa: F811
    """Before the start, one write in a first reflection is at most
    100,000 characters (no long entry saved in parts there)."""
    mara, _root, opening = _held()
    long_text = "a" * 100_001
    for path, body in (("/api/nodes/", {"parent_id": opening.id,
                                        "content": long_text}),
                       ("/api/voice/", {"parent_id": opening.id,
                                        "content": long_text}),
                       ("/api/drafts/", {"parent_id": opening.id,
                                         "content": long_text})):
        got = _gate(real_app, mara, "POST", path, json=body)
        assert got["code"] == "first_reflection_entry_too_long", path
    assert _gate(real_app, mara, "POST", "/api/nodes/",
                 json={"parent_id": opening.id, "content": "a" * 100_000}) \
        is None


def test_every_path_that_adds_to_the_thread_keeps_to_the_cap(
        real_app):  # noqa: F811
    """Before the start, nothing grows a first reflection past its length
    cap: a write (text, a Voice turn's text), a recording saved as an
    entry with text of the client's, a recording's start; an edit cannot
    change an entry's text, and imports and other threads are closed.
    A recording's own transcript (a finalize, a save without text) is
    bounded by the recorded time."""
    from backend.models import Draft
    mara, _root, opening = _held()
    qid = opening.id
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 400
    big = "word " * 600     # about 750 tokens
    draft = Draft(user_id=mara.id, session_id="r" * 16, parent_id=qid,
                  content="", streaming_status="recording")
    _db.session.add(draft)
    _db.session.commit()
    save = f"/api/drafts/streaming/{draft.session_id}/save-as-node"
    for method, path, body in (
            ("POST", "/api/nodes/", {"parent_id": qid, "content": big}),
            ("POST", "/api/voice/", {"parent_id": qid, "content": big}),
            ("POST", save, {"content": big})):
        got = _gate(real_app, mara, method, path, json=body)
        assert got["reason"] == "first_reflection_limit", path
    # Within the cap, or the recording's own transcript: open.
    assert _gate(real_app, mara, "POST", save,
                 json={"content": "short"}) is None
    assert _gate(real_app, mara, "POST", save, json={}) is None
    assert _gate(real_app, mara, "POST", save,
                 json={"content": "a" * 100_001})["code"] == \
        "first_reflection_entry_too_long"
    # An edit that changes the text, and an import: closed.
    first = _write(mara, qid, "An answer.")
    assert _gate(real_app, mara, "PUT", f"/api/nodes/{first.id}",
                 json={"content": big})["error"] == "free_period_not_started"
    assert _gate(real_app, mara, "POST", "/api/import/confirm",
                 json={})["error"] == "free_period_not_started"


def test_a_recording_saved_without_text_is_measured_by_its_stored_text(
        real_app):  # noqa: F811
    """A finished recording's row can be written by the form's autosave
    (POST /api/drafts reaches a completed session's row), so a save of
    the recording as an entry without text of its own is measured by the
    text stored on the row: the same size limit and length cap as any
    write. A content that is present but not text is refused."""
    from backend.models import Draft
    mara, _root, opening = _held()
    qid = opening.id
    mara.accepted_terms_version = TERMS
    mara.accepted_terms_at = datetime.utcnow()
    _db.session.commit()
    draft = Draft(user_id=mara.id, session_id="s" * 16, parent_id=qid,
                  streaming_status="completed")
    draft.set_content("The transcript.")
    _db.session.add(draft)
    _db.session.commit()
    save = f"/api/drafts/streaming/{draft.session_id}/save-as-node"
    assert _gate(real_app, mara, "POST", save, json={}) is None
    # The path exists: the autosave writes the completed session's row.
    r = _client(real_app, mara).post("/api/drafts/", json={
        "parent_id": qid, "content": "word " * 600})
    assert r.status_code in (200, 201), r.get_json()
    _db.session.expire_all()
    stored = _db.session.get(Draft, draft.id).get_content()
    assert stored.startswith("word word")
    mara = _db.session.get(User, mara.id)
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 400
    got = _gate(real_app, mara, "POST", save, json={})
    assert got["reason"] == "first_reflection_limit"
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 60_000
    assert _gate(real_app, mara, "POST", save, json={}) is None
    row = _db.session.get(Draft, draft.id)
    row.set_content("a" * 100_001)
    _db.session.commit()
    assert _gate(real_app, mara, "POST", save, json={})["code"] == \
        "first_reflection_entry_too_long"
    for odd in (None, 5, ["text"]):
        got = _gate(real_app, mara, "POST", save, json={"content": odd})
        assert got["code"] == "first_reflection_content_not_text", odd


def _reply(user, parent_id, text):
    node = Node(user_id=user.id, human_owner_id=user.id, parent_id=parent_id,
                node_type="llm", llm_task_status="completed",
                privacy_level="private", ai_usage="chat")
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


def test_no_reply_once_the_conversation_is_over_the_cap(
        real_app):  # noqa: F811
    """The second check, where the reply is asked for (and again when its
    task runs): content that reached the thread by any path, over the
    cap, gets no reply after the turn that crossed it."""
    from backend.utils import free_period
    mara, _root, opening = _held()
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 400
    w1 = _write(mara, opening.id, "A first answer.")
    r1 = _reply(mara, w1.id, "A reply.")
    # A write that takes the conversation far over the cap (as if a path
    # had missed the gate): its own reply still comes, as the crossing
    # turn's does.
    crossing = _write(mara, r1.id, "word " * 2000)
    crossing.token_count = 2_500
    _db.session.commit()
    assert free_period.reply_allowed(mara, crossing.id)
    r2 = _reply(mara, crossing.id, "The closing reply.")
    after = _write(mara, r2.id, "One more.")
    assert not free_period.reply_allowed(mara, after.id)
    # The usual limit's settings unchanged: with a larger cap it would come.
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 60_000
    assert free_period.reply_allowed(mara, after.id)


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


def test_repeated_billed_failures_stop_before_the_start(
        real_app):  # noqa: F811
    from backend.utils import free_period
    mara, _root, opening = _held()
    write = _write(mara, opening.id)
    # Failures that cost nothing (an outage, a 429, a spend-limit refusal)
    # never count, however many.
    for _ in range(free_period.MAX_FAILED_REPLIES + 2):
        _failed_reply(mara, write.id)
        _failed_reply(mara, write.id, cost=0)
    assert free_period.reply_allowed(mara, write.id)
    for i in range(free_period.MAX_FAILED_REPLIES):
        assert free_period.reply_allowed(mara, write.id), i
        _failed_reply(mara, write.id, cost=120_000)
    assert not free_period.reply_allowed(mara, write.id)
