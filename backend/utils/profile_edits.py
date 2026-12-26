"""What the user wrote into their profile, and what became of it.

The rule (#183, #421, #619): every version the user saved is contained in
the profile in use, or it waits to be merged into it. Only the user ends
that: by changing the same words again, or by going back to a version from
before it.

*Contained*: the profile descends from the version (parent_profile_id), or
a merge among its predecessors read it (UserProfile.merged_profile_ids), or
one of those contains it in turn (``Versions.contained``). While a later
edit waits, a merge leaves out the lines the user changed again there
(#421): that edit is to bring them. Once the user has gone back past it,
the merge no longer contains the versions it was made on. A window set's
final names every version of the user's it stands for, also those its base
contains: one the user went back past while the set was built is not among
them.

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
    UserProfile.merged_profile_ids, UserProfile.waiting_profile_ids,
    UserProfile.window_set)


def _by_user(row):
    return row.generated_by == "user" and row.ai_usage in AI_ALLOWED


def _names_all(row):
    """Whether ``row`` is a window set's final that names every version of
    the user's it stands for (saved since #619)."""
    return (row.window_set is not None and row.merged_profile_ids is not None
            and row.generation_type not in SET_INTERNAL_TYPES)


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
        self._counts, self._parts = None, {}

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

    def count(self, *version_ids):
        """The edits these versions contain are the ones that count now:
        the profile in use is among them, and what waits there.
        ``contained`` leaves out from now on what a merge read in part."""
        self._counts, self._parts = None, {}
        self._counts = self.contained(*version_ids)

    def _in_part(self, row):
        """The ids of what the merge ``row`` contains in part only. A later
        edit waited there, so the lines the user changed again in it were
        left out (#421), and it no longer counts: the user went back past
        it. That is each version with a save the later edit was made on."""
        if self._counts is None or not row.waiting_profile_ids:
            return set()
        if row.id not in self._parts:
            past = [i for i in row.waiting_profile_ids
                    if i in self.rows and i not in self._counts
                    and self.rows[i].ai_usage in AI_ALLOWED]
            found = set()
            if past and self.merged(row):
                counts, self._counts = self._counts, None
                found.update(self.saves(past))
                self._counts = counts
                for i, version in sorted(self.rows.items()):
                    if not found.isdisjoint([version.parent_profile_id,
                                             *self.merged(version)]):
                        found.add(i)
            self._parts[row.id] = found
        return self._parts[row.id]

    def contained(self, *version_ids, merged_before=None):
        """The ids of everything these versions contain, their own ids
        included. ``merged_before``: without what was merged only after
        that version was saved."""
        found, to_read = set(), list(version_ids)
        while to_read:
            row = self.rows.get(to_read.pop())
            if row is not None and row.id not in found:
                found.add(row.id)
                made_of = [] if _names_all(row) else [row.parent_profile_id]
                if merged_before is None or (
                        self.saved(row.id) < self.saved(merged_before)):
                    made_of += self.merged(row)
                in_part = self._in_part(row)
                if in_part:
                    found |= self.contained(
                        *made_of, merged_before=merged_before) - in_part
                else:
                    to_read += made_of
        return found

    def rounds(self, version_id):
        """The rounds of the user's edits the version contains, each as the
        version that holds it, oldest first. Saves of the user's in a row
        are one round, the last of them. So is a merge the user then
        edited: what it merged is in the text they saved."""
        if version_id not in self._rounds:
            self._rounds[version_id] = []   # ends a circle of links
            found, after, named = [], None, None
            for row in self.lineage(version_id):
                if row.ai_usage in AI_ALLOWED:
                    if after is None or not _by_user(after):
                        found += [i for i in (
                            [self._original(row).id] if _by_user(row)
                            else self.merged(row))
                            if named is None or i in named]
                    if _names_all(row):
                        named = set(row.merged_profile_ids).intersection(
                            row.merged_profile_ids if named is None
                            else named)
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

    def saves(self, ids):
        """Every version the user saved that the versions ``ids`` contain,
        oldest first. A copy of one (a re-tip, a revert) is not one."""
        return self.in_order(
            i for i in self.contained(*ids) if _by_user(self.rows[i])
            and self.rows[i].generation_type != "revert")

    def saved_from(self, version_id):
        """The version ``version_id`` was saved from: its nearest
        predecessor that a model may read. None for a first one."""
        return next((row.id for row in self.lineage(version_id)
                     if row.id != version_id
                     and row.ai_usage in AI_ALLOWED), None)

    def not_in(self, version_id, ids):
        """What of the rounds ``ids`` waits while the version
        ``version_id`` is in use, oldest first: those it does not
        contain."""
        self.count(version_id, *ids)
        contained = self.contained(version_id)
        return [i for i in self.in_order(ids) if i not in contained]

    def edited(self, version_id):
        """The version the round ``version_id`` edited: the first one in
        its lineage that the user did not write. None for a profile written
        by hand."""
        return next((row.id for row in self.lineage(version_id)
                     if row.generated_by != "user"), None)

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
        self.count(profile.id, *ids)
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
        ids = [i for i in versions.saves(
            versions.known(user, before) if before else [])
            if versions.saved(i) < versions.saved(old.id)]
        ids = [i for i in ids if not any(
            i in versions.contained(j) for j in ids if j != i)]
    _write(user, version, versions.not_in(version.id, [*ids, *also]))


