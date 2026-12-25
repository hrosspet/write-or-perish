"""The session prompt says who can read the user's things (A.241).

What the sentences claim is enforced elsewhere (artifact, todo and profile
routes answer their owner only; publishing a share makes a new public node
of the share's text; test_private_reply_under_own_public_entry has the
reply levels). Here: the prompt Voice and Text use still states the facts
a person could be hurt by getting wrong, whatever its wording.
"""
import re

from backend.models import User
from backend.utils.prompts import PROMPT_DEFAULTS, load_default_prompt


def _paragraph(key):
    found = [p for p in load_default_prompt(key).split("\n\n")
             if p.startswith("Who can read")]
    assert len(found) == 1
    return found[0].lower()


def _sentence(text, *words):
    """One sentence that has every one of *words*."""
    return any(all(w in s for w in words) for s in re.split(r"[.;:]", text))


def test_session_prompt_states_who_can_read_what():
    assert PROMPT_DEFAULTS["voice"]["file"] == PROMPT_DEFAULTS["textmode"]["file"]
    text = _paragraph("textmode")
    for thing in ("memory", "scratchpad", "intentions", "ai preferences",
                  "todo", "profile", "private entries"):
        assert thing in text
    # Never "only you": whoever runs Loore holds the keys (privacy page).
    assert "by the user only" not in text
    assert _sentence(text, "run loore", "decrypt")
    # Public without a per-entry choice.
    assert _sentence(text, "public entry", "is public")
    assert _sentence(text, "default", "private unless")
    # A share never changes its source, which may be public already.
    assert _sentence(text, "share", "changes nothing")
    assert "never the entry" not in text
    # Loore is not given an entry's level, so it must not guess one.
    assert _sentence(text, "can't see")


def test_the_default_the_prompt_names_is_the_columns():
    assert User.__table__.c.default_privacy_level.default.arg == "private"
