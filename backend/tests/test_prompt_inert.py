"""make_inert (utils/placeholders): text written by someone other than a
prompt's owner (the first cohort's letters and question) is put into the
owner's prompt with every token the prompt layer acts on made inert,
nested and unbalanced forms included, and every character kept."""
import os
import re

from backend.utils import placeholders as ph
from backend.utils.external_guidance import EXTERNAL_GUIDANCE_PLACEHOLDER
from backend.utils.quotes import (
    EXT_QUOTE_PLACEHOLDER_PATTERN, QUOTE_PLACEHOLDER_PATTERN)
from backend.utils.share_guidance import SHARE_GUIDANCE_PLACEHOLDER

NESTED = [
    "{user_export?max_export_tokens=1&{}",
    "{user_export?max_export_tokens=1&{user_x}}",
    "{ca_tweets?days=1&{quote:3}}",
    "{USER_PROFILE} and { user_todo} and {quote_ext:9}",
]


def _expanded(text):
    """What the prompt layer's own patterns and plain placeholders make
    of *text*: secrets where anything was expanded."""
    values = {p: "SECRET-" + p for p in (
        "{user_profile}", "{user_todo}", "{user_memory}", "{user_recent}",
        SHARE_GUIDANCE_PLACEHOLDER, EXTERNAL_GUIDANCE_PLACEHOLDER)}
    return ph.fill_placeholders(text, values, patterns=(
        (ph.USER_EXPORT_PATTERN, lambda _m: "SECRET-EXPORT"),
        (ph.CA_TWEETS_PATTERN, lambda _m: "SECRET-TWEETS"),
    ))


def test_nested_and_unbalanced_tokens_find_nothing_after_make_inert():
    for raw in NESTED:
        inert = ph.make_inert(raw)
        assert not ph.USER_EXPORT_PATTERN.search(inert), raw
        assert not ph.CA_TWEETS_PATTERN.search(inert), raw
        assert not re.search(QUOTE_PLACEHOLDER_PATTERN, inert), raw
        assert not re.search(EXT_QUOTE_PLACEHOLDER_PATTERN, inert), raw
        assert "SECRET" not in _expanded(inert), raw
        # Every character as written; only invisible joiners added.
        assert inert.replace(ph.WORD_JOINER, "") == raw
    # Before, the same text would have been expanded.
    assert "SECRET-EXPORT" in _expanded(NESTED[1].replace("&{user_x}", ""))


def test_other_braces_stay_as_written():
    assert ph.make_inert("What does {home} mean to you now?") == (
        "What does {home} mean to you now?")
    assert ph.make_inert("") == "" and ph.make_inert(None) == ""


def test_every_token_the_prompt_layer_defines_starts_with_a_listed_name():
    """make_inert covers what the prompt layer expands: each placeholder
    constant of the reply task, the patterns and the quote and guidance
    tokens start with one of PROMPT_TOKEN_NAMES (read from the sources, so
    a new token that is not listed fails here)."""
    here = os.path.dirname(os.path.abspath(__file__))
    src = open(os.path.join(here, "..", "tasks", "llm_completion.py")).read()
    tokens = re.findall(r'^[A-Z_]+_PLACEHOLDER\s*=\s*"\{([^"]+)\}"', src,
                        re.MULTILINE)
    assert len(tokens) >= 9
    tokens += [ph.USER_EXPORT_PATTERN.pattern, ph.CA_TWEETS_PATTERN.pattern,
               QUOTE_PLACEHOLDER_PATTERN, EXT_QUOTE_PLACEHOLDER_PATTERN,
               SHARE_GUIDANCE_PLACEHOLDER, EXTERNAL_GUIDANCE_PLACEHOLDER]
    for token in tokens:
        name = token.lstrip("\\{")
        assert name.startswith(ph.PROMPT_TOKEN_NAMES), token
