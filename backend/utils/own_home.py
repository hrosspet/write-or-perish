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
* A page is code only, so an entry that is deleted or set to None later
  leaves nothing behind in it. The one way a person's sentence could get
  in is the wish; ``own_words_in`` compares such a page with everything
  they have in writing, and it is not offered when it holds a piece of it
  or when that can't be found out.
* A page may read only what its first line names, and only what the person
  agreed to (``OwnHome.agreed_reads``).
* A question a page asks stands in its code word for word
  (``question_stands_in``): a page can't pass the person's writing to a
  model by putting it into a question.
"""
import html
import pathlib
import re
import unicodedata

from backend.extensions import db
from backend.models import OwnHome, OwnHomeProposal, UserArtifact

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
# How many words in a row make a piece of the person's writing: five
# happen by chance ("what did you hear today"), six rarely do.
OWN_WORDS_IN_A_ROW = 6
# The same for writing without spaces between words (Chinese, Japanese,
# Thai): this many characters in a row.
OWN_SIGNS_IN_A_ROW = 15
# Entries read at a time while a page is compared with them.
OWN_WORDS_CHUNK = 200
# A writing job that has not finished by then was lost (a restart).
WRITING_LOST_AFTER_SECONDS = 15 * 60

# Why a proposal has no page. The clients hold the sentences.
FAILURES = ("not_written", "own_words", "not_checked", "too_long",
            "provider", "interrupted", "usage")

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


def user_fields(user, config):
    """``own_home`` in the signed-in user's data; no key while off."""
    if not on(config):
        return {}
    row = row_of(user.id)
    return {"own_home": {"active": bool(row and row.active)}}


# ── The page's form ─────────────────────────────────────────────────────

_PAGE = re.compile(
    r'\A\s*<meta name="reads" content="([a-z ]*)"\s*/?>\s*'
    r'<style>(.*?)</style>\s*<script>(.*)</script>\s*\Z', re.S)


class PageRefused(Exception):
    """The page is not one Loore can run. ``code``: one of FAILURES;
    ``hint``: what the model is told (never anything of the person's);
    ``detail``: what the person is told besides the code's sentence."""

    def __init__(self, code, hint=None, detail=None):
        super().__init__(code)
        self.code, self.hint, self.detail = code, hint, detail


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


def read_answer(answer, base_code):
    """(says, code) from the model's answer; code is None when it only
    speaks (nothing of the wish can be done). PageRefused when the answer
    can't be used."""
    from backend.utils.text_edits import apply_text_edits
    answer = answer or ""
    page = _NEW_PAGE.search(answer)
    edits = [] if page else _EDIT.findall(answer)
    rest = _EDIT.sub("", _NEW_PAGE.sub("", answer))
    said = _SAY.search(rest)
    says = " ".join((said.group(1) if said else "").split())
    if not says:
        raise PageRefused("not_written", hint=(
            "The answer has no <say>: the person is told nothing."))
    says = says[:MAX_SAYS_CHARS]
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
    else:
        if "<edit>" in rest or "<page>" in rest or "<script" in rest:
            raise PageRefused("not_written", hint=(
                "The answer's <page> or <edit> is not complete."))
        return says, None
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
            f"{repair_sentence(repair_of)} Find the mistake and repair it; "
            "change nothing else. In <say>, tell them in one sentence that "
            "it is repaired and what was wrong, in words that someone who "
            "doesn't write programs understands.\n\nThe wish it was "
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


def repair_sentence(value):
    """What went wrong, for the model: the kind and the line of the
    script. Never an error's text: it can quote the person's writing."""
    kind, line = _REPAIR.match(value).groups()
    where = f" at line {line} of the script" if line else ""
    return {
        "error": f"it stopped with an error{where}.",
        "hang": "its script ran without end and was stopped.",
        "empty": "it drew nothing.",
        "busy": "it drew or asked many times a second without end and was "
                "stopped.",
        "big": "what it drew was larger than a page may be (200,000 "
               "characters or 3,000 elements).",
    }[kind]


# ── The person's own words ──────────────────────────────────────────────

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_JOINED = re.compile(r"""(['"`])\s*\+\s*(['"`])""")
_TAG = re.compile(r"</?[a-zA-Z][^<>]{0,300}>")
_UNSPACED = re.compile(
    r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff"
    r"\U00020000-\U0003ffff]")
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


def _code_runs(code):
    """The runs of the texts in a page's code: as they stand, with texts
    put together from parts joined, and without the tags between words."""
    joined = _plain(_JOINED.sub("", code or ""))
    return (_runs(_plain(code or "")) | _runs(joined)
            | _runs(_TAG.sub(" ", joined)))


def _letters(text):
    """*text* as its bare letters: HTML's names for characters resolved,
    typographic forms and accents made one, invisible characters gone."""
    text = unicodedata.normalize("NFKC", html.unescape(text or ""))
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    # An apostrophe joins: "that's" is one word however it is typed.
    return re.sub(r"(?<=\w)['\u2019\u02bc](?=\w)", "", text).casefold()


