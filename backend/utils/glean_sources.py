"""Glean's sources (NEWS_GLEAN_V1, experimental): what a Glean reads.

  people       the Community Archive's tweets (utils/ca_feed.py): Glean as
               it has been, the only source with the experiment off;
  news         the last day of news articles (utils/news_glean.py);
  world_risks  the Sentinel monitor's daily digest (utils/sentinel.py,
               utils/world_risks.py).

Who has which (owner, 2026-12-03; opened to everyone 2026-12-16):
  - Glean's own switch (utils/glean.glean_enabled) stays the master: with
    it off there is no source at all.
  - With the experiment off, or for an account News and World risks are
    not granted to, the one source is People, exactly as before: none of
    the fields below is sent, and the pages show the plain Glean button.
  - News and World risks are granted to an admin, and with
    NEWS_GLEAN_FOR_ALL / WORLD_RISKS_FOR_ALL (each its own switch) to
    every account inside Glean's rollout gate
    (news_glean.source_granted). World risks is offered only while a
    Sentinel sign-in is stored.
  - Where a source besides People is granted, the Account page offers a
    tick box per source: an admin sees all three (one Loore cannot offer
    yet greyed, with the sign-in command), anyone else only the sources
    offered to them. Unticked, a source is absent from the Glean menus.
    The defaults: People ticked for an account with X or Community
    Archive data, News and World risks ticked. With a *_FOR_ALL switch
    on, Glean itself is on by default for every account in the gate
    (glean.glean_default_on), so an account without X data gleans News.
  - The Glean button gleans the user's chosen source (User.glean_source,
    remembered on the server); the first enabled one while they have not
    chosen, or when the chosen one is no longer enabled.
"""

PEOPLE = "people"
NEWS = "news"
WORLD_RISKS = "world_risks"
ORDER = (PEOPLE, NEWS, WORLD_RISKS)
NAMES = {PEOPLE: "People", NEWS: "News", WORLD_RISKS: "World risks"}


def _is_admin(user):
    return getattr(user, "is_admin", False) is True


def choice_applies(user, config=None):
    """Whether *user* has a choice of sources: News is granted to them
    (an admin; with NEWS_GLEAN_FOR_ALL anyone inside Glean's rollout
    gate), or World risks is granted and can be offered (a Sentinel
    sign-in is stored)."""
    from backend.utils.news_glean import source_granted
    if source_granted(user, NEWS, config):
        return True
    if not source_granted(user, WORLD_RISKS, config):
        return False
    from backend.utils.sentinel import login_state
    return login_state(config) is not None


def offered(user, config=None):
    """The sources Loore's settings offer *user*, in ORDER, whatever the
    user's own switches: People; News where it is granted; World risks
    where it is granted and a Sentinel sign-in is stored, also one that
    has run out (the items fetched with it can still be gleaned, and an
    admin's menu says to sign in again)."""
    from backend.utils.news_glean import source_granted
    out = [PEOPLE]
    if source_granted(user, NEWS, config):
        out.append(NEWS)
    if source_granted(user, WORLD_RISKS, config):
        from backend.utils.sentinel import login_state
        if login_state(config) is not None:
            out.append(WORLD_RISKS)
    return out


def available(user, config=None):
    """The sources *user* could tick, in ORDER (none with Glean off)."""
    from backend.utils.glean import glean_enabled
    if user is None or not glean_enabled(user):
        return []
    if not choice_applies(user, config):
        return [PEOPLE]
    return offered(user, config)


def default_ticked(user):
    """The ticks while the user has not chosen: People with X or
    Community Archive data (Glean's own default before News), News and
    World risks on. People also for an account other than an admin's
    that turned Glean on itself: before News was open to it, Glean was
    the tweets, so that is what it chose (an explicit choice wins, as
    for Glean's own switch)."""
    from backend.utils.glean import has_x_or_archive_data

    def people():
        if (not _is_admin(user)
                and getattr(user, "glean_enabled", None) is True):
            return True
        return has_x_or_archive_data(user)
    return [s for s in ORDER if s != PEOPLE or people()]


def ticked(user):
    """The sources *user* ticked (their saved list, else the defaults)."""
    raw = getattr(user, "glean_sources", None)
    if raw is None:
        return default_ticked(user)
    return [s for s in ORDER if s in raw.split(",")]


def enabled(user, config=None):
    """The sources the Glean menus offer *user*, in ORDER."""
    offered = available(user, config)
    if not choice_applies(user, config):
        return offered
    picked = set(ticked(user))
    return [s for s in offered if s in picked]


