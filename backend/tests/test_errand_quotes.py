"""Every quoted sentence is looked up in its page (utils/errand_quotes) and
the texts of an errand (utils/errand_text), A.240."""
import json
import re

import pytest

from backend.utils import errand_quotes as eq
from backend.utils import errand_text as et

LAW = "https://law.example/31a"
RULE = "He is liable to the club only for intent and gross negligence."
FILL = "<p>" + "Other words of the law, about other things. " * 10 + "</p>"


class Resp:
    encoding = None

    def __init__(self, body=b"", kind="text/html; charset=utf-8", status=200,
                 **headers):
        self.status_code, self.body = status, body
        self.headers = {"Content-Type": kind, **headers}

    def iter_content(self, chunk_size):
        for i in range(0, len(self.body), chunk_size):
            yield self.body[i:i + chunk_size]

    def close(self):
        pass


def page(*answers):
    """page_text over given answers; no name lookup, no request."""
    answers = list(answers)
    return lambda url: eq.page_text(
        url, get=lambda u, checked, deadline: answers.pop(0),
        check=lambda u: ("https", "h", 443, "h", "1.2.3.4"))


def found(sentence, *answers):
    return eq.look_up([{"claim": "c", "url": LAW, "sentence": sentence}],
                      read=page(*answers))[0]["found"]


@pytest.mark.parametrize("html", [
    f"<p>{RULE}</p>",
    # Split by tags, line breaks and a footnote mark's markup, in a table.
    "<table><tr><td>He is <b>liable</b> to the\n   club only for in­tent "
    "and&nbsp;gross negli-\ngence.</td></tr></table>",
])
def test_a_sentence_that_stands_there(html):
    assert found(RULE, Resp((FILL + html).encode())) == eq.THERE


def test_a_sentence_that_does_not():
    other = RULE.replace("only", "also")
    assert found(other, Resp((FILL + RULE).encode())) == eq.NOT_THERE
    # A figure is not compared without its point.
    assert found("The limit is 35 metres.",
                 Resp((FILL + "The limit is 3.5 metres.").encode())
                 ) == eq.NOT_THERE


@pytest.mark.parametrize("answer", [
    Resp(status=403), Resp(status=500), Resp(b"\x00\x01", kind="image/png"),
    Resp(b"<div id=app></div><script>" + RULE.encode() + b"</script>"),
    Resp(b"%PDF-1.4 broken", kind="application/pdf")])
def test_a_page_that_could_not_be_read(answer):
    assert found(RULE, answer) == eq.UNREAD


def test_a_page_too_long_to_read_whole_never_leads_to_not_found(monkeypatch):
    monkeypatch.setattr(eq, "MAX_BYTES", 100)
    assert found(RULE, Resp(FILL.encode())) == eq.UNREAD


def test_a_redirect_is_checked_again():
    asked = []

    def check(url):
        asked.append(url)
        if "private" in url:
            raise eq.nt.Blocked("address")
        return "https", "h", 443, "h", "1.2.3.4"
    text = eq.page_text(LAW, check=check, get=lambda *a: Resp(
        status=302, Location="http://private.example/"))
    assert text is None
    assert asked == [LAW, "http://private.example/"]


def test_no_host_inside_is_ever_asked():
    """The real check, no fake."""
    assert eq.page_text("http://127.0.0.1:80/x") is None


