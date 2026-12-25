"""The Intentions page's buttons (routes/intentions.py; the contract is
docs/INTRODUCTIONS.md, "Server interface"): "This is mine", "Delete" with
its undo, and publishing one intention.

The real app through test_introductions' fixture. The person and what they
want are made up.
"""
import pytest

from backend.models import (
    DeletedIntention, Node, ShareDraft, User, UserArtifact,
)
from backend.tests.test_introductions import (  # noqa: F401 - fixtures
    _ann, _client, _db, _stranger, app as intro_app, model, real_app,
)
from backend.utils import intention_entries as ie

API = "/api/intentions"
DOC = """# Endorsed
## Make the repair café run without me
*held since 2025-01-02 — active*
It should open on a Saturday when I am away.
- in their words: "QUOTE-SENTINEL"
- 2026-03-01: NOTE-SENTINEL

# Inferred
## Be a beginner in front of people
*noticed 2026-02-01 — inferred, unconfirmed*
They keep starting what they can't do yet.
- noticed from the pottery course

## Keep one evening for nobody
*inferred, unconfirmed*
An evening without a plan.
"""
CAFE = "Make the repair café run without me"
BEGINNER = "Be a beginner in front of people"
EVENING = "Keep one evening for nobody"
CAFE_TEXT = f"{CAFE}\n\nIt should open on a Saturday when I am away."


@pytest.fixture
def app(intro_app):  # noqa: F811
    intro_app.config["SHARE_V1"] = True
    return intro_app


def _write(user, text, **kw):
    row = UserArtifact(**{
        "user_id": user.id, "kind": "intentions", "title": "Intentions",
        "generated_by": "claude-opus-5.5", "tokens_used": 900,
        "ai_usage": "chat", **kw})
    row.set_content(text)
    _db.session.add(row)
    _db.session.commit()
    return row


def _text(user):
    return UserArtifact.latest_for(user.id, "intentions").get_content()


@pytest.fixture
def ann(app):
    user = _ann(app, public_sharing_enabled=True)
    _write(user, DOC)
    return user


class Page:
    """The page as one browser tab holds it."""

    def __init__(self, app, user):
        self.browser = _client(app, user)
        self.state = self.client.get(API).get_json()

    @property
    def client(self):
        # The fixture's app context outlives a request, and with it the
        # user flask_login loaded for the last one.
        from flask import g
        g.pop("_login_user", None)
        return self.browser

    def entry(self, name, nth=0):
        return [e for e in self.state["entries"] if e["name"] == name][nth]

    def names(self, kind):
        return [e["name"] for e in self.state["entries"]
                if e["kind"] == kind]

    def _done(self, answer, status=200):
        assert answer.status_code == status, answer.get_json()
        body = answer.get_json()
        if status == 200:
            self.state = body
        return body

    def press(self, what, name, status=200, nth=0, **body):
        key = self.entry(name, nth)["key"]
        return self._done(self.client.post(
            f"{API}/entries/{key}/{what}", json=body), status)

    def undo(self, deleted, status=200):
        return self._done(self.client.post(
            f"{API}/deleted/{deleted['id']}/restore"), status)

    def take_back(self, share_id, status=200):
        return self._done(self.client.delete(
            f"{API}/published/{share_id}"), status)


# ── Who has it ──────────────────────────────────────────────────────────

def test_the_switch_and_who_may_use_it(app, ann):
    assert _client(app, ann).get(API).status_code == 200
    assert _stranger(app).get(API).status_code == 401
    other = _ann(app, "ben", listed=False)
    assert _client(app, other).get(API).status_code == 404
    app.config["INTRODUCTIONS_V1"] = False
    assert _client(app, ann).get(API).status_code == 404
    assert _stranger(app).get(API).status_code == 404
    key = ie.parse(DOC)[1].key
    for method, path in (("post", f"entries/{key}/endorse"),
                         ("post", f"entries/{key}/delete"),
                         ("post", f"entries/{key}/publish"),
                         ("post", f"entries/{key}/keep"),
                         ("post", "deleted/1/restore"),
                         ("delete", "published/1")):
        answer = getattr(_client(app, ann), method)(f"{API}/{path}")
        assert answer.status_code == 404, path
    assert _text(ann) == DOC


