"""An answer of Loore's that the person spoke over in a live conversation
(utils/interrupted; docs/LIVE-CALL.md, "An answer that was spoken over"):
everywhere a person meets it, what was said and the rest stand apart. The
model's text and the stored text stay as they were."""
import pytest

from backend.tests.test_no_replies_for_none import (  # noqa: F401 (fixtures)
    app, task_mod, _client, _node, _prompt_root, _reply, _user,
)
from backend.extensions import db as _db
from backend.models import Node
from backend.utils.interrupted import (
    for_a_reader, interrupted_of, moved_place, said_only,
)

SAID = "It was *late*."
REST = "You went **home** by the river."
TEXT = f"{SAID} {REST}"
HERE = "You spoke here. Loore didn't say the rest:"
BEFORE = "You spoke before Loore did. It would have said:"


@pytest.fixture
def pages(app, monkeypatch):  # noqa: F811
    from backend.routes.commons import commons_bp
    from backend.routes.export_data import export_bp
    from backend.routes.log import log_bp
    from backend.routes.public_pages import public_pages_bp
    from backend.routes.search import search_bp
    # No build dir: the minimal page around the server's own text.
    app.config.update(SHARE_V1=True, FRONTEND_BUILD_DIR=None,
                      PUBLIC_BASE_URL="https://loore.org")
    for bp in (commons_bp, export_bp, log_bp, search_bp):
        prefix = "/api/commons" if bp is commons_bp else "/api"
        app.register_blueprint(bp, url_prefix=prefix)
    app.register_blueprint(public_pages_bp)
    return app


@pytest.fixture
def alice(app):  # noqa: F811
    user = _user()
    user.public_sharing_enabled = True
    _db.session.commit()
    return user


def _answer(user, heard, content=TEXT, public=False, parent=None):
    if parent is None:
        parent = _node(user, content="Something I said")
    reply = _reply(parent, user, content=content)
    reply.heard_chars = heard
    reply.llm_task_status = "completed"
    if public:
        parent.privacy_level = reply.privacy_level = "public"
    _db.session.commit()
    return parent, reply


# ── The two parts ────────────────────────────────────────────────────────

def test_what_was_said_and_the_rest(alice):
    _, reply = _answer(alice, len(SAID))
    assert interrupted_of(reply, alice.id) == {
        "said": SAID, "line": HERE, "rest": REST}
    assert reply.get_content() == TEXT


def test_nothing_was_said(alice):
    _, reply = _answer(alice, 0)
    assert interrupted_of(reply, alice.id) == {
        "said": "", "line": BEFORE, "rest": TEXT}
    assert said_only(reply, TEXT, alice.id) == "You spoke before Loore did."


def test_a_later_part_of_the_same_answer(alice):
    _, first = _answer(alice, 5)
    _, later = _answer(alice, 0, content="And the rest.", parent=first)
    assert interrupted_of(later, alice.id) == {
        "said": "", "line": "Loore didn't say this:", "rest": "And the rest."}
    assert said_only(later, "And the rest.", alice.id) \
        == "Loore didn't say this."


def test_nothing_of_a_later_part_after_one_heard_to_its_end(alice):
    """Loore had spoken, so nobody spoke before it did."""
    _, first = _answer(alice, None)
    _, later = _answer(alice, 0, content="And the rest.", parent=first)
    assert interrupted_of(later, alice.id)["line"] \
        == "You spoke before Loore did. It would have said:"
    first.continuation_node_id = later.id
    _db.session.commit()
    assert interrupted_of(later, alice.id)["line"] == "Loore didn't say this:"


def test_no_block_without_a_rest(alice):
    """It was heard to its last word; also an answer nobody spoke over."""
    for heard in (None, len(TEXT), len(TEXT) - 1):
        _, reply = _answer(alice, heard)
        assert interrupted_of(reply, alice.id) is None
        assert said_only(reply, TEXT) == TEXT == for_a_reader(reply, TEXT)


