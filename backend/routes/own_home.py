"""Routes of a person's own Home page (OWN_HOME_V1, utils/own_home.py;
docs/OWN-HOME.md). All of them answer for the signed-in person only, and
404 while the setting is off."""
import json
from datetime import datetime, timedelta

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from backend.extensions import db
from backend.models import OwnHomeProposal, UserArtifact
from backend.utils import own_home
from backend.utils.privacy import account_allows_ai
from backend.utils.timefmt import iso_utc

own_home_bp = Blueprint("own_home", __name__)


@own_home_bp.before_request
def _only_while_on():
    if not own_home.on(current_app.config):
        return jsonify({"error": "Not found"}), 404
    return None


def _refuse(message, code, status=400):
    return jsonify({"error": message, "code": code}), status


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _parts(code):
    """A page as the client runs it: its styles, its script, what it
    reads. All None for a proposal without a page."""
    if not code:
        return {"code": None, "css": None, "js": None, "reads": []}
    parts = own_home.parse_page(code)
    return {"code": code, "css": parts["css"], "js": parts["js"],
            "reads": parts["reads"]}


def _version_json(row, number, with_code=False):
    out = {"id": row.id, "number": number,
           "created_at": iso_utc(row.created_at),
           # What the person asked for, their own words.
           "wish": row.description or "",
           "reverted": row.generated_by == "revert"}
    if with_code:
        out.update(_parts(row.get_content() or ""))
    return out


def _state(row):
    """(status, failure). A job that was lost with a restart has failed."""
    if row.status == "writing" and datetime.utcnow() - row.created_at \
            > timedelta(seconds=own_home.WRITING_LOST_AFTER_SECONDS):
        return "failed", "interrupted"
    return row.status, row.failure


def _proposal_json(row, before=None):
    """*before*: the page they looked at before this one and have not
    kept, if there is one."""
    if row is None:
        return None
    status, failure = _state(row)
    out = {"id": row.id, "status": status, "wish": row.text("wish"),
           "failure": failure,
           "repair": bool(row.repair_of),
           "created_at": iso_utc(row.created_at),
           "before": _proposal_json(before)}
    if status == "ready":
        out.update(_parts(row.text("code")), says=row.text("says") or "")
    return out


def _proposals():
    """(the newest proposal, the page before it), each may be None."""
    rows = OwnHomeProposal.query.filter_by(user_id=current_user.id).order_by(
        OwnHomeProposal.id.desc()).all()
    return (rows[0] if rows else None,
            next((r for r in rows[1:] if r.code), None))


def _own_proposal_or_none(proposal_id):
    row = db.session.get(OwnHomeProposal, proposal_id)
    return row if row is not None and row.user_id == current_user.id else None


def _writer():
    """Which model writes, and why it can't right now (None: it can)."""
    from backend.utils.llm_nodes import pick_model_for_generation
    model_id = pick_model_for_generation(None, current_user)
    model = current_app.config["SUPPORTED_MODELS"].get(model_id) or {}
    return model_id, {
        "model": model.get("display_name") or model_id,
        "ai_off": not account_allows_ai(current_user),
    }


@own_home_bp.route("/", methods=["GET"])
@login_required
def get_own_home():
    """The person's page, what it may read, its memory, and the proposal
    that waits for them, if any."""
    row = own_home.row_of(current_user.id)
    page = own_home.current_page(current_user.id)
    memory = row.get_memory() if row else None
    return jsonify({
        "active": bool(row and row.active and page is not None),
        "page": _version_json(
            page, UserArtifact.version_count(current_user.id, own_home.KIND),
            with_code=True) if page is not None else None,
        "agreed_reads": (row.agreed_reads or "").split() if row else [],
        "memory": json.loads(memory) if memory else {},
        "proposal": _proposal_json(*_proposals()),
        "writer": _writer()[1],
    }), 200


