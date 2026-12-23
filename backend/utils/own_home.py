"""A person's own Home page (OWN_HOME_V1, docs/OWN-HOME.md, A.234).

The person says what they would rather meet on Home; their own model
writes the page (tasks/own_home.py); they see it beside the one they have
and keep it or not. Loore's server is the same for everybody and keeps
enforcing privacy, AI usage and spending: only the page differs, and it
runs cut off from everything in the browser (frontend/public/own-home/
frame.js and src/ownHome/).

What this module holds true:

* The request that writes a page carries the wish, the present page's code
  and nothing else of the person's (``messages``): no entry, no intention,
  no profile, no name, nothing of what they typed on the page
  (OwnHome.memory). So nothing marked AI usage None can be in it.
* A page holds what the person asked for in the wish and nothing else of
  theirs: what it shows is read when it opens, so an entry that is
  deleted or set to None later is gone from it too.
* A page may read only what its first line names, and only what the person
  agreed to (``OwnHome.agreed_reads``).
* A question a page asks stands in its code word for word
  (``question_stands_in``): a page can't pass the person's writing to a
  model by putting it into a question.
"""
import pathlib
import re

from sqlalchemy import text

from backend.extensions import db
from backend.models import OwnHome, OwnHomeProposal, UserArtifact
from backend.utils.review_account import is_test_account

KIND = UserArtifact.HOME_PAGE_KIND
STARTED_FROM = "own_home"

# What a page may ask to read, in the order the person is told.
READS = ("intentions", "entries", "texts", "todo")

# ── Heuristics (named in docs/OWN-HOME.md) ──────────────────────────────
# A page of 1,500 lines is far beyond any of the pages tried (300 lines).
MAX_PAGE_CHARS = 60_000
MAX_WISH_CHARS = 6_000
MAX_SAYS_CHARS = 1_500
MAX_MEMORY_CHARS = 8_000
MAX_QUESTION_CHARS = 300
# A writing job that has not finished by then was lost (a restart).
WRITING_LOST_AFTER_SECONDS = 15 * 60

# Why a proposal has no page. The clients hold the sentences.
FAILURES = ("not_written", "too_long", "provider", "interrupted",
            "usage", "declined")

PROMPT_PATH = (pathlib.Path(__file__).resolve().parents[1]
               / "prompts" / "own_home.txt")


def on(config):
    return bool(config.get("OWN_HOME_V1", False))


def row_of(user_id, make=False):
    row = OwnHome.query.filter_by(user_id=user_id).order_by(
        OwnHome.id.desc()).first()
    if row is None and make:
        row = OwnHome(user_id=user_id, active=False, agreed_reads="")
        db.session.add(row)
        db.session.flush()
    return row


def current_page(user_id):
    """The newest page the person kept, or None."""
    return UserArtifact.latest_for(user_id, KIND)


def put_wish(page, wish):
    """What the person asked for, kept with the page: whole, since a
    repair starts from it. Only the plain column, in use while encryption
    is off, holds no more than 255 characters."""
    page.description = wish
    if page.description_enc is None:
        page.description = (wish or "")[:255]


# The first key of the two-key advisory lock (as utils/todo_lock).
_LOCK_NAMESPACE = 234001


def take_turn(user_id):
    """Whether this request may look which page is being written and start
    one, until its commit or rollback. False: another request of the
    person's is doing that at this moment (two presses, two tabs), and the
    two would start two paid jobs. A PostgreSQL advisory lock that is not
    waited for; other databases (SQLite in the tests) take none."""
    if db.session.get_bind().dialect.name != "postgresql":
        return True
    return bool(db.session.execute(
        text("SELECT pg_try_advisory_xact_lock(:namespace, :user_id)"),
        {"namespace": _LOCK_NAMESPACE, "user_id": int(user_id)}).scalar())


def user_fields(user, config):
    """``own_home`` in the signed-in user's data; no key while off, and
    none for a review account: it never uses a model, so the line on Home
    could only end in a refusal."""
    if not on(config) or is_test_account(user):
        return {}
    row = row_of(user.id)
    return {"own_home": {"active": bool(row and row.active)}}


