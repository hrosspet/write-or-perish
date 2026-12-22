"""Taking part, and what may be compared (docs/INTRODUCTIONS.md, "Taking
part"; INTRODUCTIONS_V1).

The one switch at the top of the Intentions page, "Look for people whose
intentions meet mine", is off for every account until its person turns it
on. While it is off:

* Loore does not look for people for them: no search starts, and one that
  runs ends (introduction_jobs asks ``takes_part`` before every request it
  makes, and before it saves).
* They are not shown to others: ``others`` leaves them out, and an
  introduction nobody has acted on yet is no longer shown (``shown``),
  neither to them nor with them to others.

What they published stays on their public page. An introduction somebody
acted on stays as well, and can be finished.

Looking for people reads the person's text with a model, so an account
whose AI usage is off does not take part, whatever the switch says.

Compared is only what a person published from their Intentions page and
everybody can read at that moment (``own``, ``others``), and only while its
AI usage allows a model to read it. An introduction rests on two such
texts, word for word: when one of them is changed or taken back, an
introduction nobody has acted on is gone (``Now.stands``).
"""
from backend.extensions import db
from backend.models import (
    ExternalAccount, Introduction, Node, PublicPerson, ShareDraft, User,
)
from backend.utils import intention_publishing as publishing

AI_OFF = ("AI usage is off for this account, so Loore can't look for "
          "people. You can turn it on in Settings.")
OFF_CODE = "matching_off"
OFF = ("Loore isn't looking for people for you now. You can turn it on at "
       "the top of your Intentions page.")


def takes_part(user):
    """Whether Loore may look for people for *user* and show them to
    others."""
    from backend.utils.privacy import account_allows_ai
    return bool(user is not None and user.intention_matching_enabled
                and account_allows_ai(user))


def save(user, on):
    """The person's own choice. Returns the sentence that refuses it, or
    None. The caller commits, then calls ``after_save``."""
    from backend.utils.privacy import account_allows_ai
    if on and not account_allows_ai(user):
        return AI_OFF
    user.intention_matching_enabled = on
    return None


def after_save(user, provider_changed=False):
    """After a change of the switch, of AI usage or of the model: what is
    under way for them and no longer allowed ends at once. The first
    message to somebody they write to does not need the switch.
    Commits."""
    from backend.utils import introduction_jobs as jobs
    from backend.utils.privacy import account_allows_ai
    if not account_allows_ai(user):
        jobs.end_jobs(user, jobs.AI_OFF)
    elif provider_changed:
        jobs.end_jobs(user, jobs.PROVIDER_CHANGED)
    elif not takes_part(user):
        jobs.end_jobs(user, OFF, messages=False)


# ── What is compared ────────────────────────────────────────────────────

def _somebody_signed_in():
    """SQL form of activity.sign_in_status(user) != "never": an account
    Loore prepared for somebody who never came has no person in it."""
    from backend.utils.activity import LAST_SEEN_SINCE
    return db.or_(User.last_seen_at.isnot(None),
                  User.accepted_terms_at.isnot(None),
                  User.created_at.is_(None),
                  User.created_at < LAST_SEEN_SINCE)


def _switched_on():
    """SQL form of takes_part(user), for accounts whose public pages are
    on."""
    from backend.utils.privacy import AI_ALLOWED
    from backend.utils.review_account import TEST_PLAN
    return db.and_(User.intention_matching_enabled.is_(True),
                   User.default_ai_usage.in_(list(AI_ALLOWED)),
                   db.func.coalesce(User.plan, "") != TEST_PLAN,
                   User.deleted_at.is_(None),
                   User.public_sharing_enabled.is_(True))


def shown_to_others(user):
    """Whether Loore may show *user* to somebody else: they take part, and
    the account is one that may use Loore and has Introductions."""
    from backend.utils.approval import approved_now
    from backend.utils.introduction_jobs import introductions_available
    return bool(takes_part(user) and approved_now(user)
                and introductions_available(user))


def _comparable(query):
    from backend.utils.privacy import AI_ALLOWED
    return query.filter(Node.ai_usage.in_(list(AI_ALLOWED)))


def own(user):
    """The published intentions of *user*'s a search of theirs compares,
    the oldest first: read by everybody, and by a model."""
    if not publishing.switched_on() or not user.public_sharing_enabled:
        return []
    return publishing.as_pieces(_comparable(publishing.published().filter(
        ShareDraft.user_id == user.id)))


def met_already(user_id):
    """The ids of the accounts a user is not shown again: whoever was
    shown to them, whoever asked to be introduced to them, and whoever
    said of them "Not for me", with whom nothing can come about."""
    mine = db.session.query(Introduction.other_user_id).filter(
        Introduction.user_id == user_id,
        Introduction.other_user_id.isnot(None))
    theirs = db.session.query(Introduction.user_id).filter(
        Introduction.other_user_id == user_id,
        db.or_(Introduction.asked_at.isnot(None),
               Introduction.state == "set_aside"))
    return {i for (i,) in mine} | {i for (i,) in theirs}


def _others(user):
    """The query of the others' published intentions a search of *user*'s
    may read, as far as SQL can tell."""
    return _comparable(publishing.published()).join(
        User, User.id == ShareDraft.user_id).filter(
        User.id.notin_(met_already(user.id) | {user.id}), _switched_on())


