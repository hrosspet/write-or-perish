"""The settings chosen for a draft in the writing form (A.245).

A draft keeps, besides its text, the privacy level and the AI usage the
person chose by hand in the form: ``Draft.privacy_level`` and
``Draft.ai_usage``, NULL for one not chosen. The form sends them with each
save (POST /drafts/) and takes them over when it is opened again (GET
/drafts/). What was not chosen follows the form's own start, as without a
draft: the entry's settings (an edit), the thread's (a reply), the
account's defaults (a new entry), as they are then.

GET answers what the form is to use, so the web, the iPhone and the Android
app need one rule: a value is taken over as if it had just been chosen in
the form, null leaves the form at its own start. A typed draft answers null
only for a setting that was never chosen: a form that stays open goes on
following the account's defaults where it was told null, so a choice is
answered also when it equals the start. It comes back as it was made, except
in these cases, where it comes back as the stricter of itself and the form's
own start:

- The entry, or the entry replied to, changed after the draft was begun:
  set to None or Private elsewhere, for one. Any change counts, and it is
  compared with the draft's creation, not with its last save: a form still
  open elsewhere goes on saving after the change.
- The entry replied to is gone for the person: deleted, or no longer shared
  with them.
- The account allows no AI (the AI usage only).
- Craft mode is off: the form of a new entry or a reply starts without
  pickers. It shows them for a draft that brings a setting.

A save that leaves a setting out may come from a form that never showed the
draft: its text then replaces another one. A choice more open than the form's
own start is forgotten with the text it was made for, a stricter one stays.

A recording's draft holds the settings the recording started with
(/streaming/init), chosen by hand or not, and what is chosen before its text
is in (/streaming/<id>/settings). It answers one only when it is stricter
than the form's own start, else null. Except Circles where the form starts at
Private: nothing begins at Circles there, so the person chose it, and the form
has to know. The device keeps the people for a place, and they may be those of
another draft. When the recording is finished on the Voice screen instead, its
AI usage counts there too (voice_turn_ai_usage).
"""
from backend.utils.circles import circles_enabled
from backend.utils.privacy import (
    account_allows_ai, can_user_access_node, chat_at_most, shown_ai_usage,
    shown_ai_usage_to, train_refused, validate_ai_usage,
    validate_privacy_level,
)

# The two settings with their values, the strictest first.
_STRICTEST_FIRST = {
    "privacy_level": ("private", "circles", "public"),
    "ai_usage": ("none", "chat", "train"),
}
_VALID = {"privacy_level": validate_privacy_level,
          "ai_usage": validate_ai_usage}


def chosen_settings(data):
    """``(settings, error)`` of a POST /drafts/ body: the settings it
    carries, to store with the draft. One left out is not in *settings*:
    the draft keeps what it has. Null clears it. *error*: the message for a
    value that is not valid."""
    settings = {}
    for field, valid in _VALID.items():
        if field not in data:
            continue
        value = data[field]
        if value is not None and not (isinstance(value, str) and valid(value)):
            return None, f"Invalid {field}: {value}"
        settings[field] = value
    return settings, None


def store_settings(draft, settings, user, node=None, parent=None):
    """Store *settings* (chosen_settings) with the text just saved to
    *draft*. *node*, *parent*: as for settings_for_form."""
    for field in _STRICTEST_FIRST:
        stored = getattr(draft, field)
        if field in settings:
            value = settings[field]
        elif (draft.session_id is None and stored is not None
              and _openness(field, stored)
              > _openness(field, _own_start(field, user, node, parent))):
            value = None
        else:
            continue
        # Also when the same one was chosen: it counts as chosen from now on
        # (voice_turn_ai_usage).
        if (field == "ai_usage" and draft.session_id is not None
                and draft.started_ai_usage is None):
            draft.started_ai_usage = stored
        setattr(draft, field, value)


