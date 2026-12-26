""""Think about it in Loore" (INTRODUCTIONS_V1): an introduction attached to
a new private entry of the person who reads it, as a glean attaches a post.

The text is kept as a reference of theirs (ExternalItem,
SOURCE_INTRODUCTION), quoted in the entry by {quote_ext:ID}. It holds what
the page showed them when they wrote the entry, and no contact. Nobody
else is told of it, and nothing in what the other person reads changes.

It is not one of their saved references (ExternalItem.saved): it is in no
list, digest or suggestion, and is read where the entry quotes it.

The copy stays when the other person changes their mind later: the entry
would make no sense without it, and what it says was public when it was
made. When that person deletes their content or account, or asks to be
left out, the text goes (``forget``). A post of somebody of the archive
goes from it when the post is no longer public, and with the last one all
that Loore wrote (``posts_gone``). What the person wrote themselves, in the
entry or into the copy, stays.
"""
from difflib import SequenceMatcher

from backend.extensions import db
from backend.models import (
    SOURCE_INTRODUCTION, ExternalItem, ExternalItemEmbedding,
)
from backend.utils import intention_matching as matching
from backend.utils import introductions as pipeline

AUTHOR = "Loore"
FORGOTTEN = ("The person this introduction was about is no longer here, so "
             "its text is deleted.")
POSTS_GONE = ("The posts this introduction rested on are no longer public, so "
              "its text is deleted.")
# INTRODUCED NUMBERS (heuristics, 2026-12-22): from which likeness on a
# paragraph the user edited is still Loore's, and how long a piece of it
# has to be to count as copied.
SAME_PARAGRAPH = 0.6
COPIED_CHARS = 25
# The first line: who is speaking to whom, and where it stands. Loore
# reads it as well as the person.
_STANDS = {
    "new": "Loore found somebody you could meet. You haven't decided yet, "
           "and they don't know about it.",
    "taken_back": "Loore found somebody you could meet. You asked to be "
                  "introduced, and that is taken back now.",
    "set_aside": "Loore found somebody you could meet. You said it is not "
                 "for you. They don't know about it.",
    "asked": "Loore found somebody you could meet. You asked to be "
             "introduced and wait for their answer.",
    "met": "Loore introduced the two of you. Both of you said yes.",
    "archive": "Loore found somebody you could write to. They are not on "
               "Loore and don't know about it, unless you wrote to them.",
    "open": "Somebody asked Loore to be introduced to you. You haven't "
            "answered yet.",
    "no": "Somebody asked Loore to be introduced to you. You said no.",
}


def _for_a_model(intention, now, user_id, share_id):
    """A published intention's text, while its AI usage allows a model to
    read it: the entry usually gets a reply."""
    from backend.utils.privacy import AI_ALLOWED
    piece = now.readable(user_id, share_id)
    return (intention["text"] if intention and piece is not None
            and piece.node.ai_usage in AI_ALLOWED else None)


def _plain(text):
    """What other people wrote is text here, never a marker that would be
    filled in with something of the reader's."""
    return text.replace("{", "(").replace("}", ")")


def _post(post):
    return f"A post of {post['date']}: “{post['text']}”"


def _archive_parts(texts, guess, name, handle):
    from backend.utils.introduction_jobs import text_parts
    return [_STANDS["archive"]] + text_parts(texts, name) + [
        f"{name} (@{handle} on X) seems to be trying to do this; it is a "
        f"guess from public posts: {guess}"]


def _body(row, data, theirs):
    from backend.utils.introduction_jobs import text_parts
    now = matching.Now([row])
    person = data["person"]
    name = person["name"] or f"@{person['handle']}"
    texts = {k: data[k] for k in pipeline.TEXT_FIELDS}
    if person["kind"] == "archive":
        parts = _archive_parts(texts, data["guess"], name, person["handle"])
        parts += [_post(p) for p in data["posts"]]
    else:
        parts = [_STANDS["taken_back" if data.get("taken_back")
                         else data["state"]]] + text_parts(texts, name)
        ids = ((row.user_id, row.own_share_id) if theirs
               else (row.other_user_id, row.other_share_id))
        said = _for_a_model(data["intention"], now, *ids)
        parts.append(f"{name}" + (f": {person['about']}"
                                  if person["about"] else "")
                     + (f"\n\nTheir published intention: “{said}”"
                        if said else ""))
    ids = ((row.other_user_id, row.other_share_id) if theirs
           else (row.user_id, row.own_share_id))
    own = _for_a_model(data["own"], now, *ids)
    if own:
        parts.append(f"Your published intention: “{own}”")
    return _plain("\n\n".join(parts))


