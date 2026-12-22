"""Whether a user's profile build may use both providers' models
(Peter, 2026-11-05 and 2026-12-14).

First, before any public or private test: an account Loore prepared in
advance that no person has ever used (``prepared_and_unused``) gets
Peter's choice for such accounts, GPT-6 Luna for the windows and Opus 5.5
for the merges (the cross-provider pair of the profile settings,
PROFILE_VERSION_MODEL_CROSS_PROVIDER and
PROFILE_MERGE_MODEL_CROSS_PROVIDER), whatever the
public-only test says (Peter, 2026-12-14: "The hard line should be
whether the account has already been used by a user, or whether it comes
from a prefill"). "Unused" is decided from metadata only, and any doubt
counts as used: prepared in advance, nobody ever signed in, no setting a
person chose, and nothing in it but what Loore put there. The first
sign-in ends it, from the next check on, also inside a build under way.

An account a person has used follows the rules below, unchanged (Peter,
2026-12-14: "if a user has used the account, we need to respect their
choices"): their writing reaches the other provider only when everything
a build can read for them is public, or when they agreed to both
providers (User.profile_both_providers, #599); otherwise only the
provider of their own model reads it (an Anthropic account that did not
agree gets Haiku 5.5 for the windows). "Public only" is decided from
metadata, never from the content, and any doubt counts as private.
Everything in those rules only ever pushes a user towards private.

The question that asks the user (#599) and the rules for when it is
asked are at the end of this module (``both_providers_ask``).
"""
from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy import and_, false, func, not_, or_
from sqlalchemy.orm import aliased

from backend.extensions import db
from backend.models import Node, NodeVersion, User, UserProfile, UserPrompt

# Node.provenance values that are public by construction (models.Node):
# Loore fetched the tweets from the Community Archive or the X API.
# The person's own Community Archive import (import_ca, A.184) is public
# too, but is left out, as their archive upload is: it needs an account
# someone signed in to, which is never public-only, and when in doubt a
# build counts as private.
PUBLIC_PROVENANCES = ("prefill_ca", "prefill_x")
# The origin (Node.origin, "loore" when NULL) of pre-filled tweets, as
# profiles record it in source_origin_stats.
PREFILL_ORIGIN = "twitter"


def entries_public_only(user, public_privacy=True, prompts=True):
    """Whether every entry a build can read for this user is public:

    - each entry of the user (their own and the AI replies they own,
      deleted ones included, since an earlier version may have read them)
      was fetched from a public source (PUBLIC_PROVENANCES) and its text
      is unchanged since (no NodeVersion row, which every edit writes, and
      not a deleted entry whose text and edit history are already wiped),
      or it is public while the user shares publicly;
    - no other user's entry is a parent or a reply of theirs (the export
      reads the threads the user took part in);
    - no profile prompt is their own.

    A user with no entries is not public-only. ``public_privacy=False``
    counts only fetched entries as public (the backfill's reading of the
    writing before this rule existed). ``prompts=False`` leaves the last
    rule out: the intentions run asks only whether the writing it reads is
    tweets alone, to choose the wording of its prompts
    (utils/intentions_windows.tweets_only), never which model reads it."""
    from backend.utils.cohort import LOORE_PROMPT_WRITER, made_ahead_node_ids
    from backend.utils.privacy import PrivacyLevel
    mine = or_(Node.user_id == user.id, Node.human_owner_id == user.id)
    # A first letters' reflection made ahead is Loore's, not the user's
    # writing (utils/first_reflection): a pass never marks them for it.
    made_ahead = sorted(made_ahead_node_ids(user))
    if made_ahead:
        mine = and_(mine, Node.id.notin_(made_ahead))
    fetched = func.coalesce(Node.provenance, "").in_(PUBLIC_PROVENANCES)
    public = fetched
    if public_privacy and user.public_sharing_enabled:
        public = or_(public, func.coalesce(Node.privacy_level, "")
                     == PrivacyLevel.PUBLIC.value)
    if db.session.query(Node.id).filter(mine).first() is None:
        return False
    if db.session.query(Node.id).filter(mine, not_(public)).first():
        return False
    # A fetched entry whose text the user changed (an edit through the
    # node route writes the previous text as a NodeVersion row).
    if db.session.query(Node.id).join(
            NodeVersion, NodeVersion.node_id == Node.id).filter(
            mine, fetched).first():
        return False
    # A deleted fetched entry whose text the cleanup already wiped: its
    # edit history went with it, so nobody can tell it was unchanged.
    if db.session.query(Node.id).filter(
            mine, fetched, Node.deleted_at.isnot(None),
            Node.content.is_(None)).first():
        return False
    other = aliased(Node)
    owner = func.coalesce(other.human_owner_id, other.user_id)
    if db.session.query(Node.id).join(
            other, Node.parent_id == other.id).filter(
            mine, owner != user.id).first():
        return False
    if db.session.query(Node.id).join(
            other, other.parent_id == Node.id).filter(
            mine, owner != user.id).first():
        return False
    if not prompts:
        return True
    return UserPrompt.query.filter(
        UserPrompt.user_id == user.id,
        UserPrompt.generated_by != LOORE_PROMPT_WRITER).first() is None


