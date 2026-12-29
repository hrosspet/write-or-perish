"""No answer of the server shows a language mark (A.260,
utils/language_marks.py), but for the edit window's own field and the
person's own download; and an edit keeps them.

Real app (create_app(), in-memory sqlite), through the HTTP routes.
"""
import json
import re
import time

import pytest

from backend.extensions import db as _db
from backend.models import Node, NodeVersion, User
from backend.tests.test_public_replies_under_others import (  # noqa: F401
    _client, _mk, world)
from backend.utils import language_marks as lm

RAW = ("# <lang cs>Někde u starého mostu</lang>\n\nYou wrote <lang cs>řeka "
       "teče</lang>.\n\n- [ ] <lang de>der Fluss</lang> zelenina\n")
SHOWN = ("# Někde u starého mostu\n\nYou wrote řeka teče.\n\n"
         "- [ ] der Fluss zelenina\n")
MARK = re.compile(r"lang (cs|de)|</lang|&lt;/?lang|\\u003c/?lang", re.I)


@pytest.fixture
def texts(world):  # noqa: F811
    """A public entry with marks, its private twin, a private reply."""
    from backend.utils.slugs import generate_unique_public_slug
    app = world["app"]
    public = _mk("author", RAW)
    public.public_slug = generate_unique_public_slug(public.user_id, RAW)
    private = _mk("author", RAW, privacy="private")
    reply = Node(user_id=public.user_id, human_owner_id=public.user_id,
                 parent_id=private.id, node_type="llm", llm_model="gpt-5",
                 llm_task_status="completed", privacy_level="private",
                 ai_usage="chat")
    reply.set_content(RAW)
    _db.session.add(reply)
    _db.session.commit()
    _mk("author", f"Quoted: {{quote:{private.id}}}", parent_id=reply.id,
        privacy="private")
    return app, public.id, private.id, reply.id


def _without_edit_field(value):
    """*value* without raw_content, and whether there was one."""
    if isinstance(value, dict):
        rest = {k: _without_edit_field(v) for k, v in value.items()
                if k != "raw_content"}
        return ({k: v[0] for k, v in rest.items()},
                bool(value.get("raw_content"))
                or any(v[1] for v in rest.values()))
    if isinstance(value, list):
        rest = [_without_edit_field(v) for v in value]
        return [v[0] for v in rest], any(v[1] for v in rest)
    return value, False


def test_no_answer_shows_a_mark(texts):
    app, public, private, reply = texts
    slug = _db.session.get(Node, public).public_slug
    assert slug == "nekde-u-stareho-mostu"
    # The keyword search is the admins'.
    User.query.filter_by(username="author").one().is_admin = True
    _db.session.commit()
    pages = [
        (f"/api/nodes/{private}", "author"), (f"/api/nodes/{reply}", "author"),
        (f"/api/nodes/{public}", "author"), (f"/api/nodes/{public}", "guest"),
        (f"/api/nodes/{reply}/llm-status", "author"),
        (f"/api/nodes/titles?ids={public},{private},{reply}", "author"),
        ("/api/log", "author"), ("/api/search?q=zelenina", "author"),
        ("/api/search?q=teče", "author"),
        ("/api/commons/feed", "guest"), (f"/api/commons/node/{public}", None),
        (f"/api/commons/permalink/author/{slug}", None),
        ("/api/share/public/author", "guest"),
        ("/@author", None), (f"/@author/{slug}", None),
        ("/@author/feed.xml", None),
    ]
    for path, who in pages:
        answer = _client(app, who).get(path, follow_redirects=True)
        assert answer.status_code == 200, path
        text = answer.get_data(as_text=True)
        if answer.is_json:
            data, has_field = _without_edit_field(answer.get_json())
            text = json.dumps(data, ensure_ascii=False)
            # Only who may edit an entry gets the text with marks.
            assert has_field == (path.startswith(f"/api/nodes/{private}")
                                 or path == f"/api/nodes/{reply}"
                                 or (path, who) == (
                                     f"/api/nodes/{public}", "author")), path
        assert not MARK.search(text), path
        assert "mostu" in text or "teče" in text or "permalink" in path, path
    # A quoted entry, in the thread and for the model.
    quoting = Node.query.filter(Node.parent_id == reply).one().id
    answer = _client(app, "author").get(f"/api/nodes/{quoting}/resolve-quotes")
    assert answer.get_json()["quotes"][str(private)]["content"] == SHOWN


