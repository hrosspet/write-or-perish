"""First letters' reading record (COHORT_V1; utils/letter_tracking,
routes/letter_tracking): what the server records in the routes that know,
what the letter page may send and what it may not, the reflection's
signals, the founder's timeline and line, the days after the first
reflection by the Activity tab's own measure, deletion, and that nothing
anyone wrote reaches an event or the founder.

The app, the people and the helpers are test_cohort's (peter is the
founder, mara the invited person, ben and chidi other X accounts, eve
without X). In-memory SQLite, no model call.
"""
import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event

from backend.models import (
    APICostLog, CohortInvitation, LetterEvent, Node,
)
from backend.tests.test_cohort import (  # noqa: F401 - fixtures
    LETTER, X_IDS, _answer, _assets, _claim, _client, _cohort, _db, _inv,
    _reflect, _stubs, _user, _x_sign_in, app, fr_calls, notices,
)
from backend.tests.test_cohort import _invite as _cohort_invite
from backend.tests.test_payments_gate import (  # noqa: F401 - fixture
    _client as _real_client, real_app,
)

SECRET = "MARA-WROTE-THIS-SENTINEL"
LINKED = ("I read [your thread](https://twitter.com/Mara/status/42/?s=1) and "
          "[a note](#note-feeds). See https://www.example.org/page/.")


def _invite(app, cohort_id, **kw):
    """An invitation without a first message made ahead: the person's
    model writes it at the press (utils/first_reflection.run_opening), so
    the opening is a reply of that press, as these tests read it."""
    kw.setdefault("first_message", None)
    return _cohort_invite(app, cohort_id, **kw)


@pytest.fixture
def tapp(app):
    from backend.routes.letter_tracking import letter_tracking_bp
    app.register_blueprint(letter_tracking_bp, url_prefix="/api")
    return app


def _events(code=None, kind=None):
    q = LetterEvent.query
    if code:
        q = q.filter_by(invitation_id=_inv(code).id)
    if kind:
        q = q.filter_by(kind=kind)
    return q.order_by(LetterEvent.at, LetterEvent.id).all()


def _post(client, code, events, raw=None):
    body = raw if raw is not None else json.dumps({"events": events})
    return client.post(f"/api/invitation/{code}/events", data=body,
                       content_type="text/plain;charset=UTF-8")


def _signal(client, node_id, kind, **extra):
    return client.post("/api/cohort/reflection/signals",
                       json={"node_id": node_id, "kind": kind, **extra})


def _timeline(app, cid, code):
    r = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(code).id}/timeline")
    assert r.status_code == 200, r.get_json()
    return r.get_json()


# ── The flag and who may read ───────────────────────────────────────────

def test_with_the_flag_off_every_route_is_absent(tapp):
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    iid = _inv(code).id
    tapp.config["COHORT_V1"] = False
    anon = tapp.test_client()
    assert _post(anon, code, [{"kind": "visit",
                               "detail": {"device": "phone"}}]
                 ).status_code == 404
    m = _client(tapp, "mara")
    assert m.get("/api/cohort/reflection/tracking?node=1").status_code == 404
    assert _signal(m, 1, "draft_started").status_code == 404
    p = _client(tapp, "peter")
    assert p.get(f"/api/admin/cohorts/{cid}/letter-tracking").status_code == 404
    assert p.get(f"/api/admin/cohorts/{cid}/invitations/{iid}/timeline"
                 ).status_code == 404
    # The routes that record do so only with the flag on.
    anon.get(f"/api/invitation/{code}")
    assert LetterEvent.query.count() == 0


def test_only_the_cohorts_founder_reads_the_timeline(tapp):
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    iid = _inv(code).id
    path = f"/api/admin/cohorts/{cid}/invitations/{iid}/timeline"
    assert tapp.test_client().get(path).status_code == 401
    assert _client(tapp, "ben").get(path).status_code == 403
    eve = _user("eve")
    eve.is_admin = True
    _db.session.commit()
    # Another admin: not his cohort, as if it did not exist.
    assert _client(tapp, "eve").get(path).status_code == 404
    assert _client(tapp, "eve").get(
        f"/api/admin/cohorts/{cid}/letter-tracking").status_code == 404
    other = _invite(tapp, _cohort(tapp), handle="ben")
    assert _client(tapp, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(other).id}/timeline"
    ).status_code == 404
    assert _client(tapp, "peter").get(path).status_code == 200


# ── What the server records ─────────────────────────────────────────────