@own_home_bp.route("/proposals", methods=["POST"])
@login_required
def ask_for_page():
    """{"wish", "from": "page" | "proposal" | "nothing"}: write a page.
    {"repair": "error:42", "from": "page" | "proposal"}: repair the page
    that did not run. ``id``: which proposal, the one on their screen
    (without it the newest with a page). ``stood``: the page to be repaired
    had been on the screen for a while. 202 {"proposal"}; the client asks
    for it again until it is ready."""
    data = _body()
    start = data.get("from") or "nothing"
    repair = data.get("repair")
    if start not in ("page", "proposal", "nothing") or (
            repair is not None and not own_home.valid_repair(repair)):
        return _refuse("Not a valid request.", "bad_request")
    wish = (data.get("wish") or "").strip() \
        if isinstance(data.get("wish"), str) else ""
    if len(wish) > own_home.MAX_WISH_CHARS:
        return _refuse(
            f"This is longer than {own_home.MAX_WISH_CHARS:,} characters.",
            "too_long")

    if not account_allows_ai(current_user):
        return _refuse(
            "Your account's AI usage is None, so no model can write a page. "
            "You can change it on the Account page.", "ai_off", 403)
    from backend.utils.llm_nodes import (
        read_only_model_refusal, read_only_model_response)
    from backend.utils.spend import spend_cap_response, user_is_capped
    from backend.utils.subscriptions import (
        ai_replies_allowed, subscription_required_response)
    model_id, _ = _writer()
    refused = read_only_model_refusal(model_id)
    if refused is not None:
        return read_only_model_response(refused)
    if not ai_replies_allowed(current_user):
        return subscription_required_response(current_user)
    if user_is_capped(current_user):
        return spend_cap_response(current_user)

    if not own_home.take_turn(current_user.id):
        return _refuse("Loore is still writing your page.", "writing", 409)
    last, before = _proposals()
    if last is not None and _state(last)[0] == "writing":
        return _refuse("Loore is still writing your page.", "writing", 409)
    with_page = [r for r in (last, before) if r is not None and r.code]
    # The page they have looked at and not kept stays until there is
    # another one: an answer without a page changes nothing on it.
    stays = with_page[0] if with_page else None
    base = says = None
    if start == "page":
        page = own_home.current_page(current_user.id)
        if page is None:
            return _refuse("There is no page yet.", "no_page", 404)
        base = page.get_content()
        wish = wish or (page.description or "")
    elif start == "proposal":
        stays = next((r for r in with_page
                      if data.get("id") in (None, r.id)), None)
        if stays is None:
            return _refuse("There is no page yet.", "no_page", 404)
        base = stays.text("code")
        if repair:
            # What Loore said of the page still holds once it is repaired.
            wish, says = stays.text("wish"), stays.text("says")
            if data.get("stood") is not True:
                # It never ran: nothing to come back to but the one before.
                stays = before if stays is last else None
    if repair and base is None:
        return _refuse("There is no page yet.", "no_page", 404)
    if not wish and not repair:
        return _refuse("Say what you would like to meet here.", "no_wish")

    own_home.drop_proposals(current_user.id, but=stays and stays.id)
    row = OwnHomeProposal(user_id=current_user.id, status="writing",
                          model_id=model_id, repair_of=repair)
    row.put(wish=wish, base_code=base, says=says or None)
    db.session.add(row)
    db.session.commit()
    from backend.tasks.own_home import write_own_home
    try:
        write_own_home.delay(row.id)
    except Exception:  # noqa: BLE001
        current_app.logger.error("Own home: the job could not be queued")
        row.status, row.failure = "failed", "interrupted"
        db.session.commit()
    return jsonify({"proposal": _proposal_json(row, stays)}), 202


