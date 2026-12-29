"""Giving a share draft to people one chooses (docs/SHARE-SUGGESTIONS.md,
"Who gets it"): the text becomes an entry of the person's own that only the
readers of Circles see. Circles (utils/circles.py) is a feature of its own
with its own switch. Where it is missing or off, nothing here is offered.
"""
from backend.extensions import db
from backend.models import Node
from backend.utils.language_marks import without_any
from backend.utils.quotes import find_quote_ids

NOT_HERE = "Sharing with people you choose is not available here now."
QUOTES = ("This text quotes one of your entries, and no other user can read "
          "that entry. Put the words in instead of the quote, then give it.")


class GiveRefused(Exception):
    """A sentence for the person, an HTTP status and a code; *unknown*:
    names nobody has."""

    def __init__(self, message, status=400, code="give_refused",
                 unknown=()):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code
        self.unknown = list(unknown)


def _circles():
    try:
        from backend.utils import circles
        return circles
    except ImportError:
        return None


def people_ready(user):
    """Whether *user* can choose who reads something (Circles)."""
    circles = _circles()
    return circles is not None and bool(circles.circles_enabled(user))


def give(user, content, ai_usage, circle_ids, usernames):
    """The entry with *content* that only *circle_ids* (the user's own) and
    *usernames* read. Flushed; the caller commits. GiveRefused when there
    is nobody, or somebody who cannot be."""
    circles = _circles()
    if not people_ready(user):
        raise GiveRefused(NOT_HERE, 409, "circles_off")
    if find_quote_ids(without_any(content or "")):
        raise GiveRefused(QUOTES, 409, "quotes_inside")
    from backend.utils.tokens import approximate_token_count
    node = Node(user_id=user.id, human_owner_id=user.id, parent_id=None,
                node_type="user", privacy_level="private", ai_usage=ai_usage,
                token_count=approximate_token_count(content))
    node.set_content(content)
    db.session.add(node)
    db.session.flush()
    try:
        circles.set_audience(node, user, circle_ids, usernames)
    except circles.AudienceError as e:
        raise GiveRefused(e.message, e.status, e.code, e.unknown)
    return node


def readers(node):
    """The names of who reads *node* now, for its owner."""
    circles = _circles()
    if circles is None or node is None or node.deleted_at is not None:
        return []
    return [u.username for u in circles.readers_of(node)]