def test_the_server_records_the_steps_it_knows(tapp, notices):
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    anon = tapp.test_client()
    anon.get(f"/api/invitation/{code}")
    # The founder's own openings are not recorded.
    _client(tapp, "peter").get(f"/api/invitation/{code}")
    (opened,) = _events(code)
    assert (opened.kind, opened.reader) == ("opened", "signed_out")
    assert opened.detail == {"state": "open"}

    # Sign in with X from the letter, as the invited account.
    client, _ = _x_sign_in(tapp, code, X_IDS["mara"], "mara")
    kinds = [(e.kind, e.reader) for e in _events(code)]
    assert kinds[1:] == [("sign_in_started", "signed_out"),
                         ("signed_in", "invited")]
    client.get(f"/api/invitation/{code}")
    assert client.post("/api/cohort/claim", json={"code": code}
                       ).status_code == 200
    # Accepting again records nothing more.
    client.post("/api/cohort/claim", json={"code": code})
    r = client.post("/api/cohort/reflection/start", json={"mode": "text"})
    assert r.status_code == 202
    client.post("/api/cohort/reflection/start", json={"mode": "text"})
    kinds = [(e.kind, e.reader, e.detail) for e in _events(code)][3:]
    assert kinds == [
        ("opened", "invited", {"state": "open"}),
        ("accepted", "invited", None),
        ("reflection_start", "invited", {"mode": "text", "how": "new"}),
        ("reflection_start", "invited", {"mode": "text", "how": "going"}),
    ]

    # Someone else signs in from another letter; that one is declined.
    other = _invite(tapp, cid, handle="chidi")
    _x_sign_in(tapp, other, "960", "zed")
    assert [(e.kind, e.reader) for e in _events(other)] == [
        ("sign_in_started", "signed_out"), ("signed_in", "other")]
    c = _client(tapp, "chidi")
    assert c.post(f"/api/invitation/{other}/decline").status_code == 200
    assert _events(other)[-1].kind == "declined"
    assert _events(other)[-1].reader == "invited"


# ── The letter page's endpoint ──────────────────────────────────────────

def test_the_page_sends_its_events_and_only_allowed_ones_are_kept(tapp):
    cid = _cohort(tapp)
    _assets(tapp, {"notes": {"feeds": {"kind": "note", "items": [
        {"text": "an archive", "href": "https://archive.example/x"}]}}})
    code = _invite(tapp, cid, letter=LINKED)
    anon = tapp.test_client()
    r = _post(anon, code, [
        {"kind": "visit", "detail": {"device": "phone", "from": "t.co",
                                     "ua": "Mozilla/5.0", "ip": "1.2.3.4"}},
        {"kind": "preview_shown", "detail": {"link": "x.com/mara/status/42"},
         "ago": 5000},
        {"kind": "note_opened", "detail": {"note": "feeds"}},
        {"kind": "link_clicked", "detail": {"link": "example.org/page",
                                            "where": "letter"}},
        {"kind": "link_clicked", "detail": {"link": "archive.example/x",
                                            "where": "card"}},
        {"kind": "quotes_seen", "detail": {"seen": 3, "of": 7}},
        {"kind": "quotes_more", "detail": {"via": "arrow"}},
        {"kind": "read_to", "detail": {"part": "cover", "pct": 80}},
        {"kind": "visible", "detail": {"seconds": 95}},
        # Refused: kinds the server records, unknown kinds, links that are
        # not this letter's, notes it does not name, bad numbers, a device
        # that is not one of the two words, the choice signed out.
        {"kind": "accepted"},
        {"kind": "opened", "detail": {"state": "open"}},
        {"kind": "keystroke", "detail": {"text": SECRET}},
        {"kind": "preview_shown", "detail": {"link": "evil.example/" + SECRET}},
        {"kind": "link_clicked", "detail": {"link": SECRET}},
        {"kind": "note_opened", "detail": {"note": "other"}},
        {"kind": "quotes_seen", "detail": {"seen": 9, "of": 7}},
        {"kind": "read_to", "detail": {"part": "everything", "pct": 50}},
        {"kind": "read_to", "detail": {"part": "opening", "pct": 101}},
        {"kind": "visible", "detail": {"seconds": True}},
        {"kind": "visit", "detail": {"device": "iPhone 15 Pro"}},
        {"kind": "choice", "detail": {"button": "voice"}},
    ])
    assert r.status_code == 204 and r.data == b""
    assert r.headers["Cache-Control"] == "no-store"
    kept = _events(code)
    assert [e.kind for e in kept] == [
        "preview_shown", "visit", "note_opened", "link_clicked",
        "link_clicked", "quotes_seen", "quotes_more", "read_to", "visible"]
    by_kind = {e.kind: e for e in kept}
    assert by_kind["visit"].detail == {"device": "phone", "from": "t.co"}
    assert by_kind["visit"].reader == "signed_out"
    # "ago": the time it happened, not the request's.
    assert by_kind["preview_shown"].at < by_kind["visit"].at
    assert SECRET not in json.dumps([e.detail for e in LetterEvent.query])