# ── The page's form ─────────────────────────────────────────────────────

_PAGE = re.compile(
    r'\A\s*<meta name="reads" content="([a-z ]*)"\s*/?>\s*'
    r'<style>(.*?)</style>\s*<script>(.*)</script>\s*\Z', re.S)


# import(...), also with a comment in between (frame.js has the same).
_IMPORT = re.compile(
    r"\bimport\s*(?:/\*.*?\*/\s*|//[^\n]*\n\s*)*(?:\(|\.\s*meta)", re.S)


class PageRefused(Exception):
    """The page is not one Loore can run. ``code``: one of FAILURES;
    ``hint``: what the model is told."""

    def __init__(self, code, hint=None):
        super().__init__(code)
        self.code, self.hint = code, hint


def parse_page(code):
    """{"reads": [...], "css", "js"} of a page's code, or PageRefused."""
    if len(code or "") > MAX_PAGE_CHARS:
        raise PageRefused("too_long", hint=(
            f"The page has more than {MAX_PAGE_CHARS:,} characters."))
    found = _PAGE.match(code or "")
    if found is None:
        raise PageRefused("not_written", hint=(
            'The page must be exactly <meta name="reads" content="...">, '
            "one <style> and one <script>, in this order, with nothing "
            "around or between them."))
    names, css, js = found.groups()
    if re.search(r"</?style|</?script", css, re.I) \
            or re.search(r"</?script|<!--", js, re.I):
        raise PageRefused("not_written", hint=(
            "The style and the script must not contain <script, </script, "
            "<style, </style or <!-- anywhere, also not in a text."))
    if _IMPORT.search(js):
        raise PageRefused("not_written", hint=(
            "The script must not use import: a page loads nothing."))
    if re.search(r"source\s*(?:mapping)?\s*url\s*=", css + js, re.I):
        # The browser's developer tools would ask for that address.
        raise PageRefused("not_written", hint=(
            "The page must not contain sourceURL or sourceMappingURL."))
    reads = names.split()
    unknown = [n for n in reads if n not in READS]
    if unknown:
        raise PageRefused("not_written", hint=(
            f'"{unknown[0]}" is not one of the things a page can read: '
            f"{', '.join(READS)}."))
    if not js.strip():
        raise PageRefused("not_written", hint="The script is empty.")
    return {"reads": [n for n in READS if n in reads], "css": css, "js": js}


_CALLS = (
    (re.compile(r"\bloore\s*\.\s*intentions\s*\("), "intentions"),
    (re.compile(r"\bloore\s*\.\s*entries\s*\("), "entries"),
    (re.compile(r"\bloore\s*\.\s*entry\s*\("), "texts"),
    (re.compile(r"\bloore\s*\.\s*todo\s*\("), "todo"),
)


def check_page(code):
    """parse_page, and the reads the script plainly calls are all named in
    its first line (the browser enforces it whatever the script does)."""
    page = parse_page(code)
    for call, name in _CALLS:
        if call.search(page["js"]) and name not in page["reads"]:
            raise PageRefused("not_written", hint=(
                f'The script reads "{name}", which the first line does '
                "not name."))
    if "loore.show" not in re.sub(r"\s+", "", page["js"]):
        raise PageRefused("not_written", hint=(
            "The script never calls loore.show, so nothing would be drawn."))
    return page


def reads_of(code):
    try:
        return parse_page(code)["reads"]
    except PageRefused:
        return []


# ── The model's answer ──────────────────────────────────────────────────

_SAY = re.compile(r"<say>(.*?)</say>", re.S)
_NEW_PAGE = re.compile(r"<page>(.*)</page>", re.S)
_EDIT = re.compile(
    r"<edit>\s*<old>\n?(.*?)\n?</old>\s*<new>\n?(.*?)\n?</new>\s*</edit>",
    re.S)


# What is left of an answer that stopped in the middle.
_PIECE = re.compile(r"</?(?:page|edit|old|new|style|script)\b|<say>|<meta ")