def test_the_edit_window_gets_the_text_with_marks(texts):
    app, public, private, _reply = texts
    data = _client(app, "author").get(f"/api/nodes/{private}").get_json()
    assert (data["content"], data["raw_content"]) == (SHOWN, RAW)
    assert [c.get("raw_content") for c in data["children"]] == [None]
    other = _client(app, "guest").get(f"/api/nodes/{public}").get_json()
    assert (other["content"], other["raw_content"]) == (SHOWN, None)
    # Without marks there is nothing more to know.
    plain = _mk("author", "Plain.", privacy="private")
    data = _client(app, "author").get(f"/api/nodes/{plain.id}").get_json()
    assert (data["content"], data["raw_content"]) == ("Plain.", None)


def _put(app, node_id, **body):
    return _client(app, "author").put(f"/api/nodes/{node_id}", json=body)


def _stored(node_id):
    _db.session.expire_all()
    return _db.session.get(Node, node_id).get_raw_content()


def test_an_edit_with_marks_is_saved_as_it_is(texts):
    app, _public, private, _reply = texts
    new = RAW.replace("<lang de>der Fluss</lang>", "der Fluss").replace(
        "You wrote", "<lang fr>Vous</lang> wrote")
    answer = _put(app, private, content=new, base_content=RAW)
    assert answer.status_code == 200 and _stored(private) == new
    node = answer.get_json()["node"]
    assert node["raw_content"] == new and not MARK.search(node["content"])
    # What was there before, with its marks.
    assert NodeVersion.query.one().get_content() == RAW
    # All of them taken out: the page is told that there are none.
    answer = _put(app, private, content=SHOWN, base_content=new)
    assert _stored(private) == SHOWN
    assert answer.get_json()["node"]["raw_content"] is None


def test_an_edit_without_marks_keeps_them(texts):
    """A ticked box, a phone app that doesn't know the field."""
    app, _public, private, _reply = texts
    ticked = SHOWN.replace("- [ ]", "- [x]")
    answer = _put(app, private, content=ticked, base_content=SHOWN)
    assert answer.status_code == 200
    assert _stored(private) == RAW.replace("- [ ]", "- [x]")
    # Without a base; a word changed.
    assert _put(app, private, content=ticked.replace(
        "zelenina", "ovoce")).status_code == 200
    now = RAW.replace("- [ ]", "- [x]").replace("zelenina", "ovoce")
    assert _stored(private) == now
    # Only the privacy: the text stays, no version is written.
    versions = NodeVersion.query.count()
    for base in (now, lm.visible(now)):
        for level in ("public", "private"):
            assert _put(app, private, content=base, base_content=base,
                        privacy_level=level).status_code == 200
    assert _stored(private) == now
    assert NodeVersion.query.count() == versions


def test_an_edit_made_on_an_older_text_is_refused_as_before(texts):
    app, _public, private, _reply = texts
    for base in (RAW + "x", SHOWN + "x"):
        answer = _put(app, private, content="New.", base_content=base)
        assert answer.status_code == 409
    assert _stored(private) == RAW


def test_the_length_that_counts_is_the_one_people_see(texts, monkeypatch):
    import backend.utils.node_split as node_split
    app, _public, private, _reply = texts
    monkeypatch.setattr(node_split, "NODE_CHAR_CAP", len(SHOWN))
    assert _put(app, private, content=RAW, base_content=RAW,
                ai_usage="none").status_code == 200
    assert _put(app, private, content=RAW + "more",
                base_content=RAW).status_code == 422