def test_the_page_before_there_is_a_list(app):
    page = Page(app, _ann(app))
    assert page.state["artifact"] is None and page.state["entries"] == []


def test_what_the_page_gets(app, ann):
    page = Page(app, ann)
    state = page.state
    assert state["artifact"]["content"] == DOC
    assert state["artifact"]["version_number"] == 1
    assert [(e["name"], e["kind"]) for e in state["entries"]] == [
        (CAFE, "endorsed"), (BEGINNER, "inferred"), (EVENING, "inferred")]
    assert state["entries"][0]["text"] == CAFE_TEXT
    assert state["entries"][0]["published"] is None
    # An inferred one has nothing to publish.
    assert set(state["entries"][1]) == {"key", "name", "kind"}
    assert state["publishing"] == {"refusal": None, "max_chars": 2000}
    assert state["published_apart"] == []


# ── "This is mine" and "Delete" ─────────────────────────────────────────

def test_this_is_mine_is_the_persons_own_edit(app, ann):
    page = Page(app, ann)
    page.press("endorse", BEGINNER)
    assert page.names("endorsed") == [CAFE, BEGINNER]
    assert page.names("inferred") == [EVENING]
    assert "*noticed 2026-02-01 — active*" in _text(ann)
    row = UserArtifact.latest_for(ann.id, "intentions")
    assert (row.generated_by, row.tokens_used, row.ai_usage) == (
        "user", 0, "chat")
    assert UserArtifact.version_count(ann.id, "intentions") == 2
    from backend.utils.intentions_versions import protected_version
    assert protected_version(ann.id).id == row.id


def test_delete_and_undo(app, ann):
    page = Page(app, ann)
    deleted = page.press("delete", BEGINNER)["deleted"]
    assert page.names("inferred") == [EVENING]
    assert "pottery" not in _text(ann)
    row = DeletedIntention.query.one()
    assert row.id == deleted["id"] and row.user_id == ann.id
    assert row.get_entry()["name"] == BEGINNER
    page.undo(deleted)
    assert _text(ann) == DOC
    assert DeletedIntention.query.count() == 0
    # Undone already, in another tab: nothing more to do.
    assert page.undo(deleted, 409)["code"] == "content_changed"
    assert _text(ann) == DOC


def test_an_undo_after_another_change_keeps_it(app, ann):
    page = Page(app, ann)
    deleted = page.press("delete", BEGINNER)["deleted"]
    page.press("endorse", EVENING)
    page.undo(deleted)
    assert page.names("endorsed") == [CAFE, EVENING]
    assert page.names("inferred") == [BEGINNER]


def test_nobody_elses_delete_can_be_undone(app, ann):
    deleted = Page(app, ann).press("delete", BEGINNER)["deleted"]
    ben = _ann(app, "ben")
    _write(ben, "# Endorsed\n")
    Page(app, ben).undo(deleted, 409)
    assert _text(ben) == "# Endorsed\n"
    assert DeletedIntention.query.count() == 1


def test_an_endorsed_one_has_neither_button(app, ann):
    page = Page(app, ann)
    page.press("endorse", CAFE, 409)
    page.press("delete", CAFE, 409)
    assert _text(ann) == DOC


# ── An older copy of the page ───────────────────────────────────────────

def test_two_tabs(app, ann):
    one, two = Page(app, ann), Page(app, ann)
    one.press("endorse", BEGINNER)
    # The same entry, gone from Inferred: refused, nothing saved.
    before = _text(ann)
    assert two.press("delete", BEGINNER, 409)["code"] == "content_changed"
    assert _text(ann) == before
    assert DeletedIntention.query.count() == 0
    # Another entry, as it was: done, and the first tab's change is kept.
    two.press("delete", EVENING)
    assert two.names("endorsed") == [CAFE, BEGINNER]
    assert two.names("inferred") == []


def test_an_entry_that_only_looks_alike_is_not_touched(app, ann):
    page = Page(app, ann)
    # A conversation rewrote it: the same name, another sentence.
    changed = DOC.replace("They keep starting what they can't do yet.",
                          "They stopped starting things.")
    _write(ann, changed, generated_by="claude-opus-5.5", tokens_used=0)
    for what in ("endorse", "delete"):
        assert page.press(what, BEGINNER, 409)["code"] == "content_changed"
    assert _text(ann) == changed
    assert UserArtifact.version_count(ann.id, "intentions") == 2