def note_settled(user, version_id):
    """Nothing is left to merge of ``version_id``: the user changed all of
    its lines again since. The profile in use stands for it from now on, as
    if it had merged it. The caller commits."""
    row = _in_use(user.id)
    versions = Versions(user.id)
    profile = db.session.get(UserProfile, row.id)
    ids = [i for i in versions.waiting(user, row) if i != version_id]
    # A window set's final names all it stands for (``_names_all``).
    merged = (versions.merged(row) if row.window_set is None
              else versions.rounds(row.id))
    profile.merged_profile_ids = versions.in_order(merged + [version_id])
    _write(user, profile, ids)


def in_a_later_one(user, version_id):
    """Whether one of the user's versions that wait contains the version
    ``version_id``, which waits too: the merge of that one is a merge of
    both."""
    now = _Now(user)
    return any(version_id in now.versions.contained(i)
               for i in now.versions.waiting(user, now.row)
               if i != version_id)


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


def edited(user, version_id):
    """The version the round ``version_id`` of the user's edited."""
    return Versions(user.id).edited(version_id)


class _Now:
    """The user's versions, and of their saves those that count now:
    ``saves``, every one that the profile in use contains or that waits
    there, oldest first. ``tells``: whether the profile in use shows what
    the user went back past (not one from before #619)."""

    def __init__(self, user):
        self.versions = Versions(user.id)
        self.row = _in_use(user.id)
        self.saves = [] if self.row is None else self.versions.saves(
            [self.row.id, *self.versions.waiting(user, self.row)])
        self.tells = (self.row is not None
                      and self.row.waiting_profile_ids is not None)

    def undone(self, version_id):
        """The saves the version contains though the user went back since to
        a version from before them."""
        if not self.tells:
            return []
        return [i for i in self.versions.saves([version_id])
                if i not in self.saves]

    def contained(self, version_id):
        """What the version contains, and its text has as the user left it:
        nothing from before a save that is undone."""
        undone = self.undone(version_id)
        return self.versions.contained(version_id).difference(
            *(self.versions.contained(i) for i in undone))

    def with_origin(self, ids):
        return [(self.versions.saved_from(i), i) for i in ids]


def saves_that_count(user, version_ids):
    """What the user saved and did not go back past, in the profile in use,
    among what waits there and in the versions ``version_ids``, oldest
    first, each save as (the version it was saved from, the save)."""
    now = _Now(user)
    ids = now.saves     # all else that they contain is undone then
    if not now.tells:
        ids = now.versions.in_order([*ids, *now.versions.saves(version_ids)])
    return now.with_origin(ids)