def read_answer(answer, base_code):
    """(says, code) from the model's answer. ``says`` is empty when
    everything they asked for is on the page; code is None when the answer
    only speaks (nothing of the wish can be done). PageRefused when it
    can't be used: then nothing of it is applied."""
    from backend.utils.text_edits import apply_text_edits
    answer = answer or ""
    page = _NEW_PAGE.search(answer)
    edits = [] if page else _EDIT.findall(answer)
    rest = _EDIT.sub("", _NEW_PAGE.sub("", answer))
    said = _SAY.search(rest)
    says = " ".join((said.group(1) if said else "").split())
    says = says[:MAX_SAYS_CHARS]
    if _PIECE.search(_SAY.sub("", rest)):
        raise PageRefused("not_written", hint=(
            "The answer's <say>, <page> or <edit> is not complete."))
    if page:
        code = page.group(1).strip() + "\n"
    elif edits:
        if base_code is None:
            raise PageRefused("not_written", hint=(
                "There is no present page to replace something in. Answer "
                "with <page>."))
        code, error = apply_text_edits(
            base_code, [{"old_text": old, "new_text": new}
                        for old, new in edits])
        if error:
            raise PageRefused("not_written", hint=error.replace(
                "old_text", "old").replace("new_text", "new"))
    elif says:
        return says, None
    else:
        raise PageRefused("not_written", hint=(
            "The answer has no <page> and no <edit>, and no <say> that "
            "tells the person why."))
    check_page(code)
    return says, code


def messages(wish, base_code=None, repair_of=None):
    """The request that writes a page: the rules, the present code, the
    wish. Nothing else of the person's goes in (see the module's text);
    tests/test_own_home.py holds it to that."""
    parts = []
    if base_code:
        parts.append("The page they have now:\n\n<page>\n"
                     f"{base_code.strip()}\n</page>")
    else:
        parts.append("They have no page of their own yet.")
    if repair_of:
        parts.append(
            "This page did not run on the person's Home: "
            f"{repair_sentence(repair_of, base_code)} Find the mistake and "
            "repair it; change nothing else. Leave <say> out, unless the "
            "repair takes away something they asked for.\n\nThe wish it was "
            f"written for:\n\n<wish>\n{wish.strip()}\n</wish>")
    else:
        parts.append(f"Their wish:\n\n<wish>\n{wish.strip()}\n</wish>")
    return [
        {"role": "system", "content": [
            {"type": "text",
             "text": PROMPT_PATH.read_text(encoding="utf-8")}]},
        {"role": "user", "content": [
            {"type": "text", "text": "\n\n".join(parts)}]},
    ]


def second_try(first, answer, refused):
    """The request after an answer that could not be used: the same, the
    answer, and what was wrong with its form."""
    return first + [
        {"role": "assistant", "content": [
            {"type": "text", "text": answer.strip() or "(empty)"}]},
        {"role": "user", "content": [{"type": "text", "text": (
            f"This answer can't be used. {refused.hint} Nothing of it was "
            "applied. Send the whole answer again, corrected.")}]},
    ]


# ── A page that did not run ─────────────────────────────────────────────

_REPAIR = re.compile(r"\A(error|hang|empty|busy|big)(?::(\d{1,6}))?\Z")


def valid_repair(value):
    return isinstance(value, str) and bool(_REPAIR.match(value))


def repair_sentence(value, code):
    """What went wrong, for the model: the kind, and the line of the
    script as it stands in the code. Never an error's text: it can quote
    the person's writing."""
    kind, line = _REPAIR.match(value).groups()
    where = ""
    if line:
        lines = parse_page(code)["js"].split("\n")
        text = lines[int(line) - 1].strip() if int(line) <= len(lines) else ""
        where = f" at line {line} of the script" + (
            f" (`{text[:200]}`)" if text else "")
    return {
        "error": f"it stopped with an error{where}.",
        "hang": "its script ran without end and was stopped.",
        "empty": "it drew nothing.",
        "busy": "it drew or asked many times a second without end and was "
                "stopped.",
        "big": "what it drew was larger than a page may be (200,000 "
               "characters or 3,000 elements).",
    }[kind]


# ── A page's own texts ──────────────────────────────────────────────────

