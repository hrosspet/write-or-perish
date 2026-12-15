"""External references on for the accounts that exist, once
(`flask external-references-on`).

Peter, 2026-12-11: "I want everyone to be able to save references and make
them searchable" · on the accounts that exist: "I want to turn it on for
existing accounts as well". New accounts start with the switch on while
EXTERNAL_REFERENCES_DEFAULT_ON is on (utils/new_accounts); this switches
on the accounts made before. It goes with the Beta's legal pages, when
the owner turns that setting on.

Which accounts: every account with the switch off, except

* an AI or system account (not a person): the accounts replies are
  written under (an X id starting with "llm") and utils/system_accounts;
* an account whose person turned it off, as far as the record tells:
  - a time in ``User.external_content_set_at``: the person set the switch
    themselves since 2026-12-11 (the Account switch on the web or the
    iPhone, or the clipper's "Turn on External references and connect");
  - a clipper token (scope external:write, revoked ones too) or a clipper
    Connect code on record. Both are made only while the switch is on
    (since the clipper exists, 2026-09-12), and only the person's own
    Account switch writes off, so the switch was on and they turned it
    off.
  Before 2026-12-11 nothing else recorded the switch: an account that
  was turned on and off again without a clipper token cannot be told
  from one nobody ever touched, and is switched on.

Groups, each account in the first that fits (counts only, by group):
``ai_none`` (AI usage None: nothing is sent for it either way),
``kept_from_index`` (kept to one provider other than the embedding
model's: no search index is made, profile_providers.kept_from_embeddings),
``unused`` (no sign that a person ever used the account, the test of the
deletion of unclaimed pre-filled accounts, unclaimed_accounts.
person_signals: the accounts prepared ahead of their owner), ``other``.

What it counts, besides the accounts: the saved references with text of
the accounts to switch on, those of them that would become candidates of
the search index (no vector yet and every other condition of the sweep,
utils/embeddings.reference_index_filters), and the accounts the nightly
digest would take on their next night (a saved reference newer than
their last digest, used within UNUSED_ACCOUNT_PAUSE_DAYS, AI allowed,
background work allowed, not being deleted) with the saved references
they hold. Ids, flags, times and counts only: nothing is read from any
text, nothing is decrypted, and the report names no account.

``--apply`` switches them on, in batches of ``batch_size`` accounts,
each batch one UPDATE that checks the conditions again (still off, no
choice on record, no clipper token or code), committed before the next.
Safe to stop and to run again: a second run switches on nothing more,
and an account whose person turns the switch off later keeps it off.
No model or embedding call is made here: the search sweep (100 saved
references every 5 minutes) and the nightly digest pick the accounts up
at their usual pace.
"""
import dataclasses
from collections import Counter
from datetime import datetime

from sqlalchemy import and_, func, or_, select

from backend.extensions import db
from backend.models import (
    ApiToken, ClipperConnectCode, ExternalItem, ExternalItemEmbedding, User,
    UserArtifact,
)
from backend.utils.api_tokens import SCOPE_EXTERNAL_WRITE

# Heuristic: accounts read, and switched on, per batch. One page of user
# rows in memory and one UPDATE of at most this many ids per commit.
BATCH_SIZE = 500

GROUPS = ("ai_none", "kept_from_index", "unused", "other")
GROUP_LABELS = {
    "ai_none": "AI usage None (nothing is sent for them, switch or not)",
    "kept_from_index": ("kept to one provider other than the search "
                        "index's (no index is made for them)"),
    "unused": ("nobody has used the account (prepared ahead of its "
               "owner)"),
    "other": "all others",
}


@dataclasses.dataclass
class Report:
    applied: bool = False
    default_on: bool = False
    off: int = 0                 # accounts with the switch off
    not_persons: int = 0         # AI and system accounts: left as they are
    turned_off: int = 0          # the person turned it off: left off
    accounts: Counter = dataclasses.field(default_factory=Counter)
    references: Counter = dataclasses.field(default_factory=Counter)
    to_index: Counter = dataclasses.field(default_factory=Counter)
    digest_accounts: int = 0
    digest_references: int = 0
    switched: int = 0