@own_home_bp.route("/proposals/<int:proposal_id>", methods=["GET"])
@login_required
def get_proposal(proposal_id):
    row = _own_proposal_or_none(proposal_id)
    if row is None:
        return _refuse("Not found", "gone", 404)
    last, before = _proposals()
    return jsonify({"proposal": _proposal_json(
        row, before if row is last else None)}), 200


@own_home_bp.route("/proposals/<int:proposal_id>", methods=["DELETE"])
@login_required
def drop_proposal(proposal_id):
    """"Stop" while it is written: only this one goes. A page they looked
    at before it is there again."""
    row = _own_proposal_or_none(proposal_id)
    if row is None:
        return _refuse("Not found", "gone", 404)
    db.session.delete(row)
    db.session.commit()
    return "", 204


@own_home_bp.route("/proposals", methods=["DELETE"])
@login_required
def drop_proposals():
    """"Leave it as it was": every page they have not kept is deleted.
    Nothing else changes."""
    own_home.drop_proposals(current_user.id)
    db.session.commit()
    return "", 204


def _memory_of(data):
    """(text or None, refusal or None) of a request's ``memory``."""
    memory = data.get("memory")
    if memory is None:
        return None, None
    if not isinstance(memory, dict):
        return None, _refuse("Not a valid request.", "bad_request")
    text = json.dumps(memory, ensure_ascii=False, separators=(",", ":"))
    if len(text) > own_home.MAX_MEMORY_CHARS:
        return None, _refuse(
            "A page can keep at most "
            f"{own_home.MAX_MEMORY_CHARS:,} characters.", "too_long", 413)
    return text, None


def _reads_missing(code, row):
    agreed = (row.agreed_reads or "").split()
    return [n for n in own_home.reads_of(code) if n not in agreed]


@own_home_bp.route("/proposals/<int:proposal_id>/keep", methods=["POST"])
@login_required
def keep_proposal(proposal_id):
    """"Keep it": the page becomes the newest version and Home shows it.
    ``memory``: what the person set on the page while they looked at it."""
    row = _own_proposal_or_none(proposal_id)
    if row is None:
        return _refuse("Not found", "gone", 404)
    code = row.text("code") if row.status == "ready" else None
    if not code:
        return _refuse("There is no page to keep.", "no_page", 409)
    memory, refusal = _memory_of(_body())
    if refusal is not None:
        return refusal
    settings = own_home.row_of(current_user.id, make=True)
    if _reads_missing(code, settings):
        return _refuse("The person has not agreed to what the page reads.",
                       "not_agreed", 409)
    page = UserArtifact(
        user_id=current_user.id, kind=own_home.KIND,
        generated_by=(row.model_id or "loore")[:64], tokens_used=0,
        privacy_level="private", ai_usage="chat")
    page.set_content(code)
    page.title = "Home"
    own_home.put_wish(page, row.text("wish"))
    db.session.add(page)
    settings.active = True
    if memory is not None:
        settings.set_memory(memory)
    # One that is being written in another window goes on.
    last, _ = _proposals()
    own_home.drop_proposals(
        current_user.id,
        but=last.id if _state(last)[0] == "writing" else None)
    db.session.commit()
    return get_own_home()


@own_home_bp.route("/agree", methods=["POST"])
@login_required
def agree():
    """The person agrees that their page reads these things. What they
    agreed to before stays."""
    reads = _body().get("reads")
    if not isinstance(reads, list) or any(
            n not in own_home.READS for n in reads):
        return _refuse("Not a valid request.", "bad_request")
    row = own_home.row_of(current_user.id, make=True)
    agreed = set((row.agreed_reads or "").split()) | set(reads)
    row.agreed_reads = " ".join(n for n in own_home.READS if n in agreed)
    db.session.commit()
    return jsonify({"agreed_reads": row.agreed_reads.split()}), 200