def test_the_endpoint_answers_the_same_whatever_it_is_sent(tapp, monkeypatch):
    from backend.utils import letter_tracking as lt
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    anon = tapp.test_client()
    visit = {"kind": "visit", "detail": {"device": "computer"}}
    answers = [
        _post(anon, "no-such-code-at-all", [visit]),
        _post(anon, code, None, raw="not json"),
        _post(anon, code, None, raw=json.dumps({"events": [visit]})
              + " " * lt.MAX_BODY_BYTES),
        _post(anon, code, [visit] * (lt.MAX_BATCH_EVENTS + 1)),
        _post(anon, code, None, raw=json.dumps([visit])),
    ]
    for r in answers:
        assert (r.status_code, r.data) == (204, b"")
    assert LetterEvent.query.count() == 0
    # The founder's own reading is not recorded.
    _post(_client(tapp, "peter"), code, [visit])
    assert LetterEvent.query.count() == 0
    # The cap: nobody can fill the table, the state changes still count.
    monkeypatch.setattr(lt, "MAX_EVENTS_PER_INVITATION", 3)
    _post(anon, code, [visit] * 5)
    assert LetterEvent.query.count() == 3
    anon.get(f"/api/invitation/{code}")
    assert LetterEvent.query.count() == 3
    _claim(tapp, "mara", code)
    assert _events(code)[-1].kind == "accepted"


def test_a_link_counts_only_in_the_parts_the_reader_may_read(tapp):
    """As for the cards (utils/cohort.letter_texts_for): the private part's
    links are this letter's only for the account that accepted it, so an
    event naming one is kept from it and from nobody else. The answer is
    the same 204 either way."""
    cid = _cohort(tapp)
    _assets(tapp, {"notes": {"hidden": {"kind": "note", "items": [
        {"text": "a page", "href": "https://card.example/in-private"}]}}})
    code = _invite(tapp, cid, letter="See https://public.example/a.",
                   private=("Only for you: https://private.example/b and "
                            "[this](#note-hidden)."))
    events = [{"kind": "link_clicked", "detail": {"link": link}}
              for link in ("public.example/a", "private.example/b",
                           "card.example/in-private")]
    events.append({"kind": "note_opened", "detail": {"note": "hidden"}})
    anon = tapp.test_client()
    for client in (anon, _client(tapp, "ben"), _client(tapp, "mara")):
        r = _post(client, code, events)
        assert (r.status_code, r.data) == (204, b"")
    # Signed out, someone else, and the invited account before accepting.
    assert [(e.reader, e.detail["link"]) for e in _events(code)] == [
        ("signed_out", "public.example/a"), ("other", "public.example/a"),
        ("invited", "public.example/a")]
    _claim(tapp, "mara", code)
    _post(_client(tapp, "mara"), code, events)
    assert [e.detail.get("link") or e.detail.get("note")
            for e in _events(code)[4:]] == [
        "public.example/a", "private.example/b", "card.example/in-private",
        "hidden"]
    # Once accepted the letter is not served at its link: a signed-out
    # reader meets none of its links.
    _post(anon, code, events)
    assert len(_events(code)) == 8


def test_the_pages_own_note_counts_where_the_letter_has_a_part_for_the_person(tapp):
    """The note on the letter page's own line before the part written for
    the person (A.218) is never in the letter's text: its opening is kept
    for a letter with that part, and refused for one without it (the page
    shows neither the line nor its note there)."""
    from backend.utils import letter_tracking as lt
    cid = _cohort(tapp)
    with_part = _invite(tapp, cid, opening=(
        "Dear @mara,\n\n[Reflection](#note-reflection) helps."))
    without = _invite(tapp, cid, handle="ben", letter="   ",
                      opening="Dear @ben, [Reflection](#note-reflection).")
    opened = [{"kind": "note_opened", "detail": {"note": lt.PREPARED_NOTE}},
              {"kind": "note_opened", "detail": {"note": "reflection"}}]
    anon = tapp.test_client()
    for code in (with_part, without):
        r = _post(anon, code, opened)
        assert (r.status_code, r.data) == (204, b"")
    assert [e.detail["note"] for e in _events(with_part)] == [
        "prepared", "reflection"]
    assert [e.detail["note"] for e in _events(without)] == ["reflection"]