def attach(user, introduction_id):
    """The reference for the entry *user* is about to save: {"id"}. The
    text as the page shows it now; one the user edited stays theirs. The
    posts of somebody of the archive are looked up first, when there is a
    newer export: what is gone is not copied. Commits.

    What is copied is read under the locks of lock_with_people. The other
    person may be leaving or deleting everything at this moment: either
    that comes first and there is nothing to copy, or it waits and finds
    the copy (``forget``)."""
    from backend.utils import introduction_requests as requests
    from backend.utils import introduction_jobs as jobs
    from backend.utils.row_locks import locked
    found = requests.one(user, introduction_id)
    if "yours" in found and found["yours"].get("posts") is not None:
        # The lookup may take seconds: not under the locks below.
        jobs.usable(user, introduction_id)
    return {"id": locked(lambda: _attach(user, introduction_id),
                         new_texts=1).id}


def _attach(user, introduction_id):
    from backend.utils import introduction_requests as requests
    from backend.utils import introduction_jobs as jobs
    from backend.utils.document_reference import compose
    from backend.utils.hidden_rows import reclaim_external_items
    row = jobs.lock_with_people(introduction_id)
    if row is not None and row.content and row.public_person_id is not None:
        jobs._usable(row)   # a newer export since: usually nothing to do
    found = requests.one(user, introduction_id)
    theirs = "theirs" in found
    data = found["theirs"] if theirs else found["yours"]
    if not data.get("person"):
        raise jobs.IntroductionError(jobs.GONE, 409, "gone")
    text = compose(data["title"], AUTHOR, _body(row, data, theirs))
    key = {"user_id": user.id, "source": SOURCE_INTRODUCTION,
           "external_id": str(introduction_id)}
    reclaim_external_items(user.id, [key["external_id"]],
                           sources=[SOURCE_INTRODUCTION])
    # Two presses at once do not make two: the account is locked.
    item = ExternalItem.query.filter_by(**key).first()
    if item is None:
        item = ExternalItem(**key, public_source=False)
        db.session.add(item)
    if item.content is None or item.edited_at is None:
        item.set_content(text)
    return item


def copies_of(introduction_ids):
    from backend.utils.hidden_rows import including_hidden_rows
    if not introduction_ids:
        return []
    with including_hidden_rows():
        return ExternalItem.query.filter(
            ExternalItem.source == SOURCE_INTRODUCTION,
            ExternalItem.external_id.in_(
                [str(i) for i in introduction_ids])).all()


def copied():
    """The ids of the introductions somebody has a copy of."""
    from backend.utils.hidden_rows import including_hidden_rows
    with including_hidden_rows():
        return [int(i) for (i,) in db.session.query(
            ExternalItem.external_id).filter(
            ExternalItem.source == SOURCE_INTRODUCTION).distinct()]


def _replace(item, text):
    """The copy's new text; nothing made from the old one is kept."""
    from backend.utils.audio_storage import clear_tts_artifacts
    item.set_content(text)
    clear_tts_artifacts(item)
    ExternalItemEmbedding.query.filter_by(item_id=item.id).delete()


def forget(introduction_ids):
    """Delete the text from every copy of these introductions. The entry
    that quotes one stays, and shows that it is gone. The caller
    commits."""
    from backend.utils.document_reference import compose
    for item in copies_of(introduction_ids):
        _replace(item, compose(None, AUTHOR, FORGOTTEN))


def _is_one_of(paragraph, theirs):
    """Whether *paragraph*, of a copy the user edited, is one of *theirs*
    after a small change, a part of one, or has one in it."""
    return any(
        len(paragraph) >= COPIED_CHARS and paragraph in t
        or len(t) >= COPIED_CHARS and t in paragraph
        or SequenceMatcher(None, paragraph, t, autojunk=False).ratio()
        >= SAME_PARAGRAPH for t in theirs)


def posts_gone(row, posts):
    """*posts* of the introduction *row*, with somebody of the archive,
    are no longer public (``row.content`` still has them): they go from
    every copy. When they were its last ones, so does all that Loore wrote
    from them; paragraphs the user added to a copy stay. The caller
    commits."""
    from backend.utils.document_reference import compose, split
    from backend.utils.introduction_jobs import person_name

    def paragraphs(parts):
        return [p for p in _plain("\n\n".join(parts)).split("\n\n")
                if p.strip()]
    content = row.get_json("content")
    parts = [_post(p) for p in posts]
    all_gone = len(posts) == len(content["posts"])
    if all_gone:
        parts += _archive_parts(
            {k: content[k] for k in pipeline.TEXT_FIELDS}, content["guess"],
            person_name(row.person), row.person.handle)
    gone = paragraphs(parts)
    stay = paragraphs(_post(p) for p in content["posts"] if p not in posts)
    for item in copies_of([row.id]):
        if all_gone and item.edited_at is None:
            _replace(item, compose(None, AUTHOR, POSTS_GONE))
            continue
        title, author, body = split(item.get_content())
        kept = [p for p in body.split("\n\n") if p.strip() and p not in gone
                and (p in stay or item.edited_at is None
                     or not _is_one_of(p, gone))]
        if all_gone:
            title, kept = None, [POSTS_GONE] + kept
        _replace(item, compose(title, author, "\n\n".join(kept)))
