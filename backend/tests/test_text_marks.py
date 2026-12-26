"""The preview of a shared entry is plain text (utils/text_marks), by the
rule of the cards on the web (Bubble.test.js) and the iPhone."""
import pytest

from backend.utils.text_marks import without_marks


@pytest.mark.parametrize("text,plain", [
    ("One line.\n\n## What @ana read\n\n**Somebody who** left",
     "One line.\n\nWhat @ana read\n\nSomebody who left"),
    ("> **Saturday**\n>\n> Today", "Saturday\n\nToday"),
    ("Cut off in **the midd...", "Cut off in the midd..."),
    ("## Part\n```\n# a\n```\n## Next **one**, `**b**` **c**",
     "Part\n```\n# a\n```\nNext one, `**b**` c"),
    ("**run `npm i` first**", "run `npm i` first"),
    ("A lone ` and\n## a part", "A lone ` and\na part"),
    (None, ""),
])
def test_marks_go(text, plain):
    assert without_marks(text) == plain


@pytest.mark.parametrize("text", [
    "#tag 2 ** 3 = 8, 5 > 3, - a point",
    "First\n#tag of a later line",
    "```sh\n# install it\nnpm i\n```",
    "Do this:\n\n```\n# cut off\n> by the **end** of",
    "~~~\n**a**\n~~~",
    "Call `f(*a, **kw)` and `**x**`",
    "Cut off in `f(*a, **kw",
    "    # four spaces are code",
    "> ```\n> # in a quote\n> ```",
])
def test_the_rest_stays(text):
    assert without_marks(text) == text


def test_the_preview_of_a_shared_entry():
    from backend.routes.circles import _title_and_preview
    assert _title_and_preview(
        "# Leaving in **March**\n\n## Why\n#home is far\n`f(**kw)`") == (
        "Leaving in March", "Why #home is far `f(**kw)`")
    assert _title_and_preview("") == ("", "")
    assert _title_and_preview(None) == ("", "")