def test_marks_do_not_make_an_entry_endless(texts):
    from backend.utils.node_split import MARKED_CHAR_CAP
    app, _public, private, _reply = texts
    much = "<lang cs>a</lang>" * (MARKED_CHAR_CAP // 17 + 1)
    for text in (much, "<lang cs></lang>" * 13_000, "a" * 1_900_000):
        started = time.process_time()
        for base in ({}, {"base_content": RAW}, {"base_content": SHOWN}):
            assert _put(app, private, content=text,
                        **base).status_code == 422
        assert time.process_time() - started < 5.0
    # Neither with the marks that stay from before.
    assert _stored(private) == RAW
    # A new entry gets shorter parts, and none for marks around nothing.
    client = _client(app, "author")
    made = client.post("/api/nodes/", json={"content": much}).get_json()
    assert made["split_into"] == 1 and _stored(made["id"]) == (
        "<lang cs>" + "a" * (MARKED_CHAR_CAP // 17 + 1) + "</lang>")
    made = client.post("/api/nodes/", json={
        "content": "a<lang cs></lang>" * 7000}).get_json()
    assert _stored(made["id"]) == "a" * 7000


def test_an_edit_draft_belongs_to_either_text(texts):
    app, _public, private, _reply = texts
    from backend.routes.drafts import _older_than_entry

    class Draft:
        def __init__(self, base):
            self.get_base_content = lambda: base
    node = _db.session.get(Node, private)
    assert not _older_than_entry(Draft(RAW), node)
    assert not _older_than_entry(Draft(SHOWN), node)
    assert _older_than_entry(Draft("Another."), node)
    # As it was typed.
    client = _client(app, "author")
    assert client.post("/api/drafts/", json={
        "node_id": private, "content": RAW + "more",
        "base_content": RAW}).status_code < 300
    draft = client.get(f"/api/drafts/?node_id={private}").get_json()
    assert draft["content"] == RAW + "more"


def test_a_new_entry_keeps_what_was_written(texts):
    app = texts[0]
    answer = _client(app, "author").post("/api/nodes/", json={
        "content": RAW, "privacy_level": "public"}).get_json()
    assert answer["content"] == SHOWN and _stored(answer["id"]) == RAW
    assert "lang" not in answer["permalink"]


def test_a_quote_hidden_by_marks_is_found_before_publishing(texts):
    app, _public, private, _reply = texts
    hidden = f"{{quo<lang cs>te:{private}</lang>}}"
    assert lm.visible(hidden) == f"{{quote:{private}}}"
    answer = _client(app, "author").post("/api/nodes/", json={
        "content": hidden, "privacy_level": "public"})
    assert answer.status_code == 409


@pytest.mark.parametrize("text", [
    # So long that no mark is read before it is split.
    lambda hidden: ("The river. " * 9 + "\n") * 11_000 + hidden,
    # In a block of code, of which the entry's second part has only the end.
    lambda hidden: "```\n" + "a = b\n" * 18_000 + hidden,
    lambda hidden: f"`{hidden}`",
])
def test_no_text_hides_a_quote_from_the_check(texts, text):
    """An entry is checked as a whole and stored in parts, in which a mark
    can count that didn't before."""
    app, _public, private, _reply = texts
    before = Node.query.count()
    answer = _client(app, "author").post("/api/nodes/", json={
        "content": text(f"{{quo<lang cs></lang>te:{private}}}"),
        "privacy_level": "public"})
    assert answer.status_code == 409
    assert answer.get_json()["quoted"][0]["id"] == private
    assert Node.query.count() == before


def test_the_download_has_the_marks_and_a_models_export_none(texts):
    from backend.routes.export_data import (
        build_user_export_content, iter_user_export)
    author = User.query.filter_by(username="author").one()
    _mk("guest", "Mine <lang de>der Fluss</lang>", parent_id=texts[1])
    download = "".join(iter_user_export(author))
    assert download.count("<lang cs>řeka teče</lang>") == 3
    # What somebody else wrote is as it is shown.
    assert "Mine der Fluss" in download
    text = build_user_export_content(author, filter_ai_usage=True)
    assert text.count("řeka teče") >= 2 and not MARK.search(text)
