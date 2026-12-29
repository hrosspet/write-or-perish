"""Parser for the user-facing changelog file (#207).

The changelog is a markdown file (backend/user_changelog.md) with one
``## `` section per announcement, newest at the top. Each section has a
stable id — an ``<!-- id: ... -->`` comment on the line above the heading,
falling back to the slugified heading title — and a date parsed from the
``## YYYY-MM-DD — Title`` heading. Sections dated before a user's signup
are treated as read (new users get no backlog); for an account that came
in by an invitation, those dated on or before the day it accepted it; for
one let in without an invitation under the Beta's rules, those dated on or
before the day its free period started, and none before the start
(not_in_yet); an alpha account on the Beta's waiting list is shown none
(counts_from, A.225).

A section can say what somebody must have to be shown it, in a comment
above its heading: ``<!-- needs: year 2026 -->`` (needs_met). It then lies
in the file unseen until that is there.

Parsed results are cached on (mtime, size) so the file is only re-read
when it changes.
"""
import os
import re
import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

CHANGELOG_PATH = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "user_changelog.md")

_ID_COMMENT_RE = re.compile(r"<!--\s*id:\s*([a-zA-Z0-9_-]+)\s*-->")
_NEEDS_COMMENT_RE = re.compile(r"<!--\s*needs:\s*(.*?)\s*-->")
_HEADING_RE = re.compile(
    r"^##\s+(?:(\d{4}-\d{2}-\d{2})\s*[—–-]\s*)?(.+?)\s*$")

# (mtime, size) -> parsed sections
_cache = {"key": None, "sections": []}


def _slugify(title):
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:128] or "untitled"


def _parse_date(date_str, line):
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        logger.warning("user_changelog.md: bad date %r in %r",
                       date_str, line)
        return None


def _scan_sections(text):
    """One pass over the file: skip HTML comments EXCEPT id and needs
    comments (the authoring-notes block at the top must not leak into any
    body), collect heading + body lines per section."""
    sections = []
    current = None
    pending_id = pending_needs = None
    in_comment = False
    for line in text.splitlines():
        if in_comment:
            if "-->" in line:
                in_comment = False
            continue
        id_match = _ID_COMMENT_RE.match(line.strip())
        if id_match:
            pending_id = id_match.group(1)
            continue
        needs_match = _NEEDS_COMMENT_RE.match(line.strip())
        if needs_match:
            pending_needs = needs_match.group(1)
            continue
        if line.lstrip().startswith("<!--"):
            if "-->" not in line:
                in_comment = True
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            date_str, title = heading.group(1), heading.group(2)
            current = {
                "id": pending_id or _slugify(title),
                "title": title,
                "date": _parse_date(date_str, line),
                "needs": pending_needs,
                "body_lines": [],
            }
            sections.append(current)
            pending_id = pending_needs = None
            continue
        if current is not None:
            current["body_lines"].append(line)
    return sections


def parse_changelog(path=None):
    """Return the changelog as a list of section dicts, file order (newest
    first by convention): {id, title, date (datetime.date|None), needs
    (str|None), body}.

    Missing file -> empty list (the feature simply has nothing to show).
    """
    path = path or CHANGELOG_PATH
    try:
        stat = os.stat(path)
    except OSError:
        return []
    cache_key = (path, stat.st_mtime, stat.st_size)
    if _cache["key"] == cache_key:
        return _cache["sections"]

    with open(path, encoding="utf-8") as f:
        sections = _scan_sections(f.read())

    seen_ids = set()
    result = []
    for s in sections:
        if s["id"] in seen_ids:
            logger.warning(
                "user_changelog.md: duplicate section id %r — skipping "
                "the later section", s["id"])
            continue
        seen_ids.add(s["id"])
        result.append({
            "id": s["id"],
            "title": s["title"],
            "date": s["date"],
            "needs": s["needs"],
            "body": "\n".join(s["body_lines"]).strip(),
        })

    _cache["key"] = cache_key
    _cache["sections"] = result
    return result