def not_a_person(user):
    """An AI model's or a system account."""
    from backend.utils.system_accounts import SYSTEM_USERNAMES
    return (user.username in SYSTEM_USERNAMES
            or (user.twitter_id or "").startswith("llm"))


def _turned_off_clause():
    """In SQL on User, for an account with the switch off: the person's
    own choice is on record, or a clipper token (any, revoked too) or
    Connect code, which only an account with the switch on gets."""
    return or_(
        User.external_content_set_at.isnot(None),
        User.id.in_(select(ApiToken.user_id).where(
            ApiToken.scope == SCOPE_EXTERNAL_WRITE,
            ApiToken.user_id.isnot(None))),
        User.id.in_(select(ClipperConnectCode.user_id).where(
            ClipperConnectCode.user_id.isnot(None))),
    )


def _group(user):
    from backend.utils.privacy import account_allows_ai
    from backend.utils.profile_providers import kept_from_embeddings
    from backend.utils.unclaimed_accounts import person_signals
    if not account_allows_ai(user):
        return "ai_none"
    if kept_from_embeddings(user):
        return "kept_from_index"
    if not person_signals(user):
        return "unused"
    return "other"


def _corpus():
    """The digest's list (tasks/external_digest._in_corpus): saved
    references that hold text."""
    return and_(ExternalItem.saved(), ExternalItem.content != "")


def _counts_by_user(query):
    return dict(query.group_by(ExternalItem.user_id).all())


def _references_by_user():
    """Saved references with text of each account with the switch off."""
    return _counts_by_user(
        db.session.query(ExternalItem.user_id, func.count(ExternalItem.id))
        .join(User, User.id == ExternalItem.user_id)
        .filter(User.external_content_enabled.is_(False), _corpus()))


def _to_index_by_user():
    """Saved references of each account with the switch off that the
    search sweep would send once the switch is on: no vector yet and
    every other condition of the sweep."""
    from backend.utils.embeddings import reference_index_filters
    return _counts_by_user(
        db.session.query(ExternalItem.user_id, func.count(ExternalItem.id))
        .outerjoin(ExternalItemEmbedding,
                   ExternalItemEmbedding.item_id == ExternalItem.id)
        .join(User, User.id == ExternalItem.user_id)
        .filter(ExternalItemEmbedding.id.is_(None),
                User.external_content_enabled.is_(False),
                *reference_index_filters()))


def _digest_due(users, references, now, config):
    """(accounts, saved references) among *users* that the nightly digest
    would take on their next night once the switch is on: the conditions
    of tasks/external_digest._due_accounts other than the switch and the
    hour (a saved reference newer than the last digest; used within the
    pause window, #647; AI allowed; background work allowed; not deleted
    or being deleted)."""
    from backend.utils.activity import in_use_user_ids
    from backend.utils.approval import background_work_allowed
    from backend.utils.external_guidance import REFERENCES_DIGEST_KIND
    from backend.utils.hidden_rows import account_on_hold
    from backend.utils.privacy import account_allows_ai
    by_id = {u.id: u for u in users if references.get(u.id)}
    if not by_id:
        return 0, 0
    ids = sorted(by_id)
    newest = dict(
        db.session.query(ExternalItem.user_id, func.max(ExternalItem.fetched_at))
        .filter(ExternalItem.user_id.in_(ids), _corpus())
        .group_by(ExternalItem.user_id).all())
    built = dict(
        db.session.query(UserArtifact.user_id, func.max(UserArtifact.created_at))
        .filter(UserArtifact.user_id.in_(ids),
                UserArtifact.kind == REFERENCES_DIGEST_KIND)
        .group_by(UserArtifact.user_id).all())
    stale = [uid for uid, at in newest.items()
             if at is not None and (built.get(uid) is None or built[uid] < at)]
    in_use = in_use_user_ids(stale, config, now=now)
    accounts = refs = 0
    for uid in sorted(in_use):
        user = by_id[uid]
        if (account_allows_ai(user) and background_work_allowed(user, config)
                and user.deleted_at is None and not account_on_hold(uid)):
            accounts += 1
            refs += references.get(uid, 0)
    return accounts, refs