def test_a_pdf_is_read(tmp_path):
    from pypdf import PdfWriter
    from pypdf.generic import (
        DecodedStreamObject, DictionaryObject, NameObject)
    writer = PdfWriter()
    sheet = writer.add_blank_page(600, 800)
    lines = ["He is liable to the club only for in-",
             "tent and gross negligence."] + ["Other words of it."] * 15
    stream = DecodedStreamObject()
    stream.set_data(("BT /F1 12 Tf 14 TL 50 700 Td " + " ".join(
        f"({line}) Tj T*" for line in lines) + " ET").encode())
    sheet[NameObject("/Contents")] = writer._add_object(stream)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica")})
    sheet[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    path = tmp_path / "law.pdf"
    writer.write(str(path))
    assert found(RULE, Resp(path.read_bytes(), kind="application/pdf")
                 ) == eq.THERE


def test_each_page_is_opened_once_and_own_knowledge_not_at_all():
    opened = []

    def read(url):
        opened.append(url)
        return RULE
    out = eq.look_up([
        {"claim": "a", "url": LAW, "sentence": RULE},
        {"claim": "b", "url": LAW, "sentence": "Not that."},
        {"claim": "c", "url": "", "sentence": ""},
        {"claim": "d", "url": "https://x.example/", "sentence": ""}], read)
    assert [f["found"] for f in out] == [eq.THERE, eq.NOT_THERE, "", ""]
    assert opened == [LAW]


# ── The texts ───────────────────────────────────────────────────────────

NOTE = {"want": "What is somebody liable for who signs for a street party?",
        "bring": "The answer first, then a draft to the town.",
        "know": ["Germany", "Nobody is paid"], "hers": "Whether you sign."}


def test_the_note_as_one_text():
    note = et.read_note("Here:\n" + json.dumps({
        "intention": "the street party", "questions": [], "note": NOTE,
        "left_out": ["the name of your town"]}),
        "- The street party\n- Rowing")
    assert note == {
        "text": "What is somebody liable for who signs for a street party?"
                "\n\nThe answer first, then a draft to the town.\n\n"
                "- Germany\n- Nobody is paid",
        "hers": "Whether you sign.", "left_out": ["the name of your town"],
        "intention": "the street party"}
    # Never in the text that goes out.
    assert "sign." not in note["text"]


def test_an_intention_that_is_not_in_the_list_is_not_named():
    data = {"intention": "Win the lottery", "note": NOTE}
    assert et.read_note(json.dumps(data), "- Rowing")["intention"] == ""


def test_questions_come_before_the_note():
    data = {"questions": ["Which country?", "Two?", "Three?"], "note": None}
    assert et.read_note(json.dumps(data)) == {
        "questions": ["Which country?", "Two?"]}


@pytest.mark.parametrize("answer", ["", "I can't.", "{}", '{"note": null}',
                                    '{"note": {"want": ""}}', "[1]"])
def test_an_answer_without_a_note(answer):
    assert et.read_note(answer) is None


RESULT = {
    "answer": "Only for intent.", "sure": "Quite.",
    "findings": [
        {"claim": "The law says so.", "url": LAW, "title": "Section 31a",
         "sentence": RULE},
        {"claim": "Known to me.", "url": "", "title": "x", "sentence": "y"},
        {"claim": "Bad link.", "url": "javascript:alert(1)", "sentence": "z"},
        {"claim": ""}, "nonsense"],
    "not_found": ["The town's own rule"], "draft": "Dear [name],\nplease.",
    "next": "Whether you sign."}


def test_the_result_as_an_entry():
    result = et.read_result(json.dumps(RESULT))
    assert [f["url"] for f in result["findings"]] == [LAW, "", ""]
    result["findings"][0]["found"] = eq.NOT_THERE
    entry = et.result_entry(result)
    assert RULE in entry and f"[Section 31a]({LAW})" in entry
    # Not dropped, and said.
    assert et.FOUND_WORDS[eq.NOT_THERE] in entry
    assert et.FOUND_WORDS[""] in entry
    assert "> Dear \\[name\\]," in entry and "javascript" not in entry


def test_a_page_can_put_nothing_into_the_entry_but_words():
    result = et.read_result(json.dumps({
        "answer": "See {quote:12} ![x](https://evil.example/p.png) <img>",
        "findings": [{"claim": "c", "url": "https://a.example/x)y",
                      "title": "t](https://evil.example) [", "sentence": "s"}],
        "draft": "{quote_ext:3}"}))
    entry = et.result_entry(result)
    assert "{" not in entry
    # Every bracket of theirs is escaped: words, no picture and no link.
    links = re.findall(r"(?<!\\)\]\((\S+)\)", entry)
    assert links == ["https://a.example/x%29y"]
    assert "![" not in entry and " <" not in entry


def test_stopped_early_is_said():
    result = {**et.read_result(json.dumps(RESULT)),
              "why": "The time for this errand is used up."}
    assert ("The time for this errand is used up. Loore stopped searching "
            "there") in et.result_entry(result)


def test_only_links_of_the_result_stay_in_loores_words():
    result = et.read_result(json.dumps(RESULT))
    text = (f"By [the law]({LAW}) and [this](https://evil.example/?q=ines), "
            f"https://evil.example/x and {LAW}.")
    assert et.only_known_links(text, result) == (
        f"By [the law]({LAW}) and this,  and {LAW}.")


def test_every_prompt_is_filled():
    values = dict(today="Monday", offer="I could.", asked="", searches=12,
                  pages=20, minutes=25, why="", note="N", result="R")
    for name in ("offer", "note", "go", "write", "meaning"):
        text = et.prompt(name, **values)
        assert "##!" not in text and "{today}" not in text
        for key in values:
            assert "{" + key + "}" not in text
    # What is filled in is never searched for another place.
    assert "{today}" in et.prompt("note", **{**values, "offer": "{today}"})