@own_home_bp.route("/show", methods=["POST"])
@login_required
def show():
    """{"own": true | false}: whose Home is shown. Nothing is deleted."""
    own = _body().get("own")
    if not isinstance(own, bool):
        return _refuse("Not a valid request.", "bad_request")
    if own and own_home.current_page(current_user.id) is None:
        return _refuse("There is no page yet.", "no_page", 404)
    row = own_home.row_of(current_user.id, make=True)
    row.active = own
    db.session.commit()
    return jsonify({"active": row.active}), 200


@own_home_bp.route("/memory", methods=["PUT"])
@login_required
def keep_memory():
    data = _body()
    memory, refusal = _memory_of(data)
    if refusal is not None:
        return refusal
    if memory is None:
        return _refuse("Not a valid request.", "bad_request")
    row = own_home.row_of(current_user.id, make=True)
    row.set_memory(memory)
    db.session.commit()
    return "", 204


@own_home_bp.route("/versions", methods=["GET"])
@login_required
def list_versions():
    """Every page the person kept, newest first."""
    rows = UserArtifact.live().filter_by(
        user_id=current_user.id, kind=own_home.KIND).order_by(
        UserArtifact.created_at.desc(), UserArtifact.id.desc()).all()
    from backend.utils.encryption import prefetch_deks
    prefetch_deks([r.description_enc for r in rows])
    return jsonify({"versions": [
        _version_json(row, len(rows) - i) for i, row in enumerate(rows)
    ]}), 200


def _own_version(version_id):
    row = UserArtifact.get_live(version_id)
    if (row is None or row.user_id != current_user.id
            or row.kind != own_home.KIND):
        return None
    return row


@own_home_bp.route("/versions/<int:version_id>", methods=["GET"])
@login_required
def get_version(version_id):
    from backend.utils.artifact_versions import version_number
    row = _own_version(version_id)
    if row is None:
        return _refuse("Not found", "gone", 404)
    return jsonify({"version": _version_json(
        row, version_number(row), with_code=True)}), 200


@own_home_bp.route("/versions/<int:version_id>/use", methods=["POST"])
@login_required
def use_version(version_id):
    """"Use this page": an earlier page becomes the newest version, as a
    revert of any artifact does, and Home shows it."""
    old = _own_version(version_id)
    if old is None:
        return _refuse("Not found", "gone", 404)
    settings = own_home.row_of(current_user.id, make=True)
    if _reads_missing(old.get_content() or "", settings):
        return _refuse("The person has not agreed to what the page reads.",
                       "not_agreed", 409)
    latest = own_home.current_page(current_user.id)
    if latest.id != old.id:
        new = UserArtifact(
            user_id=current_user.id, kind=own_home.KIND,
            generated_by="revert", tokens_used=0,
            privacy_level=old.privacy_level, ai_usage=old.ai_usage)
        new.content = old.content
        new.title, new.description = old.title, old.description
        db.session.add(new)
    settings.active = True
    db.session.commit()
    return get_own_home()


@own_home_bp.route("/question", methods=["POST"])
@login_required
def ask_question():
    """{"question", "mode": "voice" | "text"}: a thread that opens with a
    question of the person's own page. Only a question that stands in the
    page's code: one the page built from the person's writing could carry
    an entry marked None to a model."""
    data = _body()
    question, mode = data.get("question"), data.get("mode")
    if mode not in ("voice", "text") or not isinstance(question, str):
        return _refuse("Not a valid request.", "bad_request")
    question = " ".join(question.split())
    if not question or len(question) > own_home.MAX_QUESTION_CHARS:
        return _refuse("Not a valid request.", "bad_request")
    page = own_home.current_page(current_user.id)
    if page is None or not own_home.question_stands_in(
            question, page.get_content() or ""):
        return _refuse("This question doesn't stand in the page.",
                       "not_in_page", 409)
    if not account_allows_ai(current_user):
        # No model will answer: a plain entry, the question above it.
        return jsonify({"node_id": None}), 200
    node = own_home.open_question(current_user, question, mode)
    return jsonify({"node_id": node.id}), 200
