"""Introductions' routes (INTRODUCTIONS_V1, off by default). The contract,
field by field, is in docs/INTRODUCTIONS.md, "Server interface".

* introductions_bp (/api/introductions): signed in, whoever searched and
  whoever they ask to be introduced to. Every route answers 404 while the
  feature is not available to the account.
* introduction_page_bp (/api/introductions/page): the person written to,
  with the link and without an account. The only thing it reads of a
  session is whether this is the user who made the page: they hold the
  link too, and must not answer for the other person.
"""
import unicodedata
from functools import wraps

from flask import Blueprint, jsonify, request
from flask_login import current_user

from backend.extensions import db
from backend.utils import intention_matching as matching
from backend.utils import introduction_jobs as jobs
from backend.utils import introduction_notes as notes
from backend.utils import introduction_requests as requests

introductions_bp = Blueprint("introductions_bp", __name__)
introduction_page_bp = Blueprint("introduction_page_bp", __name__)

# INTRODUCED NUMBERS (heuristics, 2026-12-22). Answers from one client
# (send_limits.client_bucket): somebody answers once and may change their
# mind. A token has 192 random bits, so the limit is not what keeps
# strangers out; it keeps a script from making the server write.
ANSWER_LIMITS = ((15 * 60, 20), (24 * 3600, 100))
NOT_FOUND = "Not found"


def _not_found():
    return jsonify({"error": NOT_FOUND}), 404


@introductions_bp.before_request
def _gate():
    if not jobs.introductions_on():
        return _not_found()
    if not current_user.is_authenticated:
        return jsonify({"error": "Authentication required"}), 401
    if not jobs.introductions_available(current_user):
        return _not_found()
    return None


@introduction_page_bp.before_request
def _page_gate():
    if not jobs.introductions_on():
        return _not_found()
    return None


@introduction_page_bp.after_request
def _no_store(response):
    """A page is a message to one person: never cached, never indexed."""
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _error_answers(view):
    """A view that raises IntroductionError answers with it."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except jobs.IntroductionError as e:
            db.session.rollback()
            return jsonify({"error": e.message, "code": e.code}), e.status
    return wrapped


def _invalid(sentence):
    return jobs.IntroductionError(sentence, 400, "invalid")


def _body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise _invalid("The request has no JSON object.")
    return data


def _text(data, key, most, name):
    """The trimmed string data[key], "" when absent."""
    value = data.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise _invalid(f"{name} must be text.")
    value = value.strip()
    if len(value) > most:
        raise _invalid(f"{name} is longer than {most:,} characters.")
    return value


def _message_texts(data):
    return (_text(data, "message", jobs.MAX_MESSAGE_CHARS, "The message"),
            _text(data, "for_them", jobs.MAX_MESSAGE_CHARS,
                  "The part for them"))


def _visible(text, what):
    """*text* on one line, without line breaks and other control
    characters, characters that cannot be seen or that turn the writing
    direction, and halves of a character."""
    if any(unicodedata.category(c) in ("Cc", "Zl", "Zp", "Cf", "Cs")
           for c in text):
        raise _invalid(f"{what} must be one line, without hidden "
                       "characters.")
    return text


def _name(data):
    """The name others read of the user, or None when the request has
    none. It is freely chosen, so it must not pass for Loore, for an
    address or for somebody's account, nor hide what it says; the
    account's username is shown beside it (jobs.page_json,
    introduction_requests.person_json)."""
    name = data.get("name")
    if name is None:
        return None
    if isinstance(name, str):
        # One form for each letter: a fullwidth "@" is an "@".
        name = unicodedata.normalize("NFKC", name)
    name = _text({"name": name}, "name", jobs.MAX_NAME_CHARS, "The name")
    if not name:
        raise _invalid("The name is empty.")
    _visible(name, "The name")
    lowered = name.casefold()
    if "loore" in lowered:
        raise _invalid("The name can't contain \"Loore\": it is your "
                       "name, not Loore's.")
    if any(mark in lowered for mark in ("@", "://", "www.")):
        raise _invalid("The name can't be an address or a handle.")
    return name


# ── The user ────────────────────────────────────────────────────────────

@introductions_bp.route("", methods=["GET"])
def get_introductions():
    return jsonify(jobs.overview(current_user))


@introductions_bp.route("/line-on-home", methods=["GET"])
def line_on_home():
    """{"line"}: that somebody waits for the user's answer, or null."""
    return jsonify({"line": requests.line_on_home(current_user)})


@introductions_bp.route("/card", methods=["PUT"])
@_error_answers
def put_card():
    """What others read of the person in an introduction, and the contact
    they give once both said yes. A text the request leaves out stays."""
    data = _body()
    card = requests.card_of(current_user.id)
    if "name" in data:
        card["name"] = _name(data) if data["name"] else ""
    for key, most, what in (
            ("about", requests.MAX_ABOUT_CHARS, "The sentence about you"),
            ("contact", requests.MAX_CONTACT_CHARS, "The contact")):
        if key in data:
            card[key] = _visible(_text(data, key, most, what), what)
    requests.save_card(current_user, card)
    return jsonify(requests.card_json(current_user))