def test_another_reader_meets_the_name(alice):
    """Who reads it did not speak."""
    bob = _user("bob")
    _, reply = _answer(alice, len(SAID))
    line = "@alice spoke here. Loore didn't say the rest:"
    assert interrupted_of(reply, bob.id)["line"] == line
    assert interrupted_of(reply)["line"] == line
    alice.deleted_at = reply.created_at
    _db.session.commit()
    assert "alice" not in interrupted_of(reply)["line"]


@pytest.mark.parametrize("old, new, place", [
    (TEXT, TEXT + " More.", len(SAID)),
    (TEXT, SAID + " Changed after it.", len(SAID)),
    (TEXT, "Oh. " + TEXT, len(SAID) + 4),
    (TEXT, TEXT.replace("late", "very late"), len(SAID) + 5),
    (TEXT, "Something else altogether.", None),
])
def test_an_edit_moves_the_place(old, new, place):
    assert moved_place(len(SAID), old, new) == place


# ── Where a person meets it ──────────────────────────────────────────────

PARTS = {"said": SAID, "line": HERE, "rest": REST}


def test_the_thread(pages, alice):
    entry, reply = _answer(alice, len(SAID))
    below = _node(alice, parent=reply, content="What I said next")
    _db.session.commit()
    client = _client(pages, alice)
    own = client.get(f"/api/nodes/{reply.id}").get_json()
    assert own["interrupted"] == PARTS and own["content"] == TEXT
    child = client.get(f"/api/nodes/{entry.id}").get_json()["children"][0]
    assert child["interrupted"] == PARTS and child["content"] == TEXT
    above = client.get(f"/api/nodes/{below.id}").get_json()["ancestors"][-1]
    assert above["interrupted"] == PARTS and above["preview"] == SAID
    poll = client.get(f"/api/nodes/{reply.id}/llm-status").get_json()
    assert poll["interrupted"] == PARTS and poll["content"] == TEXT


def test_an_edit_of_it(pages, alice):
    _, reply = _answer(alice, len(SAID))
    client = _client(pages, alice)

    def edit(text):
        answer = client.put(f"/api/nodes/{reply.id}", json={"content": text})
        assert answer.status_code == 200, answer.get_json()
        return answer.get_json()["node"]["interrupted"]
    assert edit("Oh. " + TEXT) == {**PARTS, "said": "Oh. " + SAID}
    assert edit("Something else altogether.") is None
    assert _db.session.get(Node, reply.id).heard_chars is None


def test_quoted(pages, alice):
    _, reply = _answer(alice, len(SAID))
    quoting = _node(alice, content=f"Look: {{quote:{reply.id}}}")
    _db.session.commit()
    quote = _client(pages, alice).get(
        f"/api/nodes/{quoting.id}/resolve-quotes").get_json()["quotes"][
            str(reply.id)]
    assert quote["interrupted"] == PARTS and quote["content"] == TEXT


def test_the_logs_preview(pages, alice):
    root = _prompt_root(alice)
    _answer(alice, len(SAID), parent=root)
    answer = _client(pages, alice).get("/api/log").get_json()
    assert [n["preview"] for n in answer["nodes"]] == [SAID]


def test_a_search_result(pages, alice):
    alice.is_admin = True  # the search by keyword is the admins' only
    _answer(alice, len(SAID))
    for words in ("from=2026-01-01", "q=river"):
        found = _client(pages, alice).get(
            f"/api/search?node_type=llm&{words}").get_json()["results"]
        assert [n["preview"] for n in found] == [SAID], words


def test_the_public_page(pages, alice):
    entry, reply = _answer(alice, len(SAID), public=True)
    line = "@alice spoke here. Loore didn&#39;t say the rest:"
    thread = pages.test_client().get(
        f"/api/commons/node/{entry.id}").get_json()["thread"]
    assert thread["children"][0]["interrupted"] == {
        **PARTS, "line": "@alice spoke here. Loore didn't say the rest:"}
    html = pages.test_client().get(f"/node/{entry.id}").get_data(as_text=True)
    said, rest = html.split('<section class="ssr-unsaid"')
    assert "<p>It was <em>late</em>.</p>" in said
    assert f'aria-label="{line[:-1]}"><p>{line}</p>' in rest
    assert "<p>You went <strong>home</strong> by the river.</p>" \
        in rest.split("</section>")[0]