def selected(user, config=None, sources=None):
    """The source the Glean button gleans: the user's choice while it is
    enabled, else the first enabled one; None without any."""
    sources = enabled(user, config) if sources is None else sources
    choice = getattr(user, "glean_source", None)
    if choice in sources:
        return choice
    return sources[0] if sources else None


def note(source, user, config=None):
    """Why a source is not offered, in plain words, or None. Only for an
    admin: the sign-in is an admin's command, and anyone else is listed
    only the sources offered to them."""
    if source != WORLD_RISKS or not _is_admin(user) \
            or not choice_applies(user, config):
        return None
    from backend.utils.sentinel import login_state
    state = login_state(config)
    if state == "expired":
        return "Sign in to Sentinel again (flask news-sentinel-login)."
    if state is None:
        return "Needs a Sentinel sign-in (flask news-sentinel-login)."
    return None


def user_fields(user, config=None):
    """The current-user payload's source fields: nothing with the
    experiment off or for a user without the choice (the pages then show
    Glean as before). Otherwise the enabled sources, the chosen one, and
    for the Account page the sources with whether each is offered now and
    ticked: every source for an admin, the ones Loore offers them
    (offered) for anyone else."""
    if user is None or not choice_applies(user, config):
        return {}
    sources = enabled(user, config)
    offered_now = set(available(user, config))
    picked = set(ticked(user))
    listed = ORDER if _is_admin(user) else offered(user, config)
    return {
        "glean_sources": [{"key": s, "name": NAMES[s]} for s in sources],
        "glean_source": selected(user, config, sources),
        "glean_source_choices": [{
            "key": s, "name": NAMES[s],
            "available": s in offered_now,
            "ticked": s in picked,
            "note": note(s, user, config),
        } for s in listed],
    }


def parse_source(value):
    """A source key from a request, or raise ValueError."""
    if value not in ORDER:
        raise ValueError(f"Unknown Glean source: {value!r}")
    return value


def parse_ticked(value, user=None, config=None):
    """The stored form of a ticked list from a request (a comma list in
    ORDER), or raise ValueError. With *user*: a list that leaves no source
    the user can be offered ticked, while Glean is on, is refused (Glean
    with nothing to glean is Glean off)."""
    if not isinstance(value, list) or any(v not in ORDER for v in value):
        raise ValueError("glean_sources must be a list of "
                         + ", ".join(ORDER))
    if user is not None and choice_applies(user, config):
        offered_now = available(user, config)
        if offered_now and not any(s in offered_now for s in value):
            raise ValueError("Tick at least one source, or turn Glean off.")
        if not _is_admin(user):
            # A source the account's Account page does not list (not
            # offered to it yet) keeps its tick, so one that opens later
            # starts as its default, not as unticked.
            shown = offered(user, config)
            value = list(value) + [s for s in ticked(user) if s not in shown]
    return ",".join(s for s in ORDER if s in value)


# What is waiting in each source, for the Glean menu. A count only where
# it is one cheap query.

def _ask_people_count():
    from backend.tasks.news import count_people_day
    count_people_day.delay()


def waiting(source, now=None, user=None):
    """The menu's line for *source*: what a glean of it would read."""
    from datetime import datetime, timedelta
    now = now or datetime.utcnow()
    if source == PEOPLE:
        # The count is the experiment's (and never counted in a request:
        # ca_feed.stored_day_tweet_count).
        if user is None or not choice_applies(user):
            return "tweets, last day"
        from backend.utils.ca_feed import stored_day_tweet_count
        count = stored_day_tweet_count(request_count=_ask_people_count)
        if count is None:
            return "tweets, last day"
        return f"{count:,} tweets, last day"
    if source == NEWS:
        from backend.extensions import db
        from backend.models import NewsItem
        count = (db.session.query(db.func.count(NewsItem.id))
                 .filter(NewsItem.published_at >= now - timedelta(days=1),
                         db.or_(NewsItem.old_news.is_(None),
                                NewsItem.old_news.is_(False)))
                 .scalar()) or 0
        return f"{count:,} articles, last day"
    if source == WORLD_RISKS:
        from backend.utils.sentinel import latest_items_count, login_state
        # Only an admin can sign in again; anyone else sees the count.
        if login_state() == "expired" and (user is None or _is_admin(user)):
            return "Sign in to Sentinel again"
        count = latest_items_count()
        return f"{count:,} items from Sentinel"
    return ""