def test_an_in_place_edit_is_seen(app, ann):
    """A tick on the artifacts page changes the text under the same id."""
    page = Page(app, ann)
    row = UserArtifact.latest_for(ann.id, "intentions")
    row.set_content(DOC.replace("the pottery course", "the choir"))
    _db.session.commit()
    page.press("delete", BEGINNER, 409)
    assert "the choir" in _text(ann)


def test_the_same_name_twice(app, ann):
    """Two entries of one name: the one pressed is the one that changes."""
    second = (f"\n## {BEGINNER}\n*inferred, unconfirmed*\n"
              "They sing where others hear it.\n")
    _write(ann, DOC + second)
    page = Page(app, ann)
    page.press("endorse", BEGINNER, nth=1)
    assert "They sing where others" in _text(ann).split("# Inferred")[0]
    assert "They keep starting" in _text(ann).split("# Inferred")[1]


def test_the_very_same_entry_twice(app, ann):
    again = "\n" + ie.parse(DOC)[2].block + "\n"
    _write(ann, DOC + again)
    one, two = Page(app, ann), Page(app, ann)
    one.press("delete", EVENING, nth=1)
    assert _text(ann) == DOC
    # Which of the two the other tab meant can no longer be told.
    two.press("delete", EVENING, 409, nth=0)
    assert _text(ann) == DOC


# ── A run or a conversation at the same moment ──────────────────────────

ARTIFACT = "/api/artifacts/intentions"


@pytest.mark.parametrize("how", ["edit", "insert", "earlier version", "mine"])
def test_a_deleted_one_that_is_theirs_again_is_not_deleted_any_more(
        app, ann, how):
    """They write it themselves after all; a later run may give it another
    name, and is not told that the person refused it."""
    from backend.utils import deleted_intentions as deleted
    first = UserArtifact.latest_for(ann.id, "intentions").id
    page = Page(app, ann)
    page.press("delete", EVENING)
    gone = page.press("delete", BEGINNER)["deleted"]
    assert BEGINNER in deleted.message(ann)
    if how == "mine":
        # On the list again without the person: "This is mine" says it.
        _write(ann, DOC.replace(f"## {EVENING}", "## Another"))
        page = Page(app, ann)
        page.press("endorse", BEGINNER)
    elif how == "earlier version":
        assert page.client.post(
            f"{ARTIFACT}/revert/{first}").status_code == 200
    else:
        text = _text(ann).replace(
            "# Inferred", f"## {BEGINNER.upper()}\nI do want it.\n\n"
            "# Inferred")
        send = page.client.put if how == "edit" else page.client.patch
        assert send(ARTIFACT, json={"content": text}).status_code == 200
    _write(ann, "# Endorsed\n## Begin again, with others watching\nYes.\n")
    told = deleted.message(ann)
    if how == "earlier version":       # both are on it
        assert told is None and DeletedIntention.query.count() == 0
    else:
        assert EVENING in told and BEGINNER not in told
        assert DeletedIntention.query.count() == 1
    Page(app, ann).undo(gone, 409)


def test_another_save_of_the_person_keeps_what_they_deleted(app, ann):
    page = Page(app, ann)
    gone = page.press("delete", BEGINNER)["deleted"]
    text = _text(ann).replace("on a Saturday", "on any day")
    assert page.client.put(
        ARTIFACT, json={"content": text}).status_code == 200
    # Without Introductions nothing is looked up or changed.
    app.config["INTRODUCTIONS_V1"] = False
    assert page.client.put(
        ARTIFACT, json={"content": DOC}).status_code == 200
    app.config["INTRODUCTIONS_V1"] = True
    assert [r.id for r in DeletedIntention.query] == [gone["id"]]


def _run_saves(user, text, base):
    from backend.tasks import intentions as task
    return task._save(user, "claude-opus-5.5", text, 100, 10, 110, True,
                      own_base=base)