def profiles_public_only(user):
    """Whether every profile row the user has came from pre-filled public
    tweets only, so a build that merges them sends nothing private: no row
    is the user's own text, and every row records its sources
    (source_origin_stats) as pre-filled tweets alone ("twitter") on an
    account Loore pre-filled. A row without that record counts as
    private. Entries that were read and then purged leave their origin in
    the rows that read them."""
    rows = (UserProfile.query.with_entities(
        UserProfile.generated_by, UserProfile.source_origin_stats)
        .filter(UserProfile.user_id == user.id).all())
    if rows and not user.prefilled_handle:
        return False
    for generated_by, stats in rows:
        if generated_by == "user" or not stats:
            return False
        if set(stats) - {PREFILL_ORIGIN}:
            return False
    return True


def never_signed_in(user):
    """Whether nobody has ever signed into this account, as far as the
    record can tell (utils/activity.sign_in_status "never"): no sign-in
    and no terms acceptance on record, on an account newer than that
    record. An own archive upload needs a signed-in session, so such an
    account never uploaded one: a pre-fill waiting for its owner, or a
    lab account built from the Community Archive. Any other account
    counts as one that may have uploaded its own archive."""
    from backend.utils.activity import sign_in_status
    return sign_in_status(user) == "never"


# ── An account prepared in advance that nobody used (Peter, 2026-12-14) ──

# The user row's columns that only a person's own action writes, each
# through a request of a signed-in account (a sign-in, the Account page,
# a question's answer, Sign out everywhere, an email change, a deletion
# request, an invitation, a payment), plus what the test needs besides.
_ACCOUNT_COLUMNS = (
    User.prefilled_at, User.prefilled_handle, User.created_at,
    # Signed in (activity.sign_in_status), or other marks of a sign-in.
    User.last_seen_at, User.accepted_terms_at, User.twitter_handle,
    User.x_connected_at, User.sessions_ended_at, User.pending_email,
    User.account_deletion_token_hash, User.deleted_at, User.is_admin,
    User.came_through_invitation_id, User.free_period_source,
    User.free_period_started_at, User.let_in_at, User.approval_hold_at,
    # A payment, or the alpha testers' month.
    User.stripe_customer_id, User.stripe_subscription_id,
    User.subscription_status, User.subscription_trial_used,
    User.subscription_ever_paid, User.alpha_free_granted_at,
    # Settings a person chose.
    User.prefill_consent, User.prefill_consent_at,
    User.profile_both_providers, User.profile_both_providers_answered_at,
    User.external_content_set_at, User.glean_enabled, User.glean_sources,
    User.glean_source, User.craft_mode, User.public_sharing_enabled,
    User.intention_matching_enabled, User.preferred_model, User.timezone, User.default_privacy_level,
    User.default_ai_usage,
)
# The values a new account starts with (models.User), which a person's
# change of the setting replaces.
NEW_ACCOUNT_SETTINGS = {"timezone": "UTC", "default_privacy_level": "private",
                        "default_ai_usage": "chat"}