def test_after_the_founders_reopen_the_line_says_so(tapp):
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    _claim(tapp, "mara", code)
    assert _client(tapp, "mara").post(
        f"/api/invitation/{code}/decline").status_code == 200
    line = _timeline(tapp, cid, code)["summary"]
    assert (line["chose"], line["reopened"]) == ("decline", False)
    r = _client(tapp, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(code).id}/reopen")
    assert r.status_code == 200, r.get_json()
    # The line says how it stands now; the record keeps when.
    tl = _timeline(tapp, cid, code)
    assert (tl["summary"]["chose"], tl["summary"]["reopened"]) == (
        None, True)
    (reopened,) = [e for e in tl["events"] if e["kind"] == "reopened"]
    assert (reopened["reader"], reopened["visit"]) == ("founder", None)
    # She goes on: the record keeps all of it, the line her latest choice.
    _post(_client(tapp, "mara"), code, [
        {"kind": "choice", "detail": {"button": "text", "verb": "reflect"}}])
    tl = _timeline(tapp, cid, code)
    assert (tl["summary"]["chose"], tl["summary"]["reopened"]) == (
        "text", False)
    assert [e["kind"] for e in tl["events"]][-4:] == [
        "accepted", "declined", "reopened", "choice"]


def test_the_choice_at_the_end_is_the_invited_accounts(tapp):
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    _claim(tapp, "mara", code)
    choice = {"kind": "choice", "detail": {"button": "voice",
                                           "verb": "reflect"}}
    _post(_client(tapp, "ben"), code, [choice])
    assert _events(code, "choice") == []
    _post(_client(tapp, "mara"), code, [choice])
    (e,) = _events(code, "choice")
    assert (e.reader, e.detail) == ("invited",
                                    {"button": "voice", "verb": "reflect"})


def test_preview_keys_are_made_as_the_page_makes_them():
    from backend.utils.letter_tracking import preview_key
    assert preview_key("https://www.twitter.com/SomeOne/status/1/?s=20#x") \
        == "x.com/someone/status/1"
    assert preview_key("https://mobile.x.com/A") == "x.com/a"
    assert preview_key("https://Example.com/Path/") == "example.com/Path"
    assert preview_key("http://example.com") == "example.com"
    for bad in ("mailto:a@b.c", "#note-x", "/relative", None, "javascript:x"):
        assert preview_key(bad) is None


# ── The reflection's signals ────────────────────────────────────────────

def test_reflection_signals_only_from_the_persons_own_reflection(tapp):
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    _claim(tapp, "mara", code)
    m = _client(tapp, "mara")
    started = _reflect(tapp)
    opening = _db.session.get(Node, started["opening_node_id"])
    opening.llm_task_status = "completed"
    _db.session.commit()
    reply = _answer(tapp, "mara", opening.id, "A reply.")
    elsewhere = _answer(tapp, "mara", None, "Another thread.")
    tracking = lambda c, n: c.get(  # noqa: E731
        f"/api/cohort/reflection/tracking?node={n}").get_json()["tracking"]
    assert tracking(m, opening.id) is True
    assert tracking(m, reply) is True
    assert tracking(m, elsewhere) is False
    assert tracking(m, "x") is False
    assert tracking(_client(tapp, "ben"), opening.id) is False

    for kind in ("reply_heard", "recording_started", "draft_started"):
        assert _signal(m, opening.id, kind, text=SECRET).status_code == 204
    _signal(m, elsewhere, "draft_started")
    _signal(m, reply, "keystroke")
    _signal(m, reply, "accepted")
    _signal(_client(tapp, "ben"), opening.id, "draft_started")
    signals = [e for e in _events(code)
               if e.kind in ("reply_heard", "recording_started",
                             "draft_started")]
    # No time, no node: the turn of hers they came before (one write so
    # far in the thread, so her second).
    assert [(e.kind, e.reader, e.detail, e.at) for e in signals] == [
        ("reply_heard", "invited", {"turn": 2}, None),
        ("recording_started", "invited", {"turn": 2}, None),
        ("draft_started", "invited", {"turn": 2}, None)]
    assert not [e for e in _events(code) if e.kind in ("keystroke",)]


# ── Nothing anyone wrote reaches an event or the founder ────────────────