def test_a_run_that_was_out_does_not_replace_the_press(app, ann):
    from backend.utils.intentions_versions import own_base
    base = own_base(ann)
    page = Page(app, ann)
    page.press("endorse", BEGINNER)
    saved = _run_saves(ann, "# Endorsed\n## Other\nb", base)
    assert saved["version"] is None and saved["kept_user_edit"]
    assert BEGINNER in _text(ann).split("# Inferred")[0]


def test_a_press_on_a_list_a_run_has_replaced(app, ann):
    from backend.utils.intentions_versions import own_base
    page = Page(app, ann)
    new = DOC.replace("An evening without a plan.", "One free evening.")
    assert _run_saves(ann, new, own_base(ann))["version"] == 2
    # Rewritten by the run: refused, and the page loads the new list.
    assert page.press("endorse", EVENING, 409)["code"] == "content_changed"
    # As it was: moved, in the new list.
    page.press("endorse", BEGINNER)
    assert page.names("endorsed") == [CAFE, BEGINNER]
    assert "One free evening." in _text(ann)


# ── Publishing ──────────────────────────────────────────────────────────

def _public(app, username="ann"):
    answer = _stranger(app).get(f"/api/share/public/{username}")
    return ([x["content"] for x in answer.get_json()["shares"]]
            if answer.status_code == 200 else answer.status_code)


def test_publishing_one(app, ann):
    page = Page(app, ann)
    page.press("publish", CAFE, text=f"  {CAFE}\r\n\r\nMy own words.  ")
    piece = page.entry(CAFE)["published"]
    assert piece["text"] == f"{CAFE}\n\nMy own words."
    assert piece["url"].startswith("/@ann/") and piece["changed"] is False
    assert _public(app) == [f"{CAFE}\n\nMy own words."]
    share = ShareDraft.query.one()
    assert (share.share_type, share.status) == ("intention", "published")
    # The list itself is as it was, and the Share page knows the piece.
    assert _text(ann) == DOC
    listed = _client(app, ann).get("/api/share").get_json()["shares"]
    assert [x["id"] for x in listed] == [share.id]
    assert "intention_entry" not in listed[0]
    # Nothing private reached the public side.
    raw = _stranger(app).get("/api/share/public/ann").get_data(as_text=True)
    assert "SENTINEL" not in raw and BEGINNER not in raw


def test_the_text_offered_has_no_quote_and_no_note(app, ann):
    offered = Page(app, ann).entry(CAFE)["text"]
    assert offered == CAFE_TEXT and "SENTINEL" not in offered


@pytest.mark.parametrize("body,status,words", [
    ({}, 400, "empty"), ({"text": "  "}, 400, "empty"),
    ({"text": 5}, 400, "empty"),
    ({"text": "x" * 2001}, 400, "2,000 characters"),
])
def test_a_text_that_cannot_be_published(app, ann, body, status, words):
    page = Page(app, ann)
    assert words in page.press("publish", CAFE, status, **body)["error"]
    assert ShareDraft.query.count() == 0


def test_an_inferred_one_cannot_be_published(app, ann):
    page = Page(app, ann)
    answer = page.press("publish", BEGINNER, 409, text="x")
    assert answer["code"] == "not_endorsed"
    page.press("endorse", BEGINNER)
    page.press("publish", BEGINNER, text="x")
    assert _public(app) == ["x"]


def test_changing_and_taking_back(app, ann):
    page = Page(app, ann)
    page.press("publish", CAFE, text="First words.")
    first = page.entry(CAFE)["published"]
    page.press("publish", CAFE, text="Other words.")
    second = page.entry(CAFE)["published"]
    assert second["id"] == first["id"] and _public(app) == ["Other words."]
    page.take_back(second["id"])
    assert page.entry(CAFE)["published"] is None and _public(app) == []
    assert page.take_back(second["id"], 409)["code"] == "content_changed"
    # The same words again are the same piece again, with its replies.
    page.press("publish", CAFE, text="Other words.")
    again = page.entry(CAFE)["published"]
    assert (again["id"], again["url"]) == (second["id"], second["url"])
    assert ShareDraft.query.count() == 1


def test_a_second_press_makes_no_second_piece(app, ann):
    one, two = Page(app, ann), Page(app, ann)
    one.press("publish", CAFE, text=CAFE_TEXT)
    two.press("publish", CAFE, text=CAFE_TEXT)
    assert _public(app) == [CAFE_TEXT]
    assert Node.query.filter_by(privacy_level="public").count() == 1