def _person_on_record(row):
    """Whether the user row (``_ACCOUNT_COLUMNS``) shows a person: a
    sign-in, a mark only a signed-in person leaves, a payment, or a
    setting a person chose."""
    from backend.utils.activity import sign_in_status
    if sign_in_status(row) != "never":
        return True
    if any((row.twitter_handle, row.x_connected_at, row.sessions_ended_at,
            row.pending_email, row.account_deletion_token_hash,
            row.deleted_at, row.is_admin, row.came_through_invitation_id,
            row.free_period_source, row.free_period_started_at,
            row.let_in_at, row.approval_hold_at)):
        return True
    if any((row.stripe_customer_id, row.stripe_subscription_id,
            (row.subscription_status or "none") != "none",
            row.subscription_trial_used, row.subscription_ever_paid,
            row.alpha_free_granted_at)):
        return True
    if any((row.prefill_consent, row.prefill_consent_at,
            row.profile_both_providers,
            row.profile_both_providers_answered_at,
            row.external_content_set_at, row.glean_enabled is not None,
            row.glean_sources, row.glean_source, row.craft_mode,
            row.public_sharing_enabled, row.intention_matching_enabled,
            row.preferred_model)):
        return True
    return any(getattr(row, name) not in (None, "", default)
               for name, default in NEW_ACCOUNT_SETTINGS.items())


def prepared_and_unused(user):
    """Whether *user* is an account Loore prepared in advance that no
    person has ever used (Peter, 2026-12-14), so that its profile and
    intentions builds take his choice for such accounts: GPT-6 Luna for
    the windows, Opus 5.5 for the merges, whatever the public-only test
    says. Read from the database at each call, as ``agreed_to_both`` is,
    so the first sign-in counts from the next check, also within a pass
    under way. Metadata only.

    Unused needs all of these; anything else, and any doubt, is used:

    - prepared in advance: ``prefilled_at`` or ``prefilled_handle``
      (trial_alerts.prepared_ahead: an admin's pre-fill, a bundle load,
      scripts/load_user.py);
    - nobody ever signed in (activity.sign_in_status "never": no
      ``last_seen_at``, which every sign-in commits before its session
      starts, activity.record_sign_in; no terms accepted; an account newer
      than that record), and no other mark on the user row that only a
      signed-in person leaves (``_person_on_record``): an X handle (X
      sign-in or Connect X), a connected X, its sign-ins ended, an email
      change or a deletion asked for, an admin, an invitation it came
      through or accepted, a free period offered, a let-in by the gate, a
      payment or the alpha testers' month;
    - no setting a person chose: the answers about both providers and
      about starting from the tweets, External references, Glean, craft
      mode, public sharing, a saved model, a time zone, default privacy
      or AI usage other than a new account's;
    - nothing in it but what Loore put there (cohort.holds_own_things: no
      entry that is not a pre-filled public post, deleted ones included,
      a first reflection made ahead left aside; no edit of one; no entry
      of another account above or below one of its own; no profile,
      intentions or prompt version a person wrote; no row only a person
      leaves, such as a draft, a token, feedback, a saved reference or an
      invitation sent), and no purge of its data on record (a purge
      deletes the rows that would tell).

    The account's private mark (User.profile_private_read) does not
    decide here: a bundle load sets it on every account it fills
    (prefill_bundle_load._load_header, #687), which is what Peter's
    decision of 2026-12-14 overrides. Once someone has used the account,
    the mark, the person's answer and the public-only rule
    (``writing_is_public_only``) apply as before."""
    from backend.models import CohortInvitation, UserDataPurge
    from backend.utils.cohort import holds_own_things
    if user is None or getattr(user, "id", None) is None:
        return False
    row = (db.session.query(*_ACCOUNT_COLUMNS)
           .filter(User.id == user.id).first())
    if row is None or not (row.prefilled_at or row.prefilled_handle):
        return False
    if _person_on_record(row):
        return False
    if db.session.query(CohortInvitation.id).filter(
            CohortInvitation.user_id == user.id).first() is not None:
        return False        # an invitation is bound to it when accepted
    if db.session.query(UserDataPurge.id).filter(
            UserDataPurge.user_id == user.id).first() is not None:
        return False
    return not holds_own_things(user)