def settings_for_form(draft, user, node=None, parent=None):
    """``{"privacy_level", "ai_usage"}`` for the form of *draft*, null where
    the form's own start stands (see above). *node*: the entry an edit draft
    belongs to. *parent*: the entry a reply's draft answers, None when it no
    longer exists."""
    settings = dict.fromkeys(_STRICTEST_FIRST)
    chosen = {field: getattr(draft, field)
              for field, order in _STRICTEST_FIRST.items()
              if getattr(draft, field) in order}
    if not chosen:
        return settings
    if parent is not None and not can_user_access_node(parent, user.id):
        parent = None
    entry = node or parent
    recorded = draft.session_id is not None
    stricter = (
        (node is None and not user.craft_mode)
        or (entry is None and draft.parent_id is not None)
        or (entry is not None and _changed_since(entry, draft.created_at)))
    for field, value in chosen.items():
        if field == "ai_usage" and node is not None and train_refused(node):
            value = chat_at_most(value)
        if (recorded or stricter
                or (field == "ai_usage" and not account_allows_ai(user))):
            start = _own_start(field, user, node, parent)
            for_people = (recorded and not stricter and value == "circles"
                          and start == "private" and circles_enabled(user))
            if (_openness(field, start) <= _openness(field, value)
                    and not for_people):
                value = None if recorded else start
        settings[field] = value
    return settings


def settings_without_place(draft, node=None, parent=None):
    """What *draft* keeps when its entry (*node*), or the entry it answers
    (*parent*), is deleted for good: a typed one goes on as a new entry's.
    A choice stays, but Public and Train, chosen for the place that is gone,
    are forgotten. Where nothing was chosen, the place's own setting stays
    when it is stricter than what a new entry starts with: the text was
    written under it. A new entry is Private or Public, never Circles. A
    recording's draft keeps both: without an AI usage it would count as None,
    and what is still to be transcribed never would be."""
    kept = {}
    for field, order in _STRICTEST_FIRST.items():
        value = getattr(draft, field)
        if draft.session_id is None:
            if value is None:
                value = _own_start(field, draft.user, node, parent)
                if _openness(field, value) >= _openness(
                        field, _own_start(field, draft.user, None, None)):
                    value = None
            if value == order[-1]:
                value = None
            elif value == "circles":
                value = "private"
        kept[field] = value
    return kept


def voice_turn_ai_usage(draft, ai_usage):
    """The AI usage of the entry that *draft*'s recording becomes when it is
    finished on the Voice screen. *ai_usage*: what a Voice turn takes there,
    its thread's or the account's. The recording has one of its own when it
    is a dictation that is continued there, or a Voice turn for whose text
    one was chosen in a writing form since: then the stricter of the two, and
    with None no model gets the text."""
    if draft.label == "Voice" and draft.started_ai_usage is None:
        return ai_usage
    return min(draft.ai_usage or "none", ai_usage,
               key=lambda value: _openness("ai_usage", value))


def _openness(field, value):
    order = _STRICTEST_FIRST[field]
    return order.index(value) if value in order else 0


def _changed_since(entry, moment):
    return bool(entry.updated_at and moment and entry.updated_at > moment)


def _own_start(field, user, node, parent):
    """What the form starts with when nothing was chosen, as the clients
    take it from the entry (an edit), GET /nodes/<parent> (a reply) or the
    account (a new entry)."""
    entry = node or parent
    if field == "privacy_level":
        if entry is not None:
            return entry.privacy_level or "private"
        # Circles as a default comes only from the API; a new entry then
        # starts Private.
        return "public" if user.default_privacy_level == "public" else "private"
    if node is not None:
        return shown_ai_usage(node) or "none"
    if parent is not None:
        return reply_start_ai_usage(parent, user)
    return user.default_ai_usage if account_allows_ai(user) else "none"


def reply_start_ai_usage(parent, user):
    """``reply_ai_usage`` as GET /nodes/<parent> answers it: the entry's
    own, but in the person's own Glean thread the one above the read
    (llm_nodes.reply_ai_usage)."""
    shown = shown_ai_usage_to(parent, user.id) or user.default_ai_usage
    if (parent.human_owner_id or parent.user_id) != user.id:
        return shown
    from backend.utils.llm_nodes import reply_ai_usage
    thread = reply_ai_usage(parent, user)
    return shown if thread == parent.ai_usage else thread