def counts_from(user):
    """The first day whose sections *user* is shown (a section dated
    before it is treated as read):

    * an account that came in by an invitation of the first letters: the
      day after it accepted it, so that a section dated on that day or
      earlier is hidden (Peter, 2026-12-21: a person let in by a letter
      does not meet, as their first experience, announcements written
      before they came in; the Beta's announcement is dated the opening
      day, and an account invited that same day must not see it). The
      day is the UTC date of CohortInvitation.claimed_at, the moment the
      claim bound the account to the invitation (routes/cohort.claim),
      the latest one when there were several. It covers an alpha account
      on the Beta's waiting list invited later, and a prospective
      person's account prepared ahead (made the day it was prepared);
    * an alpha account moved to the Beta's waiting list (A.225): also the
      day after the move (User.alpha_waitlisted_at), however it is let in
      later (an invitation, a plan set by hand), so the announcements of
      the opening day and before stay hidden; the latest of the days that
      later (an invitation, a plan set by hand), so the announcements of
      the opening day and before stay hidden; the latest of the days that
      apply counts;
    * an account without an invitation let in with a free period (D8): the
      day after the period started (User.free_period_started_at). It may
      have signed up long before and waited for the approval (Peter,
      2026-12-22, of the Beta's announcement: "New users shouldn't be
      shown this");
 the free month, invited or not, and every
      other account that did not come in by an invitation or with a free
      period and was not moved:
      the day the account was made, as always (the Beta's announcement is
      the testers').

    None: no date known (every dated section shows)."""
    made = user.created_at.date() if user.created_at else None
    days = [made]
    moved_at = getattr(user, "alpha_waitlisted_at", None)
    if isinstance(moved_at, datetime):
        days.append(moved_at.date() + timedelta(days=1))
    user_id = getattr(user, "id", None)
    if getattr(user, "is_alpha_tester", False) is not True \
            and isinstance(user_id, int):
        from sqlalchemy import func
        from backend.extensions import db
        from backend.models import CohortInvitation
        accepted = db.session.query(
            func.max(CohortInvitation.claimed_at)).filter(
            CohortInvitation.user_id == user_id,
            CohortInvitation.claimed_at.isnot(None)).scalar()
        if accepted is not None:
            days.append(accepted.date() + timedelta(days=1))
    from backend.utils.free_period import SOURCE_SIGNUP
    started_at = getattr(user, "free_period_started_at", None)
    if getattr(user, "free_period_source", None) == SOURCE_SIGNUP \
            and isinstance(started_at, datetime):
        days.append(started_at.date() + timedelta(days=1))
    known = [d for d in days if d is not None]
    return max(known) if known else None


def not_in_yet(user):
    """*user* has never used Loore: free periods exist for people without
    an invitation (COHORT_V1 and the Beta's rules on), and the account has
    no access of its own, no free run used, no accepted invitation (that
    one counts from its acceptance) and no period started. It is shown no
    section: the apps ask before the terms are accepted (A.226),
    so the Beta's announcement would otherwise be the first thing a new
    person reads."""
    from backend.utils.free_period import (
        SOURCE_COHORT, free_run_used, own_access, periods_without_letter)
    if not periods_without_letter():
        return False
    return (getattr(user, "free_period_started_at", None) is None
            and getattr(user, "free_period_source", None) != SOURCE_COHORT
            and not own_access(user) and not free_run_used(user))


def needs_met(needs, user):
    """Whether *user* has what a section's ``needs`` comment asks for.

    ``year <year>``: a finished look back on that year (YEAR_V1; off, nobody
    has one) with enough in it (year_ahead.FROM_TOKENS), and a browser to open it in. The phone apps have no such page
    and lead its link to their Home, so the section stays away there and
    waits, unread, for the person's next visit on the web.

    Anything else is a mistake in the file: nobody is shown the section."""
    if needs is None:
        return True
    what, _, year = needs.partition(" ")
    if what == "year" and year.isdigit():
        from backend.utils import year_ahead, year_page
        from backend.utils.client_platform import WEB, request_client
        return (request_client() == WEB
                and year_page.is_ready(user.id, int(year))
                and year_ahead.enough_written(user, int(year)))
    logger.warning("user_changelog.md: unknown needs %r", needs)
    return False


def unread_sections_for(user, read_states, path=None):
    """Sections the user should see: not marked 'read', and not dated
    before the day they count from (counts_from: the signup, or the day
    after the acceptance of the invitation the account came in by).
    'skipped'
    states stay unread by design. An alpha account on the Beta's waiting
    list (A.225) is shown none: it is not in the Beta yet, and it is
    told so in its own sentence (utils/alpha_waiting_list); once an
    invitation lets it in, it counts from that acceptance. Nor is an
    account that has never used Loore (not_in_yet). A section that needs
    something is left out for whoever does not have it (needs_met).

    read_states: iterable of ChangelogReadState for this user.
    """
    from backend.utils.alpha_waiting_list import on_waiting_list
    if on_waiting_list(user) or not_in_yet(user):
        return []
    read_ids = {rs.section_id for rs in read_states if rs.status == "read"}
    signup_date = counts_from(user)
    unread = []
    for section in parse_changelog(path):
        if section["id"] in read_ids:
            continue
        if (signup_date and section["date"]
                and section["date"] < signup_date):
            continue
        if not needs_met(section["needs"], user):
            continue
        unread.append(section)
    return unread