@pytest.mark.parametrize("text, heard, title, before, rest, line", [
    # One paragraph: its title is what was said of it.
    (TEXT, len(SAID), "It was late.", "", REST, "spoke here. Loore didn"),
    (f"A long evening\n\n{TEXT}", 16 + len(SAID), "A long evening",
     "It was <em>late</em>.", REST, "spoke here. Loore didn"),
    (TEXT, 0, "@alice spoke before Loore did.", "", TEXT,
     "spoke before Loore did. It would")])
def test_an_answer_shared_on_its_own(
        pages, alice, text, heard, title, before, rest, line):
    """What stands above it is private: the answer is the page. Everything
    that the server writes of it keeps what was said and the rest apart."""
    entry, reply = _answer(alice, heard, content=text, public=True)
    # (Loore spoke first: such an answer is also in the feed and listed.)
    _, first = _answer(alice, heard, content=text, parent=_prompt_root(alice))
    entry.privacy_level, first.privacy_level = "private", "public"
    reply.public_slug, first.public_slug = "late", "first"
    _db.session.commit()
    client = pages.test_client()
    for address in (f"/node/{reply.id}", "/@alice/late", "/@alice/first"):
        html = client.get(address).get_data(as_text=True)
        assert f"<h1>{title}</h1>" in html
        said, unsaid = html.split('<section class="ssr-unsaid"')
        assert "home" not in said and before in said
        assert line in unsaid and "<strong>home</strong>" in unsaid
    feed = client.get("/@alice/feed.xml").get_data(as_text=True)
    assert f"<title>{title}</title>" in feed
    said, unsaid = feed.split("ssr-unsaid")
    assert "home" not in said and "home" in unsaid
    # One line of it, on the profile: only what was said.
    profile = client.get("/@alice").get_data(as_text=True)
    assert title in profile and "home" not in profile
    # Its text as a file: as in the data download.
    file = client.get("/@alice/late.md").get_data(as_text=True)
    assert file.startswith(for_a_reader(reply, text)) and "[@alice" in file


def test_a_link_to_it_is_named_by_what_was_said(pages, alice):
    from backend.routes.nodes import node_link_title
    _, reply = _answer(alice, len(SAID))
    assert node_link_title(reply, alice.id) == "It was late."
    assert node_link_title(_answer(alice, None)[1], alice.id) \
        == "It was late. You went home by the river."


def test_the_download_says_it_and_a_model_never_reads_it(pages, alice):
    _, reply = _answer(alice, len(SAID))
    quoting = _node(alice, content=f"Look: {{quote:{reply.id}}}")
    _db.session.commit()
    from backend.routes.export_data import (
        build_user_export_content, iter_user_export)
    block = f"{SAID}\n\n[{HERE}]\n\n{REST}"
    download = "".join(iter_user_export(alice))
    # As an entry, and where it is quoted.
    assert download.count(block) == 2 and TEXT not in download
    assert quoting.id
    for_model = build_user_export_content(alice, filter_ai_usage=True)
    assert TEXT in for_model and "spoke here" not in for_model


def test_a_quote_given_to_a_model(pages, alice):
    _, reply = _answer(alice, len(SAID))
    from backend.utils.quotes import resolve_quotes
    text, _ = resolve_quotes(f"{{quote:{reply.id}}}", alice.id, for_llm=True)
    assert TEXT in text and "spoke here" not in text


def test_refusing_to_publish_names_it_by_what_was_said(pages, alice):
    _, reply = _answer(alice, len(SAID))
    from backend.utils import publish_quotes
    with pages.test_request_context():
        answer = publish_quotes.publish_refusal(
            f"{{quote:{reply.id}}}", alice.id)
    assert SAID in str(answer[0].get_json())
    assert "home" not in str(answer[0].get_json())
