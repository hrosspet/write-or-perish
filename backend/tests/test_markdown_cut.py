"""Cutting a Markdown text in two (utils/markdown_cut): both halves are
proper Markdown of their own, and no word is lost or stands twice."""
import random
import re

import mistune
import pytest

from backend.utils.live_call_text import HEARD_LINE, with_heard_line
from backend.utils.markdown_cut import cut_markdown, cut_place

_parse = mistune.create_markdown(
    renderer=None, plugins=["strikethrough", "table", "task_lists"])


def _shown(text):
    """The characters a reader sees, without spaces: what Markdown leaves
    of the text (a mark that is no Markdown would stand here)."""
    out = []

    def walk(token):
        if isinstance(token, list):
            for one in token:
                walk(one)
            return
        if token.get("type") == "image":
            out.append("(image)")
            return
        out.append(token.get("raw", ""))
        walk(token.get("children", []))
    walk(_parse(text))
    return re.sub(r"\s+", "", "".join(out))


def _kinds(text):
    found = set()

    def walk(token):
        if isinstance(token, list):
            for one in token:
                walk(one)
            return
        found.add(token["type"])
        walk(token.get("children", []))
    walk(_parse(text))
    return found


# (text with ‖ where the person spoke, what was said, the rest)
CASES = {
    "between two sentences": (
        "It was late.‖ You went home.", "It was late.", "You went home."),
    "inside a word the nearer border": (
        "It was lat‖e. You went.", "It was late.", "You went."),
    "early in a word, before it": (
        "It was l‖ate then.", "It was", "late then."),
    "between two paragraphs": (
        "One.‖\n\nTwo.", "One.", "Two."),
    "emphasis": (
        "What is it *about ‖this morning*, then?",
        "What is it *about*", "*this morning*, then?"),
    "emphasis in strong text": (
        "He said **that the *old ‖bridge* was gone** too.",
        "He said **that the *old***", "***bridge* was gone** too."),
    "a link": (
        "Read [the whole ‖story](https://a.b/c) now.",
        "Read [the whole](https://a.b/c)", "[story](https://a.b/c) now."),
    "a link's address: the words count": (
        "Read [the story](https://a.b‖/c) now.",
        "Read [the story](https://a.b/c)", "now."),
    "a code span stays whole": (
        "Use `a code span‖ here` now.", "Use `a code span here`", "now."),
    "a bulleted list": (
        "- one two\n- three ‖four\n- five",
        "- one two\n- three", "four\n\n- five"),
    "a numbered list goes on counting": (
        "1. one two\n2. three ‖four\n3. five",
        "1. one two\n2. three", "four\n\n3. five"),
    "between two items": (
        "1. one\n2. two‖\n3. three", "1. one\n2. two", "3. three"),
    "a quotation": (
        "> I was ‖there\n> then", "> I was", "> there\n> then"),
    "a quotation over two lines": (
        "> I was there\n> and the *fear ‖went* away",
        "> I was there\n> and the *fear*", "> *went* away"),
    "a heading": (
        "## A long ‖title\n\nText.", "## A long", "## title\n\nText."),
    "what would look like a list is none": (
        "It was ‖- so to say - late.", "It was", "\\- so to say - late."),
    "a year at the beginning of the rest": (
        "That was in ‖2024. It rained.",
        "That was in", "2024\\. It rained."),
}


@pytest.mark.parametrize("name", CASES)
def test_where_it_cuts(name):
    marked, said, rest = CASES[name]
    at = marked.index("‖")
    assert cut_markdown(marked.replace("‖", ""), at) == (said, rest)


def test_nothing_said_and_everything_said():
    text = "Perhaps it was *late*. You went home."
    assert cut_markdown(text, 0) == ("", text)
    assert cut_markdown(text, 2) == ("", text)  # two letters: no word yet
    assert cut_markdown(text, len(text)) == (text, "")
    assert cut_markdown(text, 9999) == (text, "")
    assert cut_markdown(text, len(text) - 1) == (text, "")  # its full stop
    assert cut_markdown("", 3) == ("", "") == cut_markdown(None, 0)


