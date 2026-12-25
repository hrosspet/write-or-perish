"""What the user wrote into their profile, and what became of it.

The rule (#183, #421, #619): every version the user saved is contained in
the profile in use, or it waits to be merged into it. Only the user ends
that: by changing the same lines again, or by going back to a version from
before it.

*Contained*: the profile descends from the version (parent_profile_id), or
a merge among its predecessors read it (UserProfile.merged_profile_ids), or
one of those contains it in turn (``Versions.contained``).

*Waiting*: UserProfile.waiting_profile_ids, written when a version that
becomes the profile in use is saved (``note_waiting``): what the profile in
use before it contained, and what waited there, without what the new
version contains. That one rule holds for a rebuild's first chunk, an
import's re-tip, an edit from a form that was open since an older version,
and a window set's final. The list is on the version, not on the account:
it is written once, with the version, so a request and a job never
overwrite each other's, and a version the user goes back to brings its own
list back (``note_went_back``).

Metadata only: nothing here loads or decrypts a profile's text.
"""
from datetime import datetime

from backend.extensions import db
from backend.models import UserProfile
from backend.utils.privacy import AI_ALLOWED
from backend.utils.profile_versions import (
    SET_INTERNAL_TYPES, current_profile_query)

_COLUMNS = (
    UserProfile.id, UserProfile.parent_profile_id, UserProfile.generated_by,
    UserProfile.generation_type, UserProfile.ai_usage,
    UserProfile.created_at, UserProfile.merged_profile_id,
    UserProfile.merged_profile_ids, UserProfile.waiting_profile_ids)


def _by_user(row):
    return row.generated_by == "user" and row.ai_usage in AI_ALLOWED


def _in_use(user_id, other_than=None):
    """The profile in use, the newest version a model may read, as a row of
    ``_COLUMNS``, or None. ``other_than``: a version just added."""
    query = current_profile_query(user_id).filter(
        UserProfile.ai_usage.in_(AI_ALLOWED))
    if other_than is not None:
        query = query.filter(UserProfile.id != other_than)
    return query.with_entities(*_COLUMNS).first()


class Versions:
    """All of a user's profile versions, as rows of ``_COLUMNS``."""

    def __init__(self, user_id):
        self.rows = {row.id: row for row in db.session.query(
            *_COLUMNS).filter(UserProfile.user_id == user_id)}
        self._rounds = {}

    def in_order(self, ids):
        """``ids`` by when the versions were saved, each once."""
        return sorted({i for i in ids if i in self.rows}, key=self.saved)

    def saved(self, version_id):
        return (self.rows[version_id].created_at or datetime.min, version_id)

    def lineage(self, version_id):
        """The version, then its predecessors."""
        seen = set()
        row = self.rows.get(version_id)
        while row is not None and row.id not in seen:
            seen.add(row.id)
            yield row
            row = self.rows.get(row.parent_profile_id)

    def merged(self, row):
        """The versions of the user's that ``row`` merged, oldest first. A
        merge saved before the list existed names only the newest, and read
        the older rounds that one carries too (#421)."""
        if row.merged_profile_ids is not None:
            return self.in_order(row.merged_profile_ids)
        newest = self.rows.get(row.merged_profile_id)
        if newest is None or newest.ai_usage not in AI_ALLOWED:
            return []
        return self.in_order(self.rounds(newest.id) + [newest.id])

    def contained(self, *version_ids):
        """The ids of everything these versions contain, their own ids
        included."""
        found, to_read = set(), list(version_ids)
        while to_read:
            row = self.rows.get(to_read.pop())
            if row is not None and row.id not in found:
                found.add(row.id)
                to_read += [row.parent_profile_id, *self.merged(row)]
        return found

    def rounds(self, version_id):
        """The rounds of the user's edits the version contains, each as the
        version that holds it, oldest first. Saves of the user's in a row
        are one round, the last of them. So is a merge the user then
        edited: what it merged is in the text they saved (``folded``)."""
        if version_id not in self._rounds:
            self._rounds[version_id] = []   # ends a circle of links
            found, after = [], None
            for row in self.lineage(version_id):
                if row.ai_usage in AI_ALLOWED and not (
                        after is not None and _by_user(after)):
                    if _by_user(row):
                        found.append(self._original(row).id)
                    else:
                        found += self.merged(row)
                after = row
            self._rounds[version_id] = self.in_order(found)
        return self._rounds[version_id]

    def _original(self, row):
        """The version ``row`` is a copy of: a re-tip or a revert to a
        version the user wrote is their old text under a new date."""
        while (row.generation_type == "revert"
               and row.parent_profile_id in self.rows):
            row = self.rows[row.parent_profile_id]
        return row

    def folded(self, version_id):
        """The versions the round ``version_id`` took in: those merged by
        the version the user edited there."""
        found = []
        for row in self.lineage(version_id):
            if row.ai_usage in AI_ALLOWED:
                found += self.merged(row)
            if not _by_user(row):
                break
        return found

    def taken_in(self, ids):
        """What the rounds ``ids`` took in, and what those took in."""
        found, to_read = set(), list(ids)
        while to_read:
            more = set(self.folded(to_read.pop())) - found
            found |= more
            to_read += more
        return found

    def not_in(self, version_id, ids):
        """What of the rounds ``ids`` has to wait while the version
        ``version_id`` is in use, oldest first: those it does not contain.
        A merge reads the newest round whole; of an older one nothing may
        be left to read (``later_edits``). So what an older one took in
        waits by itself, unless the newest contains it too."""
        contained = self.contained(version_id)
        newest = self.in_order([*ids, *self.rounds(version_id)])[-1:]
        read = contained | self.contained(*newest)
        return self.in_order([i for i in ids if i not in contained]
                             + [i for i in self.taken_in(ids)
                                if i not in read])

    def edited(self, version_id, shared=()):
        """The version the round ``version_id`` edited: the first one in
        its lineage that the user did not write, or that is in ``shared``.
        None for a profile written by hand."""
        for row in self.lineage(version_id):
            if row.id != version_id and (row.generated_by != "user"
                                         or row.id in shared):
                return row.id
        return None

    def waiting(self, user, profile):
        """What waits to be merged while ``profile`` (a row) is in use,
        oldest first."""
        ids = profile.waiting_profile_ids
        if ids is None:
            # Saved before the list existed: the newest was named on the
            # account, and its older rounds waited with it (#421).
            newest = self.rows.get(user.profile_pending_merge_id)
            if newest is None:
                return []
            ids = self.rounds(newest.id) + [newest.id]
        contained = self.contained(profile.id)
        return [i for i in self.in_order(ids) if i not in contained
                and self.rows[i].ai_usage in AI_ALLOWED]

    def known(self, user, profile):
        """What the user's rounds of edits are while ``profile`` (a row) is
        in use: those it contains and those that wait, oldest first."""
        return self.in_order(self.rounds(profile.id)
                             + self.waiting(user, profile))