def writing_is_public_only(user):
    """Whether everything a build of this user can read is public, so its
    windows and merges may go to either provider: an account nobody has
    signed into (``never_signed_in``; an account that ever uploaded its
    own archive is private), the user's entries (``entries_public_only``)
    and every profile row (``profiles_public_only``), and no profile pass
    has ever read private writing for them (User.profile_private_read,
    sticky; backfilled for the accounts that existed before it,
    scripts/backfill_profile_private_read.py). Every part only pushes
    towards private, and none depends on the backfill having run."""
    if user.profile_private_read or not never_signed_in(user):
        return False
    return entries_public_only(user) and profiles_public_only(user)


def needs_private_mark(user):
    """The backfill's test for an account from before the mark: someone
    signed in (it may have uploaded its own archive), an entry that is
    not an unchanged pre-filled tweet (deleted ones included), or a
    profile row not proven to have read pre-filled tweets alone. An
    account with no entries and no profile rows that nobody signed into
    is left unmarked (a pre-fill still to come)."""
    if not never_signed_in(user):
        return True
    from backend.utils.cohort import made_ahead_node_ids
    has_entries = db.session.query(Node.id).filter(or_(
        Node.user_id == user.id, Node.human_owner_id == user.id),
        Node.id.notin_(sorted(made_ahead_node_ids(user)) or [-1])).first()
    has_profiles = UserProfile.query.filter_by(user_id=user.id).first()
    if has_entries is None and has_profiles is None:
        return False
    if has_entries is not None and not entries_public_only(
            user, public_privacy=False):
        return True
    return not profiles_public_only(user)


def note_private_read(user):
    """Called where a profile pass reads the user's writing (a batch
    submission, a saved version, a window pass): when their entries are
    not public-only, mark the user for good (User.profile_private_read).
    Nothing clears the mark automatically. The caller commits."""
    if user is None or user.profile_private_read:
        return
    if not entries_public_only(user):
        user.profile_private_read = True


# ── The question (#599, Peter 2026-11-05) ────────────────────────────────
# "Is it fine for you if we use both Anthropic and OpenAI for the
# background tasks, or do you want to stick to just one of them?"
# Until a user says yes, their writing goes to their own provider only.

# After a no, an import asks again only once the no is at least this old
# (Peter, 2026-11-05: "at least a month old"; a month read as 30 days).
REASK_AFTER_NO = timedelta(days=30)

# Where the client asks: "model" when the user changes their preferred
# model on the Account page, "visit" when they open Loore, "import" on an
# import's result.
ASK_CONTEXTS = ("model", "visit", "import")


def agreed_to_both(user):
    """The user's yes as the database holds it now, not as this session
    loaded it: a no given while a profile pass runs counts from the next
    check (every slice of requests is checked again before it is sent)."""
    if user is None or user.id is None:
        return False
    value = (db.session.query(User.profile_both_providers)
             .filter(User.id == user.id).scalar())
    return bool(value)


def both_providers_answer(user):
    """True (both), False (one provider) or None (never answered: "we
    don't know", not "no")."""
    if user is None or user.profile_both_providers_answered_at is None:
        return None
    return bool(user.profile_both_providers)


def set_both_providers(user, value, now=None):
    """Record the user's own answer and when they gave it. The caller
    commits."""
    user.profile_both_providers = bool(value)
    user.profile_both_providers_answered_at = now or datetime.utcnow()


def has_entries(user_id):
    """Whether the user has made at least one entry, written in Loore or
    imported (Peter: "after the 1st reflection", and an import counts):
    a user node that is not deleted and not the prompt node a Voice, Text
    or Glean session starts with. Metadata only; stops at the first row."""
    return db.session.query(Node.id).filter(
        Node.user_id == user_id, Node.node_type == "user",
        Node.deleted_at.is_(None), Node.prompt_key.is_(None),
    ).first() is not None


def profile_provider(user):
    """The provider of the user's preferred model (else the default
    model): "anthropic" or "openai", the one a no keeps them to."""
    from backend.utils.llm_nodes import default_model_for
    models = current_app.config.get("SUPPORTED_MODELS") or {}
    return (models.get(default_model_for(user)) or {}).get("provider")