def test_a_later_change_of_the_entry_leaves_what_is_public(app, ann):
    page = Page(app, ann)
    page.press("publish", CAFE, text="What I tell others.")
    # A note and a status are no change of what it says.
    _write(ann, DOC.replace("NOTE-SENTINEL", "another").replace(
        "2025-01-02 — active", "2025-01-02 — fulfilled 2026-06-01"),
        generated_by="user", tokens_used=0)
    page = Page(app, ann)
    assert page.entry(CAFE)["published"]["changed"] is False
    _write(ann, DOC.replace("on a Saturday", "on any day"),
           generated_by="user", tokens_used=0)
    page = Page(app, ann)
    entry = page.entry(CAFE)
    assert entry["published"]["changed"] is True
    assert entry["published"]["text"] == "What I tell others."
    assert "on any day" in entry["text"]
    assert _public(app) == ["What I tell others."]
    # "Leave it as it is": the same text, and the page stops asking.
    node = ShareDraft.query.one().public_node_id
    page.press("keep", CAFE, text="What I tell others.")
    assert page.entry(CAFE)["published"]["changed"] is False
    assert ShareDraft.query.one().public_node_id == node
    assert _public(app) == ["What I tell others."]


@pytest.mark.parametrize("meanwhile", ["taken back", "replaced", "deleted"])
def test_leave_it_as_it_is_never_publishes(app, ann, meanwhile):
    """In another tab the person took the text back, put another in its
    place, or deleted it on its own page: the button of the older tab
    brings nothing back."""
    Page(app, ann).press("publish", CAFE, text="Old words.")
    _write(ann, DOC.replace("on a Saturday", "on any day"),
           generated_by="user", tokens_used=0)
    old, other = Page(app, ann), Page(app, ann)
    assert old.entry(CAFE)["published"]["changed"] is True
    if meanwhile == "taken back":
        other.take_back(other.entry(CAFE)["published"]["id"])
    elif meanwhile == "replaced":
        other.press("publish", CAFE, text="New words.")
    else:
        Node.query.filter_by(privacy_level="public").one().privacy_level = (
            "private")
        _db.session.commit()
    rows = [(s.id, s.status, s.intention_entry) for s in ShareDraft.query]
    answer = old.press("keep", CAFE, 409, text="Old words.")
    assert answer["code"] == "content_changed"
    _db.session.expire_all()
    assert _public(app) == (
        ["New words."] if meanwhile == "replaced" else [])
    assert [(s.id, s.status, s.intention_entry)
            for s in ShareDraft.query] == rows


@pytest.mark.parametrize("told, before, after, read, changed", [
    # Published as it stands, and nothing else on the page.
    (None, "", "", "all", False),
    # A note of a later day, and a sentence added to it.
    (None, "", "- 2027-01-08: NOTE-SENTINEL", "added", False),
    (None, "", "\nAnd in winter.\n- 2027-01-08: more", "added", True),
    # Its quotes were there when it was published.
    (None, '- in their words: "I will"', "", "notes", False),
    (None, '- in their words: "I will"', "- 2027-01-08: more", "notes",
     False),
    # Other words, from the first day or since.
    ("What I tell others.", "", "", "other", False),
    ("What I tell others.", "", "- 2027-01-08: more", "other", False),
    (None, '- in their words: "I will"', "\nAnd in winter.", "other", True),
])
def test_the_page_says_what_others_read_of_it(
        app, ann, told, before, after, read, changed):
    lines = ["# Endorsed", f"## {CAFE}", "*active*",
             "It should open on a Saturday when I am away."]
    _write(ann, "\n".join(lines + [before]))
    page = Page(app, ann)
    page.press("publish", CAFE, text=told or CAFE_TEXT)
    _write(ann, "\n".join(lines + [before, after]))
    piece = Page(app, ann).entry(CAFE)["published"]
    assert (piece["others_read"], piece["changed"]) == (read, changed)
    assert piece["text"] == (told or CAFE_TEXT)