def _runs(text):
    """Every six words in a row of *text*, and every fifteen characters
    in a row of writing that has no spaces."""
    text = _letters(text)
    words = _WORD.findall(text)
    n, m = OWN_WORDS_IN_A_ROW, OWN_SIGNS_IN_A_ROW
    signs = "".join(_UNSPACED.findall(text))
    return ({tuple(words[i:i + n]) for i in range(len(words) - n + 1)}
            | {signs[i:i + m] for i in range(len(signs) - m + 1)})


def _own_texts(user_id):
    """(where, date, text) of everything the person has in writing here:
    intentions, to-do list, profile, artifacts, then every entry and
    reply, the newest first, whatever its AI usage and wherever it came
    from. Compared here, on the server; it goes nowhere else."""
    from backend.models import Node, UserProfile, UserTodo
    from backend.utils.encryption import prefetch_deks
    for kind, row in UserArtifact.latest_per_kind(user_id).items():
        yield ("intentions" if kind == "intentions" else "artifact", None,
               row.get_content() or "")
    for model, where in ((UserTodo, "todo"), (UserProfile, "profile")):
        row = model.query.filter_by(user_id=user_id).order_by(
            model.created_at.desc(), model.id.desc()).first()
        if row is not None:
            yield where, None, row.get_content() or ""
    below = None
    while True:
        # Not a session's prompt. A question that a page asked stands in
        # its session as Loore's message and is the page's, not theirs.
        rows = Node.query.filter(
            db.or_(Node.user_id == user_id, Node.human_owner_id == user_id),
            Node.deleted_at.is_(None), Node.prompt_key.is_(None),
            Node.content.isnot(None))
        if below is not None:
            rows = rows.filter(Node.id < below)
        rows = rows.order_by(Node.id.desc()).limit(OWN_WORDS_CHUNK).all()
        if not rows:
            return
        below = rows[-1].id
        prefetch_deks([n.content for n in rows])
        for node in rows:
            text = node.get_content() or ""
            if text and not is_question(node):
                yield "entry", node.created_at, text


def own_words_in(user_id, code, wish, base_code=None):
    """Where six words in a row of *code* stand in the person's writing:
    (where, date or None), else None.

    The model gets the wish and the present page and nothing else, so
    whatever of the person's writing is in a new page came with the wish:
    a sentence they pasted or said. Those words are looked for, in
    everything, not only in the latest; mostly there are none and nothing
    is read. A text that can't be read raises: then nobody knows, and the
    page is not offered (tasks/own_home)."""
    runs = _code_runs(code) & _runs(wish)
    if base_code:
        runs -= _code_runs(base_code)
    if not runs:
        return None
    for where, date, text in _own_texts(user_id):
        if text.startswith("ENC:v"):
            raise ValueError("a text could not be decrypted")
        if runs & _runs(text):
            return where, date
    return None


def question_stands_in(question, code):
    """*question* stands in *code* word for word (spaces and escapes
    aside)."""
    def flat(text):
        return " ".join(text.split())
    question = flat(question or "")
    return bool(question) and question in flat(_plain(code or ""))


# ── Forgetting ──────────────────────────────────────────────────────────

def drop_proposals(user_id):
    OwnHomeProposal.query.filter_by(user_id=user_id).delete(
        synchronize_session="fetch")


# ── A question of the page's own ────────────────────────────────────────

def _open_question_node(user_id, question):
    """The question's node in the newest thread the person's page opened,
    when it is the same question and nobody has answered it yet."""
    from backend.models import Node
    root = Node.query.filter(
        Node.user_id == user_id, Node.started_from == STARTED_FROM,
        Node.parent_id.is_(None), Node.deleted_at.is_(None),
    ).order_by(Node.created_at.desc(), Node.id.desc()).first()
    if root is None:
        return None
    asked = Node.query.filter(
        Node.parent_id == root.id, Node.node_type == "llm",
        Node.deleted_at.is_(None)).first()
    if asked is None or Node.query.filter(
            Node.parent_id == asked.id,
            Node.deleted_at.is_(None)).first() is not None:
        return None
    return asked if (asked.get_content() or "") == question else None


def open_question(user, question, mode):
    """A thread that opens with *question* as Loore's first message, so
    the reply knows what was asked: the person's own prompt for the mode,
    as Voice and Text mode make theirs, and the question under it. No
    model call. One left unanswered is opened again. Returns the
    question's node. Commits."""
    from backend.models import Node
    from backend.utils.first_reflection import _model_account, reply_model
    from backend.utils.session_helpers import create_agentic_root
    from backend.utils.signup_reflection import PROMPT_KEYS
    from backend.utils.tokens import approximate_token_count
    waiting = _open_question_node(user.id, question)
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