@introductions_bp.route("/search", methods=["POST"])
@_error_answers
def start_search():
    return jsonify(jobs.search_json(jobs.start_search(current_user))), 202


@introductions_bp.route("/<int:introduction_id>", methods=["GET"])
@_error_answers
def get_introduction(introduction_id):
    """For either of the two: whoever searched, and whom they asked."""
    return jsonify({**requests.one(current_user, introduction_id),
                    "card": requests.card_json(current_user),
                    "sender": jobs.sender_of(current_user)})


@introductions_bp.route("/<int:introduction_id>", methods=["PATCH"])
@_error_answers
def patch_introduction(introduction_id):
    data = _body()
    row = jobs.own_introduction(current_user, introduction_id)
    state = data.get("state", row.state)
    if state not in jobs.STATES or (
            state == "written" and row.public_person_id is None):
        raise _invalid("The state is new, written or set_aside.")
    reason = data.get("reason")
    if reason is not None and reason not in jobs.REASONS:
        raise _invalid("That reason is not one of the four.")
    note = _text(data, "note", jobs.MAX_NOTE_CHARS, "The note") or None
    if row.public_person_id is None:
        row = requests.mark(current_user, introduction_id, state, reason,
                            note)
    else:
        row = jobs.change(
            current_user, introduction_id,
            lambda r: jobs.set_state(r, state, reason, note),
            archive=False)
    return jsonify(jobs.introduction_json(row))


# Between two accounts (utils/introduction_requests.py)

@introductions_bp.route("/<int:introduction_id>/ask",
                        methods=["POST", "DELETE"])
@_error_answers
def ask(introduction_id):
    """"Introduce us", and taking it back. null: taken back, and the page
    does not show it any more."""
    if request.method == "POST":
        return jsonify(jobs.introduction_json(
            requests.ask(current_user, introduction_id)))
    row = requests.withdraw(current_user, introduction_id)
    return jsonify(jobs.introduction_json(row) if row is not None
                   and matching.shown([row]) else None)


@introductions_bp.route("/<int:introduction_id>/answer", methods=["POST"])
@_error_answers
def answer(introduction_id):
    """The other person's answer, signed in."""
    kind = _body().get("kind")
    if kind not in requests.ANSWERS:
        raise _invalid("The answer is yes or no.")
    return jsonify({"theirs": requests.answer(
        current_user, introduction_id, kind)})


@introductions_bp.route("/<int:introduction_id>/think", methods=["POST"])
@_error_answers
def think(introduction_id):
    """The introduction as a reference for a private entry."""
    return jsonify(notes.attach(current_user, introduction_id)), 201


# With somebody of the archive: a message the user sends themselves

@introductions_bp.route("/<int:introduction_id>/message/draft",
                        methods=["POST"])
@_error_answers
def draft_message(introduction_id):
    row = jobs.start_message(current_user, introduction_id)
    return jsonify(jobs.introduction_json(row)), 202


@introductions_bp.route("/<int:introduction_id>/message", methods=["PUT"])
@_error_answers
def put_message(introduction_id):
    message, for_them = _message_texts(_body())
    return jsonify(jobs.introduction_json(jobs.change(
        current_user, introduction_id,
        lambda row: jobs.save_message(row, message, for_them))))


@introductions_bp.route("/<int:introduction_id>/page", methods=["POST"])
@_error_answers
def make_page(introduction_id):
    data = _body()
    message, for_them = _message_texts(data)
    if not message:
        raise _invalid("The message is empty.")
    return jsonify(jobs.introduction_json(jobs.make_page(
        current_user, introduction_id, message, for_them,
        _name(data))))


@introductions_bp.route("/<int:introduction_id>/page", methods=["DELETE"])
@_error_answers
def remove_page(introduction_id):
    return jsonify(jobs.introduction_json(jobs.change(
        current_user, introduction_id, jobs.take_page_down)))


# ── The person written to ───────────────────────────────────────────────

@introduction_page_bp.route("/<token>", methods=["GET"])
def get_page(token):
    row = jobs.page_by_token(token)
    if row is None:
        return _not_found()
    return jsonify(jobs.page_json(row, current_user))


@introduction_page_bp.route("/<token>/answer", methods=["POST"])
@_error_answers
def answer_page(token):
    from backend.utils import send_limits
    if send_limits.claim("introduction-answer", "client",
                         send_limits.client_bucket(request.remote_addr),
                         ANSWER_LIMITS) is None:
        return jsonify({"code": "too_many_requests", "error": (
            "Too many answers from here. Please try again in a few "
            "minutes.")}), 429
    data = _body()
    kind = data.get("kind")
    if kind not in jobs.ANSWERS:
        raise _invalid("The answer is yes, no or leave_out.")
    row = jobs.answer_page(token, kind, _text(
        data, "note", jobs.MAX_NOTE_CHARS, "The note") or None,
        current_user)
    if row is None:
        return _not_found()
    return jsonify(jobs.page_json(row, current_user))
