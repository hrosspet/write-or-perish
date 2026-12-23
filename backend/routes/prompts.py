from flask import Blueprint, current_app, jsonify, request
from flask_login import login_required, current_user
from backend.models import UserPrompt
from backend.extensions import db
from backend.utils.timefmt import iso_utc
from backend.utils.request_size import LONG_TEXT_MAX_BODY_BYTES, body_limit
from backend.utils.placeholders import (
    UserExportValidationError, check_user_export_plan,
    validate_user_export_placeholders,
)
from backend.utils.prompts import (
    PROMPT_DEFAULTS, load_default_prompt, default_prompt_hash,
)

prompts_bp = Blueprint("prompts", __name__)


def _edit_count(prompt_key):
    """Number of user edits (DB rows) for this prompt."""
    return UserPrompt.query.filter_by(
        user_id=current_user.id, prompt_key=prompt_key
    ).count()


def _is_default_updated(prompt):
    """Check whether the file default has changed since this row was created.

    Returns True when the user should be notified (customised or reverted rows
    whose underlying default has moved on).  Returns False for ``generated_by
    == "default"`` rows because those are auto-upgraded transparently.
    """
    if prompt.generated_by == "default":
        return False
    # The first letters' reflection: a version Loore made ("cohort", the
    # person's default) is Loore's text, as a "default" row is; one the
    # person saved falls behind when the template changes, as any other.
    if _is_reflection(prompt.prompt_key):
        from backend.utils.cohort import PERSON_PROMPT_WRITERS
        if prompt.generated_by not in PERSON_PROMPT_WRITERS:
            return False
    current = default_prompt_hash(prompt.prompt_key)
    if current is None:
        return False
    return prompt.based_on_default_hash != current


def _auto_upgraded_content(prompt):
    """Return the file default if this is a stale auto-upgrade row."""
    if prompt.generated_by == "default":
        current = default_prompt_hash(prompt.prompt_key)
        if current and prompt.based_on_default_hash != current:
            return load_default_prompt(prompt.prompt_key)
    return prompt.get_content()


def _is_reflection(prompt_key):
    """The first letters' reflection prompt (`cohort` in PROMPT_DEFAULTS)."""
    return bool((PROMPT_DEFAULTS.get(prompt_key) or {}).get('cohort'))


def _editable(prompt_key):
    """Whether the current user may change this prompt: not an admin one
    for anyone but an admin; the first letters' reflection only for the
    person whose own filled prompt it is (an account bound to a live
    invitation; the founder reads the template)."""
    meta = PROMPT_DEFAULTS.get(prompt_key) or {}
    if meta.get('cohort'):
        from backend.utils.cohort import may_edit_reflection_prompt
        return may_edit_reflection_prompt(current_user)
    return not meta.get('admin') or getattr(current_user, "is_admin", False) is True


def _default_content(prompt_key):
    """The prompt's default for the current user: the file's text, and for
    the first letters' reflection, the person's own prompt as Loore makes
    it now (their letter and question filled in, never the template with
    its placeholders); the founder, bound to no invitation, gets the
    template."""
    if _is_reflection(prompt_key):
        from backend.utils.cohort import reflection_prompt_for
        own = reflection_prompt_for(current_user)
        if own is not None:
            return own
    return load_default_prompt(prompt_key)


def _listed_for_current_user(meta):
    """A prompt the Prompts page lists for the current user: not a hidden
    one, admin ones for admins, the first letters' for a founder and
    invited people while COHORT_V1 is on, and one behind a switch (the
    news glean's, NEWS_GLEAN_V1) only while its switch is on."""
    if meta.get('hidden'):
        return False
    if meta.get('admin') and not getattr(current_user, "is_admin", False):
        return False
    if meta.get('flag') and not current_app.config.get(meta['flag']):
        return False
    if meta.get('cohort'):
        from backend.utils.cohort import is_cohort_person
        return is_cohort_person(current_user.id)
    return True


def _serialize_prompt(prompt, version_number):
    return {
        "id": prompt.id,
        "prompt_key": prompt.prompt_key,
        "title": prompt.title,
        "content": _auto_upgraded_content(prompt),
        "generated_by": prompt.generated_by,
        "created_at": iso_utc(prompt.created_at),
        "version_number": version_number,
        "default_updated": _is_default_updated(prompt),
        "editable": _editable(prompt.prompt_key),
    }


@prompts_bp.route("/", methods=["GET"])
@login_required
def list_prompts():
    """List all prompt keys with their latest version for the current user."""
    prompts = []
    for key, meta in PROMPT_DEFAULTS.items():
        if not _listed_for_current_user(meta):
            continue
        latest = UserPrompt.query.filter_by(
            user_id=current_user.id, prompt_key=key
        ).order_by(UserPrompt.created_at.desc()).first()

        if latest:
            content = _auto_upgraded_content(latest)
            prompts.append({
                "prompt_key": key,
                "title": meta['title'],
                "preview": content[:150] if content else "",
                "version_number": _edit_count(key),
                "generated_by": latest.generated_by,
                "created_at": iso_utc(latest.created_at),
                "default_updated": _is_default_updated(latest),
                "editable": _editable(key),
            })
        else:
            content = _default_content(key)
            prompts.append({
                "prompt_key": key,
                "title": meta['title'],
                "preview": content[:150] if content else "",
                "version_number": 0,
                "generated_by": "default",
                "created_at": None,
                "default_updated": False,
                "editable": _editable(key),
            })

    return jsonify({"prompts": prompts}), 200