_ESCAPED = re.compile(r"\\(?:u\{?([0-9a-fA-F]{4,6})\}?|x([0-9a-fA-F]{2})|"
                      r"([nrt])|(.))", re.S)


def _plain(js):
    """*js* with the escapes of its texts resolved, so "you\\'ve" and
    "\\u00e9" compare as the letters they stand for."""
    def letter(m):
        point = m.group(1) or m.group(2)
        if point:
            try:
                return chr(int(point, 16))
            except (ValueError, OverflowError):
                return " "
        return " " if m.group(3) else m.group(4)
    return _ESCAPED.sub(letter, js)


def question_stands_in(question, code):
    """*question* stands in *code* word for word (spaces and escapes
    aside)."""
    def flat(text):
        return " ".join(text.split())
    question = flat(question or "")
    return bool(question) and question in flat(_plain(code or ""))


# ── Forgetting ──────────────────────────────────────────────────────────

def drop_proposals(user_id, but=None):
    """Delete the person's proposals, except the one with the id *but*."""
    OwnHomeProposal.query.filter(
        OwnHomeProposal.user_id == user_id,
        OwnHomeProposal.id != (but or 0),
    ).delete(synchronize_session="fetch")


# ── A question of the page's own ────────────────────────────────────────

# How many of the last threads their page opened are looked through for one
# that still waits: a page has a few questions, in two modes.
WAITING_AMONG = 6


def _open_question_node(user, question, prompt_key):
    """The question's node in a thread the person's page opened lately,
    when it is the same question, asked as it would be now (the mode's
    prompt, the account's AI usage), and nobody has answered it yet."""
    from backend.models import Node
    roots = Node.query.filter(
        Node.user_id == user.id, Node.started_from == STARTED_FROM,
        Node.parent_id.is_(None), Node.deleted_at.is_(None),
        Node.ai_usage == user.default_ai_usage,
    ).order_by(Node.created_at.desc(), Node.id.desc()).limit(WAITING_AMONG)
    for root in roots:
        if root.get_prompt_key() != prompt_key:
            continue
        asked = Node.query.filter(
            Node.parent_id == root.id, Node.node_type == "llm",
            Node.deleted_at.is_(None)).first()
        if asked is None or Node.query.filter(
                Node.parent_id == asked.id,
                Node.deleted_at.is_(None)).first() is not None:
            continue
        if (asked.get_content() or "") == question:
            return asked
    return None


def open_question(user, question, mode):
    """A thread that opens with *question* as Loore's first message, so
    the reply knows what was asked: the person's own prompt for the mode,
    as Voice and Text mode make theirs, and the question under it. No
    model call. One left unanswered is opened again, if it would be the
    same thread today. Returns the question's node. Commits."""
    from backend.models import Node
    from backend.utils.first_reflection import _model_account, reply_model
    from backend.utils.session_helpers import create_agentic_root
    from backend.utils.signup_reflection import PROMPT_KEYS
    from backend.utils.tokens import approximate_token_count
    waiting = _open_question_node(user, question, PROMPT_KEYS[mode])
    if waiting is not None:
        return waiting
    root = create_agentic_root(
        user.id, PROMPT_KEYS[mode], "private", user.default_ai_usage)
    root.started_from = STARTED_FROM
    model_id = reply_model(user)
    node = Node(user_id=_model_account(model_id).id, parent_id=root.id,
                human_owner_id=user.id, node_type="llm", llm_model=model_id,
                llm_task_status="completed", llm_task_progress=100,
                privacy_level="private", ai_usage=root.ai_usage,
                token_count=approximate_token_count(question))
    node.set_content(question)
    db.session.add(node)
    db.session.commit()
    return node


def is_question(node):
    """*node* is the question a page's thread opened with: Loore's
    message, not a model's (utils/cohort.by_loore_fields)."""
    from backend.models import Node
    if (node is None or node.node_type != "llm" or node.parent_id is None
            or node.llm_task_id is not None):
        return False
    root = db.session.get(Node, node.parent_id)
    return (root is not None and root.parent_id is None
            and root.started_from == STARTED_FROM)
