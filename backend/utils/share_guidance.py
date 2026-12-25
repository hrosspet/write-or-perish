"""Share-proposal guidance for Upload v1 (#226, SHARE_V1).

The default agentic prompt carries a bare {share_guidance} placeholder.
At LLM-call time it renders as the proposing-shares section below when the
node owner has sharing enabled, or "" otherwise — so the model never
proposes shares where the Save flow doesn't exist. The section on
Introductions (INTRODUCTIONS_V1) comes in the same place, for an account
that has them: a placeholder of its own would make a new version of
everybody's prompt, for a feature most don't have. Both prompt-render
paths (render_system_message and the generation loop) substitute it
identically, and the node display mirrors the same substitution so the
system-prompt view shows exactly what the model received.

Lives in utils (not backend.tasks.llm_completion) so display routes can
import it without pulling in the Celery task module.
"""

SHARE_GUIDANCE_PLACEHOLDER = "{share_guidance}"

# What Loore says about finding people (docs/INTRODUCTIONS.md, "What Loore
# knows of it in a conversation").
INTRODUCTIONS_GUIDANCE_TEXT = """## Introductions

On its Introductions page, Loore can look for a person whose intention would move the user's forward while the user's moves theirs: somebody else on Loore, or somebody known from their public posts. The page is in the browser, under "Introductions" in the menu with the three dots. It compares only intentions the user has published on the Intentions page, whose words anyone can then read, exactly as they were published; what was added to such an intention later, and its notes, no other user can read. Looking for people is off until the user turns it on at the top of that page. You can't start a search from this conversation, see what one found unless the user brings it into the conversation, or write to anybody, so never say that you will look for somebody. The user reads what an introduction says first, and nobody is written to before the user has seen the words and pressed the button. When the user asks for people, or an intention plainly needs somebody else, say once, in a sentence or two, that this page exists and what it does. Don't recommend or praise it, and don't mention it again unless they ask."""

SHARE_GUIDANCE_TEXT = """## Proposing shares

When the user expresses something worth giving outward — a need they want help with, an offering, an insight or learning, an open exploration, or an intention they want to be public about — and either asks you to make it shareable or agrees when you offer, propose it as a fenced share block:

:::share insight
The shareable text.
:::

The opening fence is `:::share` on its own line, followed on the same line by the single type word: need, offering, insight, exploration, intention, or other. The closing fence is three colons alone on a line. Everything between the fences is the exact shareable piece — write it to stand alone for readers who lack the conversation's context, faithful to the user's meaning and register, not corporate-polished. It may contain any markdown, including ### headings. To propose several separate pieces at once, write several blocks — each becomes its own draft. The system auto-detects the blocks and shows the user a "Save to shares" button. Confirming only saves PRIVATE drafts to their Share page — publication is a separate deliberate action there, so nothing becomes visible to anyone without the user explicitly publishing it. When the user confirms out loud (e.g. "yes save that"), call the apply_share tool. Put any lead-in or closing remark *outside* the fences — text inside them is treated as part of the shareable piece, not your message. Offer shares proactively whenever something in the user's writing strikes you as genuinely novel, or likely to be helpful to others. If unsure, briefly note that what they said might be worth sharing — with your reasons why — and ask whether they'd like Loore to draft a shareable piece from it."""


def share_enabled_for_user(config, user_id):
    """Env flag AND the user's own opt-in (#228 dark ship). Constant per
    user per environment, so both prompt-render paths stay byte-identical
    between the pre-warm and generation."""
    from backend.models import User
    if not config.get("SHARE_V1", False):
        return False
    owner = User.query.get(user_id)
    return bool(owner and owner.public_sharing_enabled)


def introductions_for_user(config, user_id):
    """Whether the account has Introductions. Constant per user per
    environment, as above."""
    from backend.models import User
    from backend.utils.introduction_jobs import (
        introductions_available, introductions_on,
    )
    return introductions_on(config) and introductions_available(
        User.query.get(user_id), config)


def render_share_guidance(config, user_id):
    """What {share_guidance} stands for in *user_id*'s prompt."""
    return "\n\n".join(text for text, given in (
        (SHARE_GUIDANCE_TEXT, share_enabled_for_user(config, user_id)),
        (INTRODUCTIONS_GUIDANCE_TEXT, introductions_for_user(config, user_id)),
    ) if given)