def test_nothing_of_a_nodes_content_reaches_an_event_or_the_founder(tapp):
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    _claim(tapp, "mara", code)
    m = _client(tapp, "mara")
    started = _reflect(tapp, mode="text")
    opening = _db.session.get(Node, started["opening_node_id"])
    opening.set_content(f"Loore asks. {SECRET}")
    opening.llm_task_status = "completed"
    _db.session.commit()
    reply = _answer(tapp, "mara", opening.id, f"My answer. {SECRET}")
    voiced = _db.session.get(Node, reply)
    voiced.audio_original_url = f"/media/{SECRET}.webm"
    _db.session.commit()
    # Everything that records, with the secret offered wherever a client
    # could put it.
    offered = {"link": SECRET, "note": SECRET, "from": SECRET,
               "device": SECRET, "text": SECRET}
    _post(m, code, [{"kind": k, "detail": offered}
                    for k in ("visit", "preview_shown", "note_opened",
                              "link_clicked", "choice")])
    _post(m, code, [{"kind": "visit", "detail": {"device": "phone",
                                                 "from": "x.com",
                                                 "text": SECRET}}])
    for kind in ("reply_heard", "recording_started", "draft_started"):
        _signal(m, reply, kind, content=SECRET, detail={"text": SECRET})
    m.get(f"/api/invitation/{code}")

    statements = []

    def capture(conn, cursor, statement, params, context, many):
        statements.append(statement)
    engine = _db.engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        timeline = _timeline(tapp, cid, code)
        lines = _client(tapp, "peter").get(
            f"/api/admin/cohorts/{cid}/letter-tracking").get_json()
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    stored = json.dumps([(e.kind, e.reader, e.detail) for e in
                         LetterEvent.query])
    assert SECRET not in stored
    assert SECRET not in json.dumps(timeline)
    assert SECRET not in json.dumps(lines)
    # The founder's routes never read a node's content, its transcript or
    # its audio path.
    for statement in statements:
        lowered = statement.lower()
        assert "node.content" not in lowered, statement
        assert "node.audio_original_url," not in lowered, statement
        assert "draft" not in lowered, statement
    # And the event table has no column for any of it.
    assert set(LetterEvent.__table__.columns.keys()) == {
        "id", "invitation_id", "at", "kind", "reader", "detail"}
    r = timeline["reflection"]
    assert (r["writes"], r["voice"], r["replies"]) == (1, 1, 1)


# ── The timeline and the line ───────────────────────────────────────────

def test_the_timeline_has_visits_and_the_line_says_how_it_went(tapp, notices):
    cid = _cohort(tapp)
    code = _invite(tapp, cid, letter=LINKED)
    anon = tapp.test_client()
    anon.get(f"/api/invitation/{code}")
    _post(anon, code, [
        {"kind": "visit", "detail": {"device": "phone", "from": "t.co"}},
        {"kind": "read_to", "detail": {"part": "personal", "pct": 60}},
        {"kind": "read_to", "detail": {"part": "cover", "pct": 90}},
        {"kind": "preview_shown", "detail": {"link": "x.com/mara/status/42"}},
        {"kind": "preview_shown", "detail": {"link": "x.com/mara/status/42"}},
        {"kind": "visible", "detail": {"seconds": 100}},
        {"kind": "visible", "detail": {"seconds": 20}},
    ])
    client, _ = _x_sign_in(tapp, code, X_IDS["mara"], "mara")
    client.get(f"/api/invitation/{code}")
    _post(client, code, [
        {"kind": "visit", "detail": {"device": "phone", "from": "x.com"}},
        {"kind": "read_to", "detail": {"part": "private", "pct": 100}},
        {"kind": "visible", "detail": {"seconds": 200}},
    ])
    client.post("/api/cohort/claim", json={"code": code})
    _post(client, code, [{"kind": "choice", "detail": {"button": "voice",
                                                       "verb": "reflect"}}])
    tl = _timeline(tapp, cid, code)
    v1, v2 = tl["visits"]
    assert (v1["reader"], v1["device"], v1["from"], v1["seconds"]) == (
        "signed_out", "phone", "t.co", 120)
    assert v1["read_to"] == {"part": "cover", "pct": 90}
    assert (v2["reader"], v2["from"], v2["seconds"]) == ("invited",
                                                         "x.com", 200)
    events = [(e["kind"], e["visit"]) for e in tl["events"]]
    assert events == [("preview_shown", 1), ("preview_shown", 1),
                      ("sign_in_started", 1), ("signed_in", None),
                      ("accepted", 2), ("choice", 2)]
    s = tl["summary"]
    assert s["opened"] == 2
    assert s["opened_by"] == {"signed_out": 1, "invited": 1, "other": 0}
    assert s["read_to"] == {"part": "private", "pct": 100}
    assert s["seconds"] == {"signed_out": 120, "invited": 200, "other": 0}
    assert s["sign_in"] == {"started": 1, "invited": True, "other": 0}
    assert s["chose"] == "voice" and s["previews"] == 1
    assert s["writes"] is None and tl["reflection"] is None
    assert tl["after_reflection"] is None
    lines = _client(tapp, "peter").get(
        f"/api/admin/cohorts/{cid}/letter-tracking").get_json()["summaries"]
    assert lines[str(_inv(code).id)] == s