@prompts_bp.route("/<prompt_key>", methods=["GET"])
@login_required
def get_prompt(prompt_key):
    """Get the active version of a specific prompt."""
    if prompt_key not in PROMPT_DEFAULTS:
        return jsonify({"error": "Unknown prompt key"}), 404

    meta = PROMPT_DEFAULTS[prompt_key]
    latest = UserPrompt.query.filter_by(
        user_id=current_user.id, prompt_key=prompt_key
    ).order_by(UserPrompt.created_at.desc()).first()

    if latest:
        return jsonify({
            "prompt": _serialize_prompt(latest, _edit_count(prompt_key))
        }), 200
    else:
        content = _default_content(prompt_key)
        return jsonify({
            "prompt": {
                "id": None,
                "prompt_key": prompt_key,
                "title": meta['title'],
                "content": content,
                "generated_by": "default",
                "created_at": None,
                "version_number": 0,
                "default_updated": False,
                "editable": _editable(prompt_key),
            }
        }), 200


def _admin_prompt_refused(prompt_key):
    """A 403 when a non-admin tries to change an admin prompt (the read
    prompts, #435): a user's saved version would run on every glean of
    theirs. The list route already hides these from non-admins. Reads the
    role of the request's user, loaded for this request; anything but an
    explicit admin is refused."""
    meta = PROMPT_DEFAULTS.get(prompt_key) or {}
    if meta.get('admin', False) is not False and (
            getattr(current_user, "is_admin", False) is not True):
        return jsonify({"error": "This prompt can't be changed."}), 403
    # The first letters' reflection prompt: only the person whose own
    # filled prompt it is changes it (_editable); the founder and anyone
    # else are refused.
    if meta.get('cohort') and not _editable(prompt_key):
        return jsonify({"error": "This prompt can't be changed."}), 403
    return None


@prompts_bp.route("/<prompt_key>", methods=["PUT"])
@body_limit(LONG_TEXT_MAX_BODY_BYTES)
@login_required
def update_prompt(prompt_key):
    """Save a new version of a prompt."""
    if prompt_key not in PROMPT_DEFAULTS:
        return jsonify({"error": "Unknown prompt key"}), 404
    refused = _admin_prompt_refused(prompt_key)
    if refused is not None:
        return refused

    data = request.get_json() or {}
    content = data.get("content")

    if content is None or not content.strip():
        return jsonify({"error": "Content is required"}), 400

    # A saved prompt runs on every thread started under it, so check its
    # {user_export} placeholders here as well as at generation time:
    # unknown keys, and the plan gate on an uncapped export. Raises with
    # the user-facing message the page shows as a toast.
    try:
        validate_user_export_placeholders(content, user_id=current_user.id)
        check_user_export_plan(
            content,
            unrestricted_allowed=current_user.has_unrestricted_export,
            user_id=current_user.id,
        )
        # {ca_tweets} in a saved prompt is for admins: a user's reads
        # come only from the read prompts Glean attaches (#435).
        from backend.utils.placeholders import check_ca_tweets_access
        check_ca_tweets_access(content, current_user)
    except UserExportValidationError as e:
        return jsonify({"error": str(e)}), 400

    meta = PROMPT_DEFAULTS[prompt_key]
    prompt = UserPrompt(
        user_id=current_user.id,
        prompt_key=prompt_key,
        title=meta['title'],
        generated_by="user",
        based_on_default_hash=default_prompt_hash(prompt_key),
    )
    prompt.set_content(content)
    db.session.add(prompt)
    db.session.commit()

    return jsonify({
        "prompt": _serialize_prompt(prompt, _edit_count(prompt_key))
    }), 200


@prompts_bp.route("/<prompt_key>/versions", methods=["GET"])
@login_required
def get_prompt_versions(prompt_key):
    """List all versions for a specific prompt, including the file default."""
    if prompt_key not in PROMPT_DEFAULTS:
        return jsonify({"error": "Unknown prompt key"}), 404

    all_versions = UserPrompt.query.filter_by(
        user_id=current_user.id, prompt_key=prompt_key
    ).order_by(UserPrompt.created_at.desc()).all()

    total = len(all_versions)
    versions = []
    for i, p in enumerate(all_versions):
        versions.append({
            "id": p.id,
            "generated_by": p.generated_by,
            "created_at": iso_utc(p.created_at),
            "version_number": total - i,
        })

    # Append the file default as v0
    versions.append({
        "id": "default",
        "generated_by": "default",
        "created_at": None,
        "version_number": 0,
    })

    return jsonify({"versions": versions}), 200