def _published(app, ann, doc="It should open on a Saturday when I am away."):
    """The café, published as it stands in October."""
    _write(ann, f"# Endorsed\n## {CAFE}\n*active*\n{doc}")
    page = Page(app, ann)
    page.press("publish", CAFE, text=f"{CAFE}\n\n{doc}")
    return ShareDraft.query.filter_by(user_id=ann.id).one()


@pytest.mark.parametrize("entry, read, changed", [
    # As it was, with and without a note.
    ("It should open on a Saturday when I am away.", "other", False),
    ("It should open on a Saturday when I am away.\n- 2027-01-08: x",
     "other", False),
    # The person changed it here as well: the same words again.
    ("On two Saturdays.", "all", False),
    # When the note was added, before or after the words others read, is
    # not known.
    ("On two Saturdays.\n- 2027-01-08: x", "notes", False),
    ("On two Saturdays.\n\nAnd in winter.", "other", True),
])
def test_a_piece_changed_on_its_own_page_has_no_day(
        app, ann, entry, read, changed):
    """Others read the newer words, not those of the day it was
    published."""
    share = _published(app, ann)
    page = Page(app, ann)
    assert page.entry(CAFE)["published"]["words_of"] == (
        page.entry(CAFE)["published"]["published_at"])
    res = page.client.put(f"/api/nodes/{share.public_node_id}", json={
        "content": f"{CAFE}\n\nOn two Saturdays."})
    assert res.status_code == 200, res.get_json()
    _write(ann, f"# Endorsed\n## {CAFE}\n*active*\n{entry}")
    piece = Page(app, ann).entry(CAFE)["published"]
    assert piece["text"] == f"{CAFE}\n\nOn two Saturdays."
    assert (piece["others_read"], piece["changed"], piece["words_of"]) == (
        read, changed, None)
    assert piece["published_at"]


@pytest.mark.parametrize("doc", [
    "It should open on a Saturday\nwhen I am away.",
    "It should open  on a Saturday when I am away. ",
    "It should open on a Saturday\n\nwhen I am away."])
def test_a_line_break_is_no_other_word(app, ann, doc):
    _published(app, ann)
    _write(ann, f"# Endorsed\n## {CAFE}\n*active*\n{doc}")
    piece = Page(app, ann).entry(CAFE)["published"]
    assert (piece["others_read"], piece["changed"]) == ("all", False)
    _write(ann, f"# Endorsed\n## {CAFE}\n*active*\n{doc}\n\nAnd in winter.")
    piece = Page(app, ann).entry(CAFE)["published"]
    assert (piece["others_read"], piece["changed"]) == ("added", True)


@pytest.mark.parametrize("kept_with, read", [
    ("\nAnd in winter.", "added"),
    ('\nAnd in winter.\n- in their words: "I will"', "notes")])
def test_left_as_it_is_and_then_back_to_the_same_words(
        app, ann, kept_with, read):
    """A sentence was added, "Leave it as it is", the sentence went again:
    the words are equal, whatever was looked at in between."""
    share = _published(app, ann)
    doc = (f"# Endorsed\n## {CAFE}\n*active*\n"
           "It should open on a Saturday when I am away.\n")
    _write(ann, doc + kept_with)
    page = Page(app, ann)
    page.press("keep", CAFE, text=share.get_content())
    _write(ann, doc + "- 2027-01-08: talked to Ann")
    piece = Page(app, ann).entry(CAFE)["published"]
    assert (piece["others_read"], piece["changed"]) == (read, False)


def test_an_entry_that_reads_as_others_read_it_has_not_changed(app, ann):
    _write(ann, f"# Endorsed\n## {CAFE}\n*active*\nOlder words.")
    page = Page(app, ann)
    page.press("publish", CAFE, text=CAFE_TEXT)
    assert page.entry(CAFE)["published"]["others_read"] == "other"
    _write(ann, f"# Endorsed\n## {CAFE}\n*active*\n"
                "It should open on a Saturday when I am away.")
    piece = Page(app, ann).entry(CAFE)["published"]
    assert (piece["others_read"], piece["changed"]) == ("all", False)