def test_the_turns_are_counted_from_the_threads_rows(tapp):
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    _claim(tapp, "mara", code)
    started = _reflect(tapp, mode="voice") if _user(
        "mara").has_voice_mode else _reflect(tapp)
    opening = _db.session.get(Node, started["opening_node_id"])
    opening.llm_task_status = "completed"
    _db.session.commit()
    first = _answer(tapp, "mara", opening.id, "One.")
    second_reply = Node(user_id=opening.user_id, human_owner_id=_user(
        "mara").id, parent_id=first, node_type="llm",
        llm_task_status="failed", privacy_level="private")
    _db.session.add(second_reply)
    _db.session.commit()
    gone = _answer(tapp, "mara", first, "Two, deleted.")
    _db.session.get(Node, gone).deleted_at = datetime.utcnow()
    _db.session.commit()
    r = _timeline(tapp, cid, code)["reflection"]
    assert (r["writes"], r["voice"], r["replies"], r["failed_replies"]) == (
        1, 0, 1, 1)
    assert [t["by"] for t in r["turns"]] == ["loore", "person", "loore"]
    # The thread deleted by its writer: no turns, no times.
    root = _db.session.get(Node, _inv(code).reflection_node_id)
    root.deleted_at = datetime.utcnow()
    _db.session.commit()
    r = _timeline(tapp, cid, code)["reflection"]
    assert r["thread_gone"] is True and r["turns"] == [] and r["writes"] == 0


def test_the_line_counts_turns_as_the_limit_does_and_reads_the_setting(tapp):
    """The Beta walk of 2026-12-12: the row said "6 turns" beside a limit
    of 5. It counted every write, the answer to "are you ready?" included,
    which the limit does not count. The line's turns are the limit's own
    count, and the limit is the setting's while it applies."""
    from backend.utils import free_period
    tapp.config["FIRST_REFLECTION_TURNS"] = 3
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    _claim(tapp, "mara", code)
    started = _reflect(tapp)
    opening = _db.session.get(Node, started["opening_node_id"])
    opening.llm_task_status = "completed"
    _db.session.commit()
    parent = _answer(tapp, "mara", opening.id, "Yes, I am ready.")
    for text in ("One.", "Two.", "Three."):
        parent = _answer(tapp, "mara", parent, text)
    mara = _user("mara")
    assert mara.free_period_source and mara.free_period_started_at is None
    assert free_period.reflection_usage(mara).turns == 3
    s = _timeline(tapp, cid, code)["summary"]
    assert (s["writes"], s["turns"], s["turn_limit"]) == (4, 3, 3)
    # Once the period started, the limit no longer applies: no limit.
    mara.free_period_started_at = datetime.utcnow()
    mara.free_period_ends_at = datetime.utcnow() + timedelta(days=14)
    _db.session.commit()
    s = _timeline(tapp, cid, code)["summary"]
    assert (s["turns"], s["turn_limit"]) == (3, None)


def test_the_days_after_the_reflection_use_the_activity_tabs_measure(tapp):
    from backend.utils.activity import active_days_of, user_day_counts
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    _claim(tapp, "mara", code)
    started = _reflect(tapp)
    mara = _user("mara")
    inv = _inv(code)
    day0 = datetime(2026, 12, 1, 20, 0)
    inv.reflection_started_at = day0
    # The thread's prompt and opening, made on that day too.
    for nid in (started["reflection_node_id"], started["opening_node_id"]):
        _db.session.get(Node, nid).created_at = day0
    _db.session.commit()

    def write(at, voice=False):
        n = Node(user_id=mara.id, human_owner_id=mara.id, node_type="user",
                 privacy_level="private", created_at=at)
        n.set_content("words")
        if voice:
            n.audio_original_url = "/media/a.webm"
        _db.session.add(n)

    def ask(at):
        _db.session.add(APICostLog(user_id=mara.id, model_id="gpt-5",
                                   request_type="conversation",
                                   created_at=at, cost_microdollars=1))
    write(day0 + timedelta(hours=1))          # the reflection's own day
    write(day0 + timedelta(days=1), voice=True)
    ask(day0 + timedelta(days=1, hours=1))
    ask(day0 + timedelta(days=3))
    write(day0 + timedelta(days=15))          # past the fourteen days
    imported = Node(user_id=mara.id, human_owner_id=mara.id,
                    node_type="user", origin="twitter",
                    privacy_level="private",
                    created_at=day0 + timedelta(days=5))
    _db.session.add(imported)
    _db.session.commit()

    from backend.utils.letter_tracking import after_reflection
    after = after_reflection(inv, now=day0 + timedelta(days=4))
    assert after["from"] == "2026-12-02" and after["days"] == 14
    assert after["days_passed"] == 4
    assert (after["active_days"], after["writes"], after["asks"],
            after["voice"]) == (2, 1, 2, 1)
    assert [d["later"] for d in after["strip"]][:5] == [
        False, False, False, False, True]
    assert after["username"] == "mara"
    # The Activity tab's own functions give the same.
    start = datetime(2026, 12, 2)
    w, a, v = user_day_counts(mara.id, start, start + timedelta(days=14))
    assert len(active_days_of(w, a)) == after["active_days"]
    tl = _timeline(tapp, cid, code)
    assert tl["after_reflection"]["active_days"] == 2