def both_providers_ask(user, now=None):
    """Where the client should ask the question now, by context
    (ASK_CONTEXTS). The rules (Peter, 2026-11-05):

    - never a user who said yes;
    - never an account whose AI usage is None (no job runs for it);
    - "model": the user has never answered;
    - "visit": the user has never answered and has at least one entry,
      written or imported;
    - "import": the user has never answered, or said no at least
      REASK_AFTER_NO ago.

    Closing the question without an answer records nothing, so the next
    occasion asks again. The client decides which page may show it (never
    during a recording or a Voice or Text session)."""
    from backend.utils.privacy import account_allows_ai
    ask = dict.fromkeys(ASK_CONTEXTS, False)
    if user is None or not account_allows_ai(user):
        return ask
    answered = user.profile_both_providers_answered_at
    if answered is None:
        ask["model"] = True
        ask["import"] = True
        ask["visit"] = has_entries(user.id)
        return ask
    if user.profile_both_providers:
        return ask
    now = now or datetime.utcnow()
    ask["import"] = now - answered >= REASK_AFTER_NO
    return ask


def ask_after_import(user, ai_usage, added):
    """Whether an import's result asks the question: the import added
    entries that AI may read (its AI usage allows it), and the "import"
    rule of ``both_providers_ask`` holds. Best-effort: False on any
    error, so an import's result never fails over it."""
    from backend.utils.privacy import AI_ALLOWED
    if not added or ai_usage not in AI_ALLOWED:
        return False
    try:
        return bool(both_providers_ask(user)["import"])
    except Exception:
        db.session.rollback()
        current_app.logger.warning(
            "Both-providers check after import failed", exc_info=False)
        return False


# ── Search data and the one-provider answer ──────────────────────────────
# Search by meaning needs an embedding of every AI-readable entry and of
# the search words, and the embedding model is one provider's
# (utils/embeddings.EMBEDDING_PROVIDER). A user who answered that their
# writing stays with their own provider, when that provider is another
# one, gets no embedding call: nothing new is embedded for them and
# search by meaning is off, which the apps say where the search would be.
# A user who never answered is not covered by this rule ("we don't
# know", as above). Vectors stored before the answer are kept.

def _answered_one_provider():
    return and_(User.profile_both_providers_answered_at.isnot(None),
                   User.profile_both_providers.is_(False))


def _pref_keeps_from_embeddings(preferred_model):
    """Whether an account with this saved model (None or "": the default
    model) is on a provider other than the embedding model's. A provider
    that cannot be told counts as another one."""
    from types import SimpleNamespace
    from backend.utils.embeddings import EMBEDDING_PROVIDER
    return profile_provider(
        SimpleNamespace(preferred_model=preferred_model or None)
    ) != EMBEDDING_PROVIDER


def kept_from_embeddings(user):
    """Whether no embedding call may be made for this user: they answered
    "one provider" (``both_providers_answer`` is False) and their provider
    is not the embedding model's."""
    if both_providers_answer(user) is not False:
        return False
    return _pref_keeps_from_embeddings(user.preferred_model)


def search_kept_to_provider(user):
    """The id of the provider the user keeps to when that turns search by
    meaning off for them, else None (the user JSON's
    `search_kept_to_provider`; "unknown" for a provider that cannot be
    told)."""
    if not kept_from_embeddings(user):
        return None
    return profile_provider(user) or "unknown"


def kept_from_embeddings_clause():
    """``kept_from_embeddings`` as a SQL clause on User, for the search-data
    sweep. The provider of a saved model comes from the configuration, so
    the saved models of the accounts that answered "one provider" are read
    first (one short query) and the clause names those on another
    provider. Never NULL, so it can be negated."""
    answered_no = _answered_one_provider()
    pref = func.coalesce(User.preferred_model, "")
    prefs = [p for (p,) in db.session.query(pref).filter(
        answered_no).distinct()]
    kept = [p for p in prefs if _pref_keeps_from_embeddings(p)]
    if not kept:
        return false()
    return and_(answered_no, pref.in_(kept))