def test_one_letter_more_is_another_word(app, ann):
    """"boat" to "boats" is a change, not something added."""
    _write(ann, "# Endorsed\n## Build a boat\n*active*")
    page = Page(app, ann)
    page.press("publish", "Build a boat", text="Build a boat")
    _write(ann, "# Endorsed\n## Build a boathouse\n*active*")
    page = Page(app, ann)
    # Neither its name nor its sentences: the piece is listed apart.
    assert [p["text"] for p in page.state["published_apart"]] == [
        "Build a boat"]
    text = "Build a boat\n\nOf wood"
    _write(ann, "# Endorsed\n## Build a boat\n*active*\nOf wood")
    page = Page(app, ann)
    page.press("publish", "Build a boat", text=text)
    _write(ann, "# Endorsed\n## Build a boat\n*active*\nOf woodchips")
    piece = Page(app, ann).entry("Build a boat")["published"]
    assert (piece["others_read"], piece["changed"]) == ("other", True)


def test_leave_it_as_it_is_needs_a_published_text(app, ann):
    page = Page(app, ann)
    for name, body in ((CAFE, {"text": CAFE_TEXT}), (CAFE, {}),
                       (CAFE, {"text": ["x"]}), (BEGINNER, {"text": "x"})):
        page.press("keep", name, 409, **body)
    assert ShareDraft.query.count() == 0 and _public(app) == []


@pytest.mark.parametrize("old,new,found", [
    # Renamed: found by what it says. Reworded: found by its name.
    (CAFE, "The café without me", True),
    ("It should open on a Saturday when I am away.", "Any day.", True),
    # Both: not on the list any more, for all the page can tell.
    (DOC.split("# Inferred")[0], "# Endorsed\n## Another\nThing.\n\n", False),
])
def test_which_entry_a_piece_belongs_to(app, ann, old, new, found):
    page = Page(app, ann)
    page.press("publish", CAFE, text=CAFE_TEXT)
    _write(ann, DOC.replace(old, new))
    page = Page(app, ann)
    first = page.state["entries"][0]
    assert bool(first["published"]) is found
    assert [p["text"] for p in page.state["published_apart"]] == (
        [] if found else [CAFE_TEXT])
    if not found:
        page.take_back(page.state["published_apart"][0]["id"])
        assert page.state["published_apart"] == [] and _public(app) == []


def test_two_of_one_name_keep_their_own_pieces(app, ann):
    _write(ann, DOC.replace("# Inferred", (
        f"## {CAFE}\n*active*\nSomebody else holds the keys.\n\n# Inferred")))
    page = Page(app, ann)
    page.press("publish", CAFE, nth=1, text="Second.")
    assert page.entry(CAFE)["published"] is None
    assert page.entry(CAFE, 1)["published"]["text"] == "Second."


def test_public_sharing_off_forbids_it(app, ann):
    page = Page(app, ann)
    page.press("publish", CAFE, text="Words.")
    ann.public_sharing_enabled = False
    _db.session.commit()
    page = Page(app, ann)
    assert page.state["publishing"]["refusal"]["code"] == (
        "public_sharing_off")
    # Nobody can read it now, and it can still be taken back.
    piece = page.entry(CAFE)["published"]
    assert piece["url"] is None and _public(app) == 404
    answer = page.press("publish", CAFE, 403, text="More words.")
    assert answer["code"] == "public_sharing_off"
    assert "Settings" in answer["error"]
    page.take_back(piece["id"])
    assert page.entry(CAFE)["published"] is None


def test_without_public_pages_nothing_is_offered(app, ann):
    app.config["SHARE_V1"] = False
    page = Page(app, ann)
    assert page.state["publishing"] is None
    page.press("publish", CAFE, 404, text="x")
    page.press("endorse", BEGINNER)     # the rest works


def test_a_review_account_publishes_nothing(app, ann):
    ann.plan, ann.default_ai_usage = User.TEST_PLAN, "none"
    _db.session.commit()
    page = Page(app, ann)
    assert page.state["publishing"]["refusal"]["code"] == "review_account"
    page.press("publish", CAFE, 403, text="x")
    assert Node.query.filter_by(privacy_level="public").count() == 0


def test_a_text_that_quotes_a_private_entry_is_refused(app, ann):
    node = Node(user_id=ann.id, human_owner_id=ann.id, node_type="user",
                privacy_level="private", ai_usage="chat")
    node.set_content("private words")
    _db.session.add(node)
    _db.session.commit()
    page = Page(app, ann)
    page.press("publish", CAFE, text="Before.")
    answer = page.press("publish", CAFE, 409, text=f"See {{quote:{node.id}}}")
    assert answer["code"] == "quotes_not_public"
    # And what was public stays.
    assert _public(app) == ["Before."]