# ── Deletion ────────────────────────────────────────────────────────────

def test_the_record_goes_with_the_invited_account_and_the_invitation(tapp):
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    unclaimed = _invite(tapp, cid, handle="chidi")
    kept = _invite(tapp, cid, handle="ben")
    anon = tapp.test_client()
    for c in (code, unclaimed, kept):
        anon.get(f"/api/invitation/{c}")
    _claim(tapp, "mara", code)
    assert len(_events(code)) == 2
    from backend.utils.account_deletion import delete_identity
    counts, _after = delete_identity(_user("mara").id, notify=False,
                                     reserve_handles=False)
    _db.session.commit()
    assert counts["letter_event"] == 2
    assert _events(code) == []
    # An invitation made for an account (its X id) and not accepted yet.
    counts, _after = delete_identity(_user("chidi").id, notify=False,
                                     reserve_handles=False)
    _db.session.commit()
    assert counts["letter_event"] == 1 and _events(unclaimed) == []
    # The invitation itself deleted: its events go with it.
    assert len(_events(kept)) == 1
    _db.session.delete(_inv(kept))
    _db.session.commit()
    assert LetterEvent.query.count() == 0
    assert CohortInvitation.query.count() == 2


# ── After the review ────────────────────────────────────────────────────

def test_signals_go_with_their_turn_and_times_are_to_the_minute(tapp):
    """A signal keeps no time, only the turn it came before; a turn's time
    reaches the founder to the minute: nothing tells how long a turn took
    to say or type."""
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    _claim(tapp, "mara", code)
    m = _client(tapp, "mara")
    started = _reflect(tapp)
    # The press, not read from the clock: it stands in the record with its
    # seconds, and at some moments they were the ones looked for below.
    _inv(code).reflection_started_at = datetime(2026, 12, 7, 10, 4, 3)
    opening = _db.session.get(Node, started["opening_node_id"])
    opening.llm_task_status = "completed"
    opening.created_at = datetime(2026, 12, 7, 10, 5, 42, 123456)
    _db.session.commit()
    _signal(m, opening.id, "reply_heard")
    _signal(m, opening.id, "recording_started")
    reply = _answer(tapp, "mara", opening.id, "One.")
    _db.session.get(Node, reply).created_at = datetime(
        2026, 12, 7, 10, 9, 17, 500000)
    _db.session.commit()
    _signal(m, reply, "draft_started")
    r = _timeline(tapp, cid, code)["reflection"]
    assert r["turns"] == [
        {"at": "2026-12-07T10:05:00Z", "by": "loore", "failed": False},
        {"at": "2026-12-07T10:09:00Z", "by": "person", "n": 1,
         "voice": False, "signals": ["reply_heard", "recording_started"]},
    ]
    assert r["next_turn"] == {"n": 2, "signals": ["draft_started"]}
    assert "signals" not in r
    # Nor anywhere else in the record: every time in it is one set above.
    assert r["started_at"] == "2026-12-07T10:04:03Z"
    text = json.dumps(r)
    assert "2026-12-07T10:05:42" not in text and "2026-12-07T10:09:17" not in text
    assert "123456" not in text and "500000" not in text
    assert all(e.at is None for e in _events(code)
               if e.kind in ("reply_heard", "recording_started",
                             "draft_started"))


