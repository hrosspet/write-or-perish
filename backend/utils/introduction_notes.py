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
left out, the text goes (``forget``).
"""
from backend.extensions import db
from backend.models import (
    SOURCE_INTRODUCTION, ExternalItem, ExternalItemEmbedding,
)
from backend.utils import intention_matching as matching
from backend.utils import introductions as pipeline

AUTHOR = "Loore"
FORGOTTEN = ("The person this introduction was about is no longer here, so "
             "its text is deleted.")
# The first line: who is speaking to whom, and where it stands. Loore
# reads it as well as the person.
_STANDS = {
    "new": "Loore found somebody you could meet. You haven't decided yet, "
           "and they don't know about it.",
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


def _body(row, data, theirs):
    from backend.utils.introduction_jobs import text_parts
    now = matching.Now([row])
    person = data["person"]
    name = person["name"] or f"@{person['handle']}"
    parts = [_STANDS["archive" if person["kind"] == "archive"
                     else data["state"]]]
    parts += text_parts({k: data[k] for k in pipeline.TEXT_FIELDS}, name)
    if person["kind"] == "archive":
        parts.append(f"{name} (@{person['handle']} on X) seems to be trying "
                     f"to do this; it is a guess from public posts: "
                     f"{data['guess']}")
        parts += [f"A post of {p['date']}: “{p['text']}”"
                  for p in data["posts"]]
    else:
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
    # What other people wrote is text here, never a marker that would be
    # filled in with something of the reader's.
    return "\n\n".join(parts).replace("{", "(").replace("}", ")")


def attach(user, introduction_id):
    """The reference for the entry *user* is about to save: {"id"}. The
    text as the page shows it now; one the user edited stays theirs.
    Commits."""
    from backend.models import Introduction
    from backend.utils import introduction_requests as requests
    from backend.utils import introduction_jobs as jobs
    from backend.utils.document_reference import compose
    from backend.utils.hidden_rows import reclaim_external_items
    found = requests.one(user, introduction_id)
    theirs = "theirs" in found
    data = found["theirs"] if theirs else found["yours"]
    if not data.get("person"):
        raise jobs.IntroductionError(jobs.GONE, 409, "gone")
    row = db.session.get(Introduction, introduction_id)
    text = compose(data["title"], AUTHOR, _body(row, data, theirs))
    key = {"user_id": user.id, "source": SOURCE_INTRODUCTION,
           "external_id": str(introduction_id)}
    reclaim_external_items(user.id, [key["external_id"]],
                           sources=[SOURCE_INTRODUCTION])
    # Two presses at once must not make two: the account's lock.
    jobs.lock_accounts([user.id])
    item = ExternalItem.query.filter_by(**key).first()
    if item is None:
        item = ExternalItem(**key, public_source=False)
        db.session.add(item)
    if item.content is None or item.edited_at is None:
        item.set_content(text)
    db.session.commit()
    return {"id": item.id}


def forget(introduction_ids):
    """Delete the text from every copy of these introductions. The entry
    that quotes one stays, and shows that it is gone. The caller
    commits."""
    from backend.utils.audio_storage import clear_tts_artifacts
    from backend.utils.document_reference import compose
    from backend.utils.hidden_rows import including_hidden_rows
    if not introduction_ids:
        return
    with including_hidden_rows():
        items = ExternalItem.query.filter(
            ExternalItem.source == SOURCE_INTRODUCTION,
            ExternalItem.external_id.in_(
                [str(i) for i in introduction_ids])).all()
    for item in items:
        item.set_content(compose(None, AUTHOR, FORGOTTEN))
        clear_tts_artifacts(item)
        ExternalItemEmbedding.query.filter_by(item_id=item.id).delete()
