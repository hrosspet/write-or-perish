"""Taking part: the one switch at the top of the Intentions page, "Look
for people whose intentions meet mine" (docs/INTRODUCTIONS.md, "Taking
part"; INTRODUCTIONS_V1).

Off for every account until its person turns it on. While it is off:

* Loore does not look for people for them: no lines are written, no search
  starts, and one that runs ends (introduction_jobs asks ``takes_part``
  before every request it makes, and before it saves).
* They are not shown to others. Whoever compares people or published
  intentions for somebody else leaves out the accounts that do not take
  part: a search does it by ``away`` below, and a comparison of published
  intentions has to ask the same.
* An introduction nobody has acted on yet is not shown (``untouched``),
  neither to them nor with them to others.

What they published stays on their public page. The person of an
introduction they acted on stays as well: they wrote to somebody, and can
finish that.

Looking for people reads the person's text with a model, so an account
whose AI usage is off does not take part, whatever the switch says.
"""
from backend.extensions import db
from backend.models import ExternalAccount, Introduction, PublicPerson, User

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
    message of an introduction they act on does not need the switch.
    Commits."""
    from backend.utils import introduction_jobs as jobs
    from backend.utils.privacy import account_allows_ai
    if not account_allows_ai(user):
        jobs.end_jobs(user, jobs.AI_OFF)
    elif provider_changed:
        jobs.end_jobs(user, jobs.PROVIDER_CHANGED)
    elif not takes_part(user):
        jobs.end_jobs(user, OFF, messages=False)


# ── The others ──────────────────────────────────────────────────────────

def _somebody_signed_in():
    """SQL form of activity.sign_in_status(user) != "never": an account
    Loore prepared for somebody who never came has no person who could
    have chosen."""
    from backend.utils.activity import LAST_SEEN_SINCE
    return db.or_(User.last_seen_at.isnot(None),
                  User.accepted_terms_at.isnot(None),
                  User.created_at.is_(None),
                  User.created_at < LAST_SEEN_SINCE)


def _does_not_take_part():
    """SQL form of not takes_part(user)."""
    from backend.utils.privacy import AI_ALLOWED
    from backend.utils.review_account import TEST_PLAN
    return db.or_(User.intention_matching_enabled.isnot(True),
                  db.func.coalesce(User.default_ai_usage, "none").notin_(
                      list(AI_ALLOWED)),
                  db.func.coalesce(User.plan, "") == TEST_PLAN,
                  User.deleted_at.isnot(None))


def away():
    """A condition on PublicPerson: this person of the pool has a Loore
    account, and does not take part. Known by the account's X id, by its X
    bookmarks connection, or by the handle it was made ready for: all that
    ties an account to somebody who writes in public."""
    from backend.utils.public_people import SOURCE_COMMUNITY_ARCHIVE
    from backend.utils.referrals import normalise_handle
    x_ids, handles = set(), set()
    for x_id, handle, bookmarks in db.session.query(
            User.twitter_id, User.prefilled_handle,
            ExternalAccount.external_user_id).outerjoin(
            ExternalAccount, db.and_(ExternalAccount.user_id == User.id,
                                     ExternalAccount.provider == "twitter")
            ).filter(_somebody_signed_in(), _does_not_take_part()):
        x_ids |= {str(x) for x in (x_id, bookmarks) if x}
        handles |= {normalise_handle(handle)} - {None}
    return db.or_(
        db.and_(PublicPerson.source == SOURCE_COMMUNITY_ARCHIVE,
                PublicPerson.account_id.in_(x_ids)),
        db.func.lower(PublicPerson.handle).in_(handles))


def untouched(row):
    """Whether nobody has done anything with this introduction yet: not
    set aside, not written to, no message begun, no page, no answer."""
    return (row.state == "new" and row.message is None
            and row.message_state is None and row.page_made_at is None
            and row.answer is None)


def shown(user, rows):
    """*rows* (introductions of *user*'s) without the untouched ones that
    are not to be shown: all of them while the user does not take part,
    and those with a person who does not."""
    fresh = [r for r in rows if untouched(r)]
    if not fresh:
        return rows
    if takes_part(user):
        gone = {i for (i,) in db.session.query(Introduction.id).join(
            PublicPerson, PublicPerson.id == Introduction.public_person_id)
            .filter(Introduction.id.in_([r.id for r in fresh]), away())}
    else:
        gone = {r.id for r in fresh}
    return [r for r in rows if r.id not in gone]