def test_a_piece_deleted_on_its_own_page_is_not_published(app, ann):
    page = Page(app, ann)
    page.press("publish", CAFE, text="Words.")
    node = ShareDraft.query.one().public_node_id
    assert _client(app, ann).delete(f"/api/nodes/{node}").status_code == 200
    assert Page(app, ann).entry(CAFE)["published"] is None


# ── Written from X API posts (#689) ─────────────────────────────────────

def _mark(row):
    row.unlicensed_input = "x_api"
    _db.session.commit()


def _latest(user):
    return UserArtifact.latest_for(user.id, "intentions")


def test_every_button_keeps_the_mark(app, ann):
    _mark(_latest(ann))
    page = Page(app, ann)
    page.press("endorse", BEGINNER)
    assert _latest(ann).unlicensed_input == "x_api"
    deleted = page.press("delete", EVENING)["deleted"]
    assert _latest(ann).unlicensed_input == "x_api"
    assert DeletedIntention.query.one().unlicensed_input == "x_api"
    page.undo(deleted)
    assert _latest(ann).unlicensed_input == "x_api"


def test_an_entry_put_back_brings_its_mark(app, ann):
    """The list was written anew without such posts in the meantime."""
    _mark(_latest(ann))
    page = Page(app, ann)
    deleted = page.press("delete", EVENING)["deleted"]
    _write(ann, "# Endorsed\n## Other\nb")
    assert _latest(ann).unlicensed_input is None
    page.undo(deleted)
    assert page.names("inferred") == [EVENING]
    assert _latest(ann).unlicensed_input == "x_api"


@pytest.mark.parametrize("mark", ["x_api", None])
def test_an_entry_put_back_where_no_list_is_left(app, ann, mark):
    _latest(ann).unlicensed_input = mark
    _db.session.commit()
    page = Page(app, ann)
    deleted = page.press("delete", EVENING)["deleted"]
    UserArtifact.query.filter_by(user_id=ann.id).delete()
    _db.session.commit()
    page.undo(deleted)
    assert page.names("inferred") == [EVENING]
    assert _latest(ann).unlicensed_input == mark


def test_a_published_text_keeps_the_mark_on_every_way_out(app, ann):
    def public():
        node = _db.session.get(Node, ShareDraft.query.one().public_node_id)
        _db.session.refresh(node)
        assert node.privacy_level == "public" and node.deleted_at is None
        return node.id, node.unlicensed_input

    _mark(_latest(ann))
    page = Page(app, ann)
    page.press("publish", CAFE, text="Words.")
    first = public()
    assert first[1] == "x_api"
    # Taken back, edited and published on the Share page: a new node.
    share = ShareDraft.query.one().id
    page.take_back(share)
    url = f"/api/share/{share}"
    assert page.client.patch(url, json={"content": "More."}).status_code == 200
    assert page.client.post(f"{url}/publish").status_code == 200
    second = public()
    assert second[0] != first[0] and second[1] == "x_api"
    # Published again as it was, from a list that is not marked any more.
    page.take_back(share)
    _write(ann, DOC, generated_by="user", tokens_used=0)
    Page(app, ann).press("publish", CAFE, text="More.")
    assert public() == second


def test_a_published_text_of_an_unmarked_list_has_no_mark(app, ann):
    Page(app, ann).press("publish", CAFE, text="Words.")
    share = ShareDraft.query.one()
    node = _db.session.get(Node, share.public_node_id)
    assert share.unlicensed_input is node.unlicensed_input is None


# ── AI usage off ────────────────────────────────────────────────────────

def test_the_buttons_work_with_ai_usage_off(app, ann, model):  # noqa: F811
    ann.default_ai_usage = "none"
    _db.session.commit()
    page = Page(app, ann)
    page.press("endorse", BEGINNER)
    page.press("delete", EVENING)
    page.press("publish", CAFE, text="Words.")
    assert UserArtifact.latest_for(ann.id, "intentions").ai_usage == "none"
    assert model.calls == []
