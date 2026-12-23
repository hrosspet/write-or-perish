"""The session prompt says who can read the user's things (A.241).

What the sentences claim is enforced elsewhere (artifact, todo and profile
routes answer their owner only; publishing a share makes a new public node
of the share's text). Here: the claim is in the prompt Voice and Text use.
"""
from backend.utils.prompts import PROMPT_DEFAULTS, load_default_prompt


def test_session_prompt_says_who_can_read_what():
    for key in ("voice", "textmode"):
        text = load_default_prompt(key)
        assert "can be read by the user only, and by you." in text
        assert "intentions" in text.split("Who can read what:")[1].split("\n")[0]
        assert "never the entry it came from." in text
    assert PROMPT_DEFAULTS["voice"]["file"] == PROMPT_DEFAULTS["textmode"]["file"]