TEXTS = {
    "paragraphs": (
        "You keep coming back to the bakery. What is it *about this "
        "morning*, and **why now** of all times?\n\nIt may be nothing."),
    "marks in marks": (
        "He said **that the *old bridge* was gone** and ***nobody else knew "
        "it at all***, did he? A ~~wrong and long~~ word."),
    "links": (
        "Read [the *whole long* story of the bridge](https://a.b/c_d_(e) "
        "\"A title\") before you go. And ![a picture](x.png) too, see [this "
        "one there][ref].\n\n[ref]: https://x.y\n"),
    "a list in a list": (
        "Three things:\n\n1. The shop and its keys\n2. The letter that you "
        "never sent\n   because it was late\n   - to your father, or\n   - "
        "to your brother and his wife\n3. The river at night\n\nWhich one?"),
    "bullets": (
        "- one two three\n- four **five six seven** eight\n    - nine ten\n"
        "    - twelve thirteen\n- fourteen fifteen\n\nEnd of it."),
    "a quotation": (
        "You wrote:\n\n> I was at the old bridge\n> and the fear *of leaving "
        "went away* there\n>\n> - so much\n> - and more of it\n\nWhat else?"),
    "code": (
        "Use `a code span here` now.\n\n```\nsome code here\nand more\n"
        "```\n\nThen go on with it."),
    "a table": (
        "Look:\n\n| a one | b two |\n|---|---|\n| c three | d four |\n"
        "| e five | f six |\n\nDone with that."),
    "headings": (
        "# A long title here\n\nSome text.\n\n## Another one there\nand "
        "text below it"),
    "marks that are none": (
        "It was in the year of 2024. That was good - and then + more # of "
        "it > there, 3 * 4 * 5, snake_case_word."),
    "tasks": "- [ ] buy the milk today\n- [x] call the old friend back\n",
    "Japanese": "昨日は橋のそばを歩きました。雨のあとで、とても静かでした。",
    "Czech": "Šel jsi po *starém mostě* a **najednou ti došlo**, že už "
             "se nebojíš. Co bylo jinak?",
    "quoted entries": "You wrote {quote:12} then. And {quote_ext:3} later.",
}


@pytest.mark.parametrize("name", TEXTS)
def test_no_word_is_lost_or_doubled_wherever_it_is_cut(name):
    text = TEXTS[name]
    for at in range(len(text) + 1):
        said, rest = cut_markdown(text, at)
        assert _shown(said) + _shown(rest) == _shown(text), (at, said, rest)
        # Both halves are Markdown of the same kinds, not marks in a text.
        assert (_kinds(said) | _kinds(rest)) - {"paragraph", "block_text"} \
            <= _kinds(text) | {"blank_line"}, (at, said, rest)


def _words(text):
    """Its letters and digits in their order, without a link's definition
    (it stands in both halves)."""
    text = re.sub(r"(?m)^\[ref\]: .*$", "", text)
    return re.sub(r"[\W_]+", "", text)


@pytest.mark.parametrize("name", TEXTS)
def test_the_model_reads_every_word_and_the_same_place(name):
    """with_heard_line: the text as it is, the line where people see it."""
    text = TEXTS[name]
    for at in range(len(text) + 1):
        place = cut_place(text, at)
        said, rest = cut_markdown(text, at)
        assert bool(said) == bool(place)
        assert bool(rest) == bool(text[place:].strip())
        if said and rest:
            assert _shown(said) == _shown(cut_markdown(text, place)[0])
            if "](" not in text and not re.search(r"\d\.", text):
                # (An address and an item's number stand in both halves.)
                assert _words(said) == _words(text[:place]), at
                assert _words(rest) == _words(text[place:]), at
        read = with_heard_line(text, at)
        if rest:
            assert read.count(HEARD_LINE) == 1
            assert "".join(read.replace(HEARD_LINE, "").split()) \
                == "".join(text.split()), at


def _document(rnd):
    words = ("bread river letter old, bridge (maybe) you? it's kept — night – "
             "and: so! quiet; {quote:12} “no,” 50% #tag snake_case").split()

    def some():
        return " ".join(rnd.choice(words) for _ in range(rnd.randint(1, 6)))

    def line():
        kinds = ["{}", "{}", "{}", "*{}*", "**{}**", "[{}](https://x.y/z)"]
        return " ".join("river " + rnd.choice(kinds).format(some() + " night")
                        for _ in range(rnd.randint(1, 4)))

    def block():
        kind = rnd.choice(["text", "text", "bullets", "numbers", "quote"])
        lines = [line() for _ in range(rnd.randint(1, 4))]
        if kind == "bullets":
            return "\n".join("- " + one for one in lines)
        if kind == "numbers":
            return "\n".join(f"{i}. {one}" for i, one in enumerate(lines, 1))
        if kind == "quote":
            return "\n".join("> " + one for one in lines)
        return "\n".join(lines)
    return "\n\n".join(block() for _ in range(rnd.randint(1, 4)))


def test_answers_as_a_model_writes_them():
    rnd = random.Random(1071)
    for _ in range(120):
        text = _document(rnd)
        for at in rnd.sample(range(len(text)), 12):
            said, rest = cut_markdown(text, at)
            assert _shown(said) + _shown(rest) == _shown(text), (at, text)


@pytest.mark.parametrize("piece", [
    "*a ", "a*b*", "[", "[a](", "`", "- ", ">", "**a *b ~~c _d ", "![", "\\"])
def test_a_text_full_of_marks_takes_no_time(piece):
    import time
    text = "word " + piece * (20000 // len(piece)) + " word"
    started = time.monotonic()
    said, rest = cut_markdown(text, len(text) // 2)
    assert time.monotonic() - started < 2
    assert said or rest