def others(user):
    """[(account, [its pieces, the oldest first])]: everybody who takes
    part and has published an intention, but *user* and whoever they have
    met here already."""
    if not publishing.switched_on():
        return []
    by_user = {}
    for piece in publishing.as_pieces(_others(user)):
        by_user.setdefault(piece.share.user_id, []).append(piece)
    accounts = User.query.filter(User.id.in_(list(by_user))).order_by(
        User.id).all()
    return [(u, by_user[u.id]) for u in accounts if shown_to_others(u)]


def others_count(user):
    """How many people ``others`` has, without reading a text."""
    if not publishing.switched_on():
        return 0
    ids = {i for (i,) in _others(user).order_by(None).with_entities(
        ShareDraft.user_id).distinct()}
    return sum(shown_to_others(u) for u in User.query.filter(
        User.id.in_(ids))) if ids else 0


def on_loore():
    """A condition on PublicPerson: this person of the archive has a Loore
    account. They are compared only by what they publish there, if they
    take part, and never by their posts. Known by the account's X id, by
    its X bookmarks connection, or by the handle it was made ready for: all
    that ties an account to somebody who writes in public."""
    from backend.utils.public_people import SOURCE_COMMUNITY_ARCHIVE
    from backend.utils.referrals import normalise_handle
    x_ids, handles = set(), set()
    for x_id, handle, bookmarks in db.session.query(
            User.twitter_id, User.prefilled_handle,
            ExternalAccount.external_user_id).outerjoin(
            ExternalAccount, db.and_(ExternalAccount.user_id == User.id,
                                     ExternalAccount.provider == "twitter")
            ).filter(_somebody_signed_in()):
        x_ids |= {str(x) for x in (x_id, bookmarks) if x}
        handles |= {normalise_handle(handle)} - {None}
    return db.or_(
        db.and_(PublicPerson.source == SOURCE_COMMUNITY_ARCHIVE,
                PublicPerson.account_id.in_(x_ids)),
        db.func.lower(PublicPerson.handle).in_(handles))


# ── What is shown ───────────────────────────────────────────────────────

class Now:
    """The accounts and the published intentions behind *rows* of
    introductions, as they are at this moment. *fresh*: read again also
    what this session has read before."""

    def __init__(self, rows, fresh=False):
        from backend.utils.encryption import prefetch_deks
        rows = list(rows)
        prefetch_deks([r.content for r in rows])
        shares = {i for r in rows for i in (r.own_share_id, r.other_share_id)
                  if i is not None}
        accounts = {i for r in rows for i in (r.user_id, r.other_user_id)
                    if i is not None}

        def query(q):
            return q.populate_existing() if fresh else q

        self._pieces = {p.share.id: p for p in publishing.as_pieces(query(
            publishing.published().filter(ShareDraft.id.in_(shares))))
        } if shares and publishing.switched_on() else {}
        self.accounts = {u.id: u for u in query(User.query.filter(
            User.id.in_(accounts)))} if accounts else {}
        people = {r.public_person_id for r in rows
                  if r.public_person_id is not None}
        self._have_accounts = {i for (i,) in db.session.query(
            PublicPerson.id).filter(PublicPerson.id.in_(people), on_loore())
        } if people else set()

    def account(self, user_id):
        return self.accounts.get(user_id)

    def readable(self, user_id, share_id):
        """The published intention, while everybody can read it."""
        piece = self._pieces.get(share_id)
        account = self.accounts.get(user_id)
        if (piece is None or account is None
                or piece.share.user_id != user_id
                or account.deleted_at is not None
                or not account.public_sharing_enabled):
            return None
        return piece

    def _unchanged(self, user_id, share_id, digest):
        """Whether that intention may still be compared, and says what it
        said when the introduction was found."""
        from backend.utils.privacy import AI_ALLOWED
        piece = self.readable(user_id, share_id)
        return bool(piece is not None and piece.node.ai_usage in AI_ALLOWED
                    and piece.digest == digest)

    def stands(self, row):
        """Whether the introduction could be made as it is written: both
        people take part, and both texts it rests on are still public,
        word for word. One with somebody of the archive also ends when
        that person comes to Loore."""
        rests_on = (row.get_json("content") or {}).get("rests_on") or {}
        if (not takes_part(self.account(row.user_id))
                or not self._unchanged(row.user_id, row.own_share_id,
                                       rests_on.get("own"))):
            return False
        if row.public_person_id is not None:
            return row.public_person_id not in self._have_accounts
        return (shown_to_others(self.account(row.other_user_id))
                and self._unchanged(row.other_user_id, row.other_share_id,
                                    rests_on.get("other")))


def untouched(row):
    """Whether nothing has come of this introduction yet: with somebody of
    the archive, not set aside, not written to, no message begun, no page,
    no answer; with an account, not asked for."""
    if row.state in ("asked", "left_out"):
        return False
    if row.public_person_id is None:
        return True
    return (row.state == "new" and row.message is None
            and row.message_state is None and row.page_made_at is None
            and row.answer is None)


def shown(rows, now=None):
    """*rows* without the untouched ones that no longer stand."""
    now = now or Now(rows)
    return [r for r in rows if not untouched(r) or now.stands(r)]
