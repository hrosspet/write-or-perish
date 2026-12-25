"""Who wrote the current intentions version (#412).

An intentions version has one of three kinds of writer:

* an inference run, which builds the intentions from scratch from the
  user's writing: the admin "Infer intentions" task (tasks/intentions.py)
  and backend/scripts/backfill_intentions.py. They are the only writers
  that record the LLM tokens the version cost (tokens_used > 0), and a
  dump carries tokens_used, so a version loaded by load_user.py keeps its
  origin;
* the user, saving or restoring a version on the artifacts page
  (generated_by "user", "manual" or "revert", tokens_used 0);
* a conversation, through the update_artifact tool (generated_by the
  reply's model or "agentic_session", tokens_used 0).

The user's edit wins (Peter, 2026-10-02). Since A.167 every new list is
made by one run (utils/intentions_windows) that merges the person's own
versions into it (``is_own``, at the dates they were saved), so nothing
of theirs is replaced and nobody is asked. A version they save while the
run's merge is out is kept, and the run's list is not saved
(``own_base``, ``own_moved``). The confirmation below (``may_replace``)
still guards what the earlier one-call path left: a batch submitted
before A.167 that the poller collects, and the backfill script, which
skips such an account.

Reads metadata and stored ciphertext only; nothing is decrypted.
"""
import hashlib

from backend.models import UserArtifact

KIND = "intentions"

# The cost row of an inference run whose result was not saved because the
# user's version is current (admin column "user's version kept").
KEPT_USER_EDIT_REF = "kept:user_edit"


def is_inferred(version):
    """Whether an inference run wrote this intentions version."""
    return (version.tokens_used or 0) > 0


def protected_version(user_id):
    """The user's current intentions version when an inference run must
    not replace it unasked: one the user or a conversation wrote. None
    when the user has no intentions yet or the current version is an
    inference run's."""
    current = UserArtifact.latest_for(user_id, KIND)
    if current is None or is_inferred(current):
        return None
    return current


def lock_current(user_id):
    """The current version, its row locked until the next commit, or None.
    Everything that writes a list on top of the current one takes this
    lock and asks again which version is current: one that was saved while
    it waited is seen."""
    from backend.extensions import db
    while True:
        current = UserArtifact.latest_for(user_id, KIND)
        if current is None:
            return None
        db.session.query(UserArtifact.id).filter_by(
            id=current.id).with_for_update().first()
        newest = UserArtifact.latest_for(user_id, KIND)
        if newest is not None and newest.id == current.id:
            return UserArtifact.query.filter_by(
                id=current.id).populate_existing().one()


def changed_at(version):
    """When the user's version last changed: its last in-place edit (a
    checklist click or "+" insert, routes/artifacts.patch_artifact), else
    when it was saved."""
    return version.updated_at or version.created_at


def version_state(version):
    """A digest of the version's stored text: the ciphertext, never
    decrypted. Any edit changes it, also one made in place under the same
    id. It stays on the server (the task argument and the batch item)."""
    return hashlib.sha256((version.content or "").encode("utf-8")).hexdigest()


def confirmation(version):
    """What an admin's "Replace their version" covers: this version, in
    the state it has now."""
    return {"version_id": version.id, "state": version_state(version)}


def may_replace(user_id, confirmed=None):
    """Whether an inference result may become the user's current version:
    the current one is an inference run's, or it is the version the admin
    confirmed replacing, unchanged since (``confirmed``, from
    confirmation()). A version the user saves after that confirmation, or
    an in-place edit of the confirmed one, is protected again."""
    kept = protected_version(user_id)
    if kept is None:
        return True
    return (isinstance(confirmed, dict)
            and confirmed.get("version_id") == kept.id
            and confirmed.get("state") == version_state(kept))


def changed_by(version):
    """How the user's version came about: "user" (an edit), "revert" (an
    earlier version restored) or "conversation"."""
    if version.generated_by in ("user", "manual"):
        return "user"
    if version.generated_by == "revert":
        return "revert"
    return "conversation"


# ── The person's own versions (A.167) ───────────────────────────────────

def own_versions_possible(user):
    """Whether a person or a conversation with one can have written a
    version of this account's list: someone signed in to it once
    (profile_providers.never_signed_in). An account nobody ever signed in
    to (a prepared one) has none of its own: a list there without its
    token count was loaded with the account (a bundle), not written by a
    person."""
    from backend.utils.profile_providers import never_signed_in
    return user is not None and not never_signed_in(user)


def is_own(version):
    """Whether a version of an account where a person can write
    (``own_versions_possible``) is the person's own: written, edited or
    restored by them, or written in a conversation with them. Every
    version without the tokens an inference run records."""
    return not is_inferred(version)


def own_versions(user):
    """The account's live versions of the list that are the person's
    own, oldest first. Metadata only."""
    if not own_versions_possible(user):
        return []
    return [v for v in UserArtifact.live().filter_by(
        user_id=user.id, kind=KIND).order_by(
        UserArtifact.created_at.asc(), UserArtifact.id.asc()).all()
        if is_own(v)]


def own_base(user):
    """What the person's own versions are now, for a run's merge to keep:
    the newest one's id and the digest of its stored text
    (``confirmation``), or None when there is none. A version saved
    since, or an in-place edit of this one, changes it."""
    mine = own_versions(user)
    return confirmation(mine[-1]) if mine else None


def own_moved(user, base):
    """Whether the person saved a version of their list (or edited theirs
    in place) since ``base`` (``own_base``) was read."""
    return own_base(user) != base