@prompts_bp.route("/<prompt_key>/default", methods=["GET"])
@login_required
def get_default_prompt(prompt_key):
    """Get the original file default content for a prompt (for the first
    letters' reflection, the person's own prompt as Loore makes it now:
    _default_content)."""
    if prompt_key not in PROMPT_DEFAULTS:
        return jsonify({"error": "Unknown prompt key"}), 404

    content = _default_content(prompt_key)
    return jsonify({
        "prompt": {
            "id": "default",
            "content": content,
            "generated_by": "default",
            "created_at": None,
        }
    }), 200


@prompts_bp.route("/<prompt_key>/versions/<int:version_id>", methods=["GET"])
@login_required
def get_prompt_version(prompt_key, version_id):
    """Get content of a specific version."""
    prompt = UserPrompt.query.get_or_404(version_id)

    if prompt.user_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    if prompt.prompt_key != prompt_key:
        return jsonify({"error": "Version does not belong to this prompt"}), 400

    return jsonify({
        "prompt": {
            "id": prompt.id,
            "content": prompt.get_content(),
            "generated_by": prompt.generated_by,
            "created_at": iso_utc(prompt.created_at),
        }
    }), 200


@prompts_bp.route("/<prompt_key>/revert/<int:version_id>", methods=["POST"])
@login_required
def revert_prompt(prompt_key, version_id):
    """Create a new version from a historical one."""
    if prompt_key not in PROMPT_DEFAULTS:
        return jsonify({"error": "Unknown prompt key"}), 404
    refused = _admin_prompt_refused(prompt_key)
    if refused is not None:
        return refused

    old_prompt = UserPrompt.query.get_or_404(version_id)

    if old_prompt.user_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    if old_prompt.prompt_key != prompt_key:
        return jsonify({"error": "Version does not belong to this prompt"}), 400
    # The restored text passes the same {ca_tweets} check as a save: an
    # older version must not bring back what a save refuses (#435).
    from backend.utils.placeholders import check_ca_tweets_access
    try:
        check_ca_tweets_access(old_prompt.get_content(), current_user)
    except UserExportValidationError as e:
        return jsonify({"error": str(e)}), 400

    meta = PROMPT_DEFAULTS[prompt_key]
    new_prompt = UserPrompt(
        user_id=current_user.id,
        prompt_key=prompt_key,
        title=meta['title'],
        generated_by="revert",
        based_on_default_hash=default_prompt_hash(prompt_key),
    )
    new_prompt.content = old_prompt.content
    db.session.add(new_prompt)
    db.session.commit()

    return jsonify({
        "prompt": _serialize_prompt(new_prompt, _edit_count(prompt_key))
    }), 200


@prompts_bp.route("/<prompt_key>/revert-to-default", methods=["POST"])
@login_required
def revert_to_default(prompt_key):
    """Create a new version from the file default."""
    if prompt_key not in PROMPT_DEFAULTS:
        return jsonify({"error": "Unknown prompt key"}), 404
    refused = _admin_prompt_refused(prompt_key)
    if refused is not None:
        return refused

    content = _default_content(prompt_key)
    if not content:
        return jsonify({"error": "Default prompt not found"}), 404

    if _is_reflection(prompt_key):
        # The person's default is their own filled prompt, kept as Loore's
        # version ("cohort", as the thread made ahead keeps it), never a
        # "default" row: those are read back as the file's template.
        from backend.utils.cohort import reflection_prompt_version
        new_prompt = reflection_prompt_version(current_user.id, content)
        db.session.commit()
        return jsonify({
            "prompt": _serialize_prompt(new_prompt, _edit_count(prompt_key))
        }), 200

    meta = PROMPT_DEFAULTS[prompt_key]
    new_prompt = UserPrompt(
        user_id=current_user.id,
        prompt_key=prompt_key,
        title=meta['title'],
        generated_by="default",
        based_on_default_hash=default_prompt_hash(prompt_key),
    )
    new_prompt.set_content(content)
    db.session.add(new_prompt)
    db.session.commit()

    return jsonify({
        "prompt": _serialize_prompt(new_prompt, _edit_count(prompt_key))
    }), 200


@prompts_bp.route("/<prompt_key>/acknowledge-default", methods=["POST"])
@login_required
def acknowledge_default(prompt_key):
    """Dismiss the 'default updated' notification.

    Updates the stored hash on the latest DB row so the user won't be
    notified again until the next file-default change.
    """
    if prompt_key not in PROMPT_DEFAULTS:
        return jsonify({"error": "Unknown prompt key"}), 404
    refused = _admin_prompt_refused(prompt_key)
    if refused is not None:
        return refused

    latest = UserPrompt.query.filter_by(
        user_id=current_user.id, prompt_key=prompt_key
    ).order_by(UserPrompt.created_at.desc()).first()

    if not latest:
        return jsonify({"error": "No prompt to acknowledge"}), 404

    latest.based_on_default_hash = default_prompt_hash(prompt_key)
    db.session.commit()

    return jsonify({
        "prompt": _serialize_prompt(latest, _edit_count(prompt_key))
    }), 200
