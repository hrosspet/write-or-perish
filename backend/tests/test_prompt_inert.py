"""make_inert (utils/placeholders): text written by someone other than a
prompt's owner (the first letters' question for a private reflection) is put into the
owner's prompt with every token the prompt layer acts on made inert,
nested and unbalanced forms included, and every character kept.

The quote and guidance tokens are read from their modules' sources, not
imported: importing them would load Celery before other test modules
put their stand-ins in place."""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
NESTED = [
    "{user_export?max_export_tokens=1&{}",
    "{user_export?max_export_tokens=1&{user_x}}",
    "{ca_tweets?days=1&{quote:3}}",
    "{USER_PROFILE} and { user_todo} and {quote_ext:9}",
]


def _source(*parts):
    return open(os.path.join(HERE, "..", *parts)).read()


def _quote_patterns():
    src = _source("utils", "quotes.py")
    return [re.search(r"^QUOTE_PLACEHOLDER_PATTERN = r'([^']+)'", src, re.M).group(1),
            re.search(r"^EXT_QUOTE_PLACEHOLDER_PATTERN = r'([^']+)'", src, re.M).group(1)]


def _guidance_tokens():
    out = []
    for name in ("share_guidance.py", "external_guidance.py",
                 "recent_entries.py"):
        out += re.findall(r'^[A-Z_]+_PLACEHOLDER\s*=\s*"(\{[^"]+\})"',
                          _source("utils", name), re.M)
    return out


def _expanded(text):
    """What the prompt layer's patterns and plain placeholders make of
    *text*: secrets where anything was expanded."""
    from backend.utils import placeholders as ph
    values = {p: "SECRET-" + p for p in (
        ["{user_profile}", "{user_todo}", "{user_memory}", "{user_recent}"]
        + _guidance_tokens())}
    return ph.fill_placeholders(text, values, patterns=(
        (ph.USER_EXPORT_PATTERN, lambda _m: "SECRET-EXPORT"),
        (ph.CA_TWEETS_PATTERN, lambda _m: "SECRET-TWEETS"),
    ) + tuple((re.compile(p), lambda _m: "SECRET-QUOTE")
              for p in _quote_patterns()))


def test_nested_and_unbalanced_tokens_find_nothing_after_make_inert():
    from backend.utils import placeholders as ph
    for raw in NESTED:
        inert = ph.make_inert(raw)
        assert not ph.USER_EXPORT_PATTERN.search(inert), raw
        assert not ph.CA_TWEETS_PATTERN.search(inert), raw
        for pattern in _quote_patterns():
            assert not re.search(pattern, inert), raw
        assert "SECRET" not in _expanded(inert), raw
        # Every character as written; only invisible joiners added.
        assert inert.replace(ph.WORD_JOINER, "") == raw
    # Without it, the same kind of text would have been expanded.
    assert "SECRET-EXPORT" in _expanded("{user_export?max_export_tokens=1}")


def test_other_braces_stay_as_written():
    from backend.utils import placeholders as ph
    assert ph.make_inert("What does {home} mean to you now?") == (
        "What does {home} mean to you now?")
    assert ph.make_inert("") == "" and ph.make_inert(None) == ""


def test_every_token_the_prompt_layer_defines_starts_with_a_listed_name():
    """make_inert covers what the prompt layer expands: each placeholder
    constant of the reply task, the patterns and the quote and guidance
    tokens start with one of PROMPT_TOKEN_NAMES (read from the sources, so
    a new token that is not listed fails here)."""
    from backend.utils import placeholders as ph
    tokens = re.findall(r'^[A-Z_]+_PLACEHOLDER\s*=\s*"\{([^"]+)\}"',
                        _source("tasks", "llm_completion.py"), re.M)
    assert len(tokens) >= 9
    tokens += [ph.USER_EXPORT_PATTERN.pattern, ph.CA_TWEETS_PATTERN.pattern]
    tokens += _quote_patterns() + _guidance_tokens()
    assert len(_guidance_tokens()) == 4
    for token in tokens:
        name = token.lstrip("\\{")
        assert name.startswith(ph.PROMPT_TOKEN_NAMES), token