def _write(user, version, ids):
    version.waiting_profile_ids = list(ids)
    user.profile_pending_merge_id = ids[-1] if ids else None


def note_waiting(user, version):
    """Note on ``version``, which becomes the profile in use, what still
    waits to be merged: what the profile in use until now contains and what
    waits there, without what ``version`` contains. Called for every
    version saved, after its flush and right before the commit. Nothing is
    noted on a version that is never in use, and nothing changes for the
    one that stays in use."""
    if (version.ai_usage not in AI_ALLOWED
            or version.generation_type in SET_INTERNAL_TYPES):
        return
    before = _in_use(user.id, other_than=version.id)
    if before is None or (before.waiting_profile_ids == []
                          and before.id == version.parent_profile_id):
        return _write(user, version, [])    # the ordinary case
    versions = Versions(user.id)
    _write(user, version,
           versions.not_in(version.id, versions.known(user, before)))


def note_went_back(user, version, old, also=()):
    """``version`` is a copy of ``old`` that takes its place as the profile
    in use, because the user went back to it. What waited while ``old`` was
    in use waits again; what they saved after it is put aside: that was
    their choice. ``also``: more versions that wait (a restored account)."""
    if version.ai_usage not in AI_ALLOWED:
        return
    versions = Versions(user.id)
    ids = old.waiting_profile_ids
    if ids is None:
        # From before the list: of what is known now, what was saved
        # before ``old``.
        before = _in_use(user.id, other_than=version.id)
        ids = [i for i in (versions.known(user, before) if before else [])
               if versions.saved(i) < versions.saved(old.id)]
    _write(user, version, versions.not_in(version.id, [*ids, *also]))


def note_settled(user, version_id):
    """Nothing is left to merge of ``version_id``: the user changed all of
    its lines again since. The profile in use stands for it from now on, as
    if it had merged it. The caller commits."""
    row = _in_use(user.id)
    versions = Versions(user.id)
    profile = db.session.get(UserProfile, row.id)
    ids = [i for i in versions.waiting(user, row) if i != version_id]
    profile.merged_profile_ids = versions.in_order(
        versions.merged(row) + [version_id])
    _write(user, profile, ids)


def waiting_ids(user):
    """The versions of the user's that wait to be merged into the profile
    in use, oldest first."""
    row = _in_use(user.id)
    if row is None or row.waiting_profile_ids == [] or (
            row.waiting_profile_ids is None
            and not user.profile_pending_merge_id):
        return []
    return Versions(user.id).waiting(user, row)


def known_ids(user):
    """The rounds of the user's edits that the profile in use contains or
    that wait there, oldest first."""
    row = _in_use(user.id)
    return Versions(user.id).known(user, row) if row is not None else []


def later_edits(user, version_id):
    """What the user changed after the round ``version_id``, among what the
    profile in use contains and what waits there. Returns (the version that
    round edited, the later rounds, oldest first): each as (the version it
    edited, the round), or, for one written on a text that did not hold
    ``version_id``, as (the version the two had in common, or the one it
    edited since; the round; the same for ``version_id``). All ids."""
    row = _in_use(user.id)
    versions = Versions(user.id)
    if row is None or version_id not in versions.rows:
        return None, []
    known = versions.known(user, row)
    mine = versions.contained(version_id)
    found = []
    for i in versions.in_order([*known, *versions.taken_in(known)]):
        if versions.saved(i) <= versions.saved(version_id):
            continue
        theirs = versions.contained(i)
        if version_id in theirs:
            found.append((versions.edited(i), i))
        else:
            found.append((versions.edited(i, shared=mine), i,
                          versions.edited(version_id, shared=theirs)))
    return versions.edited(version_id), found


def contains(user, version, ids):
    """Whether ``version`` contains every one of ``ids``."""
    return set(ids) <= Versions(user.id).contained(version.id)


def ids_for_final(user, base, since):
    """The versions of the user's a window set's final merges, oldest
    first: what the profile in use contains and what waits there, without
    what the set's ``base`` contains. Also a version the user went back to
    after ``since``, when the set was started: the final is not to undo
    that choice."""
    row = _in_use(user.id)
    if row is None:
        return []
    versions = Versions(user.id)
    ids = versions.known(user, row)
    if (row.generation_type == "revert" and row.generated_by != "user"
            and since is not None and row.created_at > since):
        ids = versions.in_order(ids + [row.id])
    contained = versions.contained(base.id) if base is not None else ()
    return [i for i in ids if i not in contained]