def test_a_first_message_made_ahead_counts_from_the_press(tapp):
    """The first message made ahead at the invitation (utils/
    first_reflection) is Loore's first turn when she opened it, not when
    it was made; the press records reflection_start as before."""
    cid = _cohort(tapp)
    code = _cohort_invite(tapp, cid)
    inv = _inv(code)
    made = _db.session.get(Node, inv.reflection_reply_node_id)
    made.created_at = datetime(2026, 12, 1, 9, 0)
    _db.session.commit()
    _claim(tapp, "mara", code)
    started = _reflect(tapp, mode="text")
    assert started["opening_node_id"] == made.id
    _reflect(tapp, mode="text")
    kinds = [(e.kind, e.detail) for e in _events(code)
             if e.kind == "reflection_start"]
    assert kinds == [("reflection_start", {"mode": "text", "how": "new"}),
                     ("reflection_start", {"mode": "text", "how": "going"})]
    _answer(tapp, "mara", made.id, "One.")
    r = _timeline(tapp, cid, code)["reflection"]
    begun = _inv(code).reflection_started_at.replace(second=0, microsecond=0)
    assert r["turns"][0] == {"at": begun.isoformat() + "Z", "by": "loore",
                             "failed": False}
    assert r["writes"] == 1 and r["replies"] == 1


def test_nothing_is_recorded_once_the_invitation_is_closed(tapp):
    cid = _cohort(tapp)
    code = _invite(tapp, cid)
    _claim(tapp, "mara", code)
    started = _reflect(tapp)
    anon = tapp.test_client()
    visit = [{"kind": "visit", "detail": {"device": "phone", "from": "t.co"}},
             {"kind": "visible", "detail": {"seconds": 40}}]
    before = len(_events(code))
    r = _client(tapp, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(code).id}/close")
    assert r.status_code == 200
    anon.get(f"/api/invitation/{code}")
    assert _post(anon, code, visit).status_code == 204
    m = _client(tapp, "mara")
    m.get(f"/api/invitation/{code}")
    _post(m, code, visit)
    _signal(m, started["opening_node_id"], "recording_started")
    assert len(_events(code)) == before

    # Closed because the account that accepted it was deleted.
    other = _invite(tapp, cid, handle="chidi")
    _claim(tapp, "chidi", other)
    from backend.utils.account_deletion import delete_identity
    delete_identity(_user("chidi").id, notify=False, reserve_handles=False)
    _db.session.commit()
    anon.get(f"/api/invitation/{other}")
    _post(anon, other, visit)
    assert _events(other) == []


def test_the_record_leaves_the_activity_tabs_place_alone(real_app):
    """The real app's touch_last_seen hook: the letter page's events and
    the reflection's signals keep last_seen_at current but never become
    "where they last were"."""
    from backend.models import Cohort, User
    real_app.config["COHORT_V1"] = True
    real_app.config["PAYMENTS_ENABLED"] = False
    mara = User(username="mara", approved=True, accepted_terms_version="x",
                default_ai_usage="chat")
    founder = User(username="peter", approved=True, is_admin=True,
                   accepted_terms_version="x")
    _db.session.add_all([mara, founder])
    _db.session.commit()
    cohort = Cohort(name="December letters", owner_user_id=founder.id)
    _db.session.add(cohort)
    _db.session.commit()
    code = "C" * 32
    _db.session.add(CohortInvitation(cohort_id=cohort.id, code=code))
    long_ago = datetime.utcnow() - timedelta(minutes=30)
    mara.last_seen_at, mara.last_seen_path = long_ago, "/api/voice"
    _db.session.commit()
    mara_id = mara.id
    body = json.dumps({"events": [{"kind": "visit",
                                   "detail": {"device": "phone"}}]})

    def place(send):
        user = _db.session.get(User, mara_id)
        user.last_seen_at = long_ago
        _db.session.commit()
        send(_real_client(real_app, user))
        _db.session.expire_all()
        user = _db.session.get(User, mara_id)
        return user.last_seen_path, user.last_seen_at > long_ago

    assert place(lambda c: c.post(
        f"/api/invitation/{code}/events", data=body,
        content_type="text/plain")) == ("/api/voice", True)
    assert place(lambda c: c.post(
        "/api/cohort/reflection/signals",
        json={"node_id": 1, "kind": "draft_started"})) == ("/api/voice", True)
    assert place(lambda c: c.get(
        "/api/cohort/reflection/tracking?node=1")) == ("/api/voice", True)
    # The hook itself is on: the letter's own page is a place.
    assert place(lambda c: c.get(f"/api/invitation/{code}")) == (
        f"/api/invitation/{code}", True)
    assert LetterEvent.query.filter_by(kind="visit").count() == 1