def changed_since(user, version_id):
    """What the user saved after the version ``version_id``, on a text that
    contains it, oldest first: each save as (the version it was saved from,
    the save). Of the saves that count now."""
    now = _Now(user)
    return now.with_origin(
        i for i in now.saves
        if i != version_id and version_id in now.versions.contained(i))


def missing_and_undone(user, version_id):
    """How the version ``version_id`` differs from what the user has saved,
    as two lists of (the version it was saved from, the save), oldest
    first: the saves it does not contain, and those it contains though the
    user went back since to a version from before them."""
    now = _Now(user)
    contained = now.versions.contained(version_id)
    return (now.with_origin(i for i in now.saves if i not in contained),
            now.with_origin(now.undone(version_id)))


def apart(user, base_id, ids):
    """How a merge of the versions ``ids`` into the version ``base_id``
    (None: a window set without a base) reads the user's edits, when some
    of those it then holds never saw each other: one was written on a
    rebuild's unfinished step, or in a form that was open since before the
    other. None in the ordinary case: the newest has seen all the others.

    Else (lead, contained, others, later). ``lead``: the version that has
    seen the most of them, one of the base's or the oldest when several
    have; it is read whole. ``contained``: the ids of what it contains.
    ``others``: the saves it has not seen, what it contains without a part
    of it (see below), and what it contains that is newer than one of
    those: they are read by what the user changed there.
    Among them ``later`` (ids): the saves that wait still, made on a text
    that contains one of these edits; of them only what the user removed is
    read. Each is (the version it was saved from, the save), oldest
    first."""
    now = _Now(user)
    undone = now.undone(base_id)
    every = [i for i in now.versions.saves([base_id, *ids])
             if i not in undone]
    seen = {i: now.versions.contained(i) for i in every}
    if not every or set(every) <= seen[every[-1]]:
        return None
    held = now.contained(base_id)
    lead = max(every, key=lambda i: (
        len(seen[i].intersection(every)), i in held, -every.index(i)))
    # An edit merged while a later one that was made on it waited already
    # was read without the lines the later one changed again (#421), and in
    # a profile a line is often a paragraph. The later one was to bring
    # them, and now it is read by its own changes only.
    in_part = set()
    for i in every:
        if i not in seen[lead]:
            in_part |= seen[i] & seen[lead] - now.versions.contained(
                lead, merged_before=i)
    first = next(k for k, i in enumerate(every)
                 if i not in seen[lead] or i in in_part)
    later = [i for i in now.saves if i not in every
             and not now.versions.contained(i).isdisjoint(every)]
    others = now.versions.in_order([*every[first:], *later])
    return lead, seen[lead], now.with_origin(others), later


def contains(user, version, ids):
    """Whether ``version`` contains every one of ``ids``."""
    return set(ids) <= _Now(user).versions.contained(version.id)


def any_contains(user, version_ids, save):
    """Whether one of the versions ``version_ids`` contains ``save``."""
    versions = Versions(user.id)
    return any(save in versions.contained(i) for i in version_ids)


def ids_for_final(user, base, since):
    """The versions of the user's a window set's final stands for, oldest
    first, as (all of them, those it has to read): what the profile in use
    contains and what waits there; the set's ``base`` may have it already.
    Also a version the user went back to after ``since``, when the set was
    started: the final is not to undo that choice."""
    now = _Now(user)
    row = now.row
    if row is None:
        return [], []
    ids = now.versions.known(user, row)
    if (row.generation_type == "revert" and row.generated_by != "user"
            and since is not None and row.created_at > since):
        ids = now.versions.in_order(ids + [row.id])
    contained = now.contained(base.id) if base is not None else ()
    return ids, [i for i in ids if i not in contained]