def _switch_on(ids):
    """One UPDATE: the switch on for *ids* that still have it off and no
    choice of the person's on record. Returns the number switched on."""
    return User.query.filter(
        User.id.in_(ids),
        User.external_content_enabled.is_(False),
        ~_turned_off_clause(),
    ).update({User.external_content_enabled: True},
             synchronize_session=False)


def run(*, apply=False, batch_size=BATCH_SIZE, now=None, config=None):
    """Count the accounts to switch on, and with *apply* switch them on.
    Returns a Report (counts only)."""
    from flask import current_app
    from backend.utils.new_accounts import references_on_for_new_accounts
    config = config if config is not None else current_app.config
    now = now or datetime.utcnow()
    report = Report(applied=apply,
                    default_on=references_on_for_new_accounts(config))
    references = _references_by_user()
    to_index = _to_index_by_user()
    turned_off = {uid for (uid,) in db.session.query(User.id).filter(
        User.external_content_enabled.is_(False), _turned_off_clause())}
    last_id = 0
    while True:
        users = (User.query
                 .filter(User.external_content_enabled.is_(False),
                         User.id > last_id)
                 .order_by(User.id).limit(batch_size).all())
        if not users:
            break
        last_id = users[-1].id
        chosen = []
        for user in users:
            report.off += 1
            if not_a_person(user):
                report.not_persons += 1
                continue
            if user.id in turned_off:
                report.turned_off += 1
                continue
            group = _group(user)
            report.accounts[group] += 1
            report.references[group] += references.get(user.id, 0)
            report.to_index[group] += to_index.get(user.id, 0)
            chosen.append(user)
        accounts, refs = _digest_due(chosen, references, now, config)
        report.digest_accounts += accounts
        report.digest_references += refs
        if apply and chosen:
            report.switched += _switch_on([u.id for u in chosen])
            db.session.commit()
        else:
            db.session.rollback()   # ends the read; nothing was written
        db.session.expunge_all()
    return report


def report_lines(report):
    """The command's output: counts only."""
    total = sum(report.accounts.values())
    verb = "Switched on" if report.applied else "Would switch on"
    lines = [
        f"Accounts with External references off: {report.off}",
        f"{verb}: {report.switched if report.applied else total}"
        + ("" if report.applied else " (run with --apply to switch them on)"),
    ]
    for group in GROUPS:
        lines.append(
            f"  {GROUP_LABELS[group]}: accounts {report.accounts[group]}, "
            f"saved references {report.references[group]}, of them new to "
            f"the search index {report.to_index[group]}")
    lines += [
        f"Left off, turned off by the person (a choice on record, or a "
        f"clipper token made while it was on): {report.turned_off}",
        f"Left as they are, AI and system accounts: {report.not_persons}",
        f"Saved references the search sweep would send to the embedding "
        f"model: {sum(report.to_index.values())}",
        f"Accounts the nightly digest would take on their next night (one "
        f"batch request each, at the account's local 4 o'clock): "
        f"{report.digest_accounts}, holding {report.digest_references} "
        f"saved references",
    ]
    if report.applied and report.switched != total:
        lines.append(
            f"{total - report.switched} accounts changed while the command "
            f"ran (a choice made meanwhile) and were left as they are.")
    if not report.default_on:
        lines.append(
            "Note: EXTERNAL_REFERENCES_DEFAULT_ON is off: accounts made "
            "from now on still start with External references off.")
    return lines
