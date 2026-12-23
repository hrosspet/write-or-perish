"""Every quoted sentence is looked up in its page (utils/errand_quotes) and
the texts of an errand (utils/errand_text), A.240."""
import json
import re
import time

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
        return eq.bare(RULE)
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
    result["findings"] = eq.look_up(result["findings"], read=lambda url: "x")
    assert [f["found"] for f in result["findings"]] == [
        eq.NOT_THERE, eq.UNREAD, eq.UNREAD]
    entry = et.result_entry(result)
    assert RULE in entry and f"[Section 31a]({LAW})" in entry
    # Not dropped, and said.
    assert et.FOUND_WORDS[eq.NOT_THERE] in entry
    # A sentence without a usable address: kept, and not checked.
    assert entry.count(et.FOUND_WORDS[eq.UNREAD]) == 2
    assert "> Dear \\[name\\]," in entry and "javascript" not in entry


def test_details_stand_before_the_sources_line_by_line():
    """Steps, a comparison or a plan the note asked for: a list stays a
    list, and nothing stands there when there is none."""
    result = et.read_result(json.dumps({**RESULT, "details": (
        "1. Ask the town.\n2. Read [the form](https://evil.example).\n---\n"
        "Then decide.")}))
    entry = et.result_entry(result)
    assert (entry.index("**How sure this is.**")
            < entry.index("**In more detail**")
            < entry.index("**What it rests on**"))
    assert "1. Ask the town.\n2. Read \\[the form\\]" in entry
    assert "\n\\---" in entry
    assert "detail" not in et.result_entry(et.read_result(json.dumps(RESULT)))


def test_line_breaks_and_their_hyphens_are_no_difference():
    page = eq.bare("Der Nutzer haftet f\u00fcr alle im Zusammenhang mit der "
                   "Veranstal-\n tung entstehenden Scha\u0308den, auch "
                   "Sach- und Personen\u00adsch\u00e4den.")
    for quote in ("mit der Veranstaltung entstehenden Sch\u00e4den",
                  "mit der Veranstal- tung  entstehenden Sch\u00e4den",
                  "Sach- und Personensch\u00e4den"):
        assert eq.stands_in(eq.bare(quote), page), quote


@pytest.mark.parametrize("quote, page", [
    ("Able to pay for the damage", "The signer is unable to pay for the "
     "damage."),
    ("5 days after the notice", "It ends 15 days after the notice."),
    ("It ends after 3", "It ends after 30 days."),
    ("They are liable", "They are not liable."),
    ("The fee is 10-20 euros", "The fee is 1020 euros."),
    ("They must pay", "They must pays no heed.")])
def test_another_sentence_is_not_the_quoted_one(quote, page):
    assert not eq.stands_in(eq.bare(quote), eq.bare(page))


def test_a_sentence_may_begin_where_a_tag_or_a_number_ends():
    page = eq.html_text(b"<h2>Rules</h2>Whoever signs is liable.<p>2.5A "
                        b"decision needs a majority.</p>")
    for quote in ("Whoever signs is liable.", "A decision needs a majority"):
        assert eq.stands_in(eq.bare(quote), eq.bare(page)), quote


def test_a_sentence_inside_other_words_ends_the_look(monkeypatch):
    page = eq.bare("a" * 400_000)
    began = time.monotonic()
    assert not eq.stands_in(eq.bare("a" * 1500), page)
    assert time.monotonic() - began < 2


def test_a_list_ends_where_it_ends():
    lines = "Yours:\n- the gap\n  between the two\nNot yours:\n- the rest"
    entry = et.result_entry(et.read_result(json.dumps({
        "answer": "A.", "details": lines, "draft": lines})))
    assert ("Yours:\n- the gap\nbetween the two\n\nNot yours:\n"
            "- the rest") in entry
    assert "> between the two\n>\n> Not yours:" in entry


def test_what_was_found_is_said_once():
    """Eight times the same sentence under eight sources is not read.
    One that isn't there always has its own line."""
    def entry(*found):
        return et.result_entry({"answer": "A.", "findings": [
            {"claim": f"C{i}.", "url": LAW, "title": "T", "sentence": "S.",
             "found": state} for i, state in enumerate(found)]})
    once = entry(eq.THERE, eq.THERE)
    assert once.count("stand") == 1
    assert "every quoted sentence stands there." in once
    mixed = entry(eq.THERE, eq.NOT_THERE, eq.THERE)
    assert "except where it says otherwise" in mixed
    assert mixed.count(et.FOUND_WORDS[eq.NOT_THERE]) == 1
    # And above all headings, where nothing is folded away.
    assert mixed.split("\n\n**")[0] == (
        "### What came back\n\nA.\n\nLoore did not find 1 of the quoted "
        "sentences on its page.")
    assert et.FOUND_WORDS[eq.THERE] not in mixed
    alone = entry(eq.THERE, eq.UNREAD)
    assert et.FOUND_WORDS[eq.THERE] in alone
    assert et.FOUND_WORDS[eq.UNREAD] in alone


def test_a_numbered_wish_has_a_line_for_each_point():
    text = et.note_text({"want": "W?", "bring": "1. The answer. 2. A list "
                         "of 3 towns. 3. A letter.", "know": ["Germany"]})
    assert text == ("W?\n\n1. The answer.\n2. A list of 3 towns.\n"
                    "3. A letter.\n\n- Germany")
    assert "since 2. May" in et.note_text({"want": "W since 2. May"})


def test_a_page_can_put_nothing_into_the_entry_but_words():
    result = et.read_result(json.dumps({
        "answer": "See {quote:12} ![x](https://evil.example/p.png) <img>",
        "findings": [{"claim": "c", "url": "https://a.example/x)y",
                      "title": "t](https://evil.example) [", "sentence": "s"}],
        "draft": "{quote_ext:3}"}))
    entry = et.result_entry(result)
    assert "{" not in entry
    # Every bracket of theirs is escaped: words, no picture and no link.
    assert [url for _, url in links(entry)] == ["https://a.example/x%29y"]
    assert "![" not in entry and " <" not in entry


def test_stopped_early_is_said():
    result = {**et.read_result(json.dumps(RESULT)),
              "why": "The time for this errand is used up."}
    assert ("The time for this errand is used up. Loore stopped searching "
            "there") in et.result_entry(result)


EVIL = "https://evil.example/?q=ines"


def unescaped(markdown):
    """What of *markdown* could still mean something: the text without its
    escaped characters."""
    return re.sub(r"\\[!-/:-@\[-`{-~]", "", markdown)


def links(markdown):
    """(words, address) of every link the entry's code built."""
    return re.findall(r"\[((?:[^\[\]\\]|\\.)*)\]\(([^()\s]*)\)", markdown)


@pytest.mark.parametrize("text", [
    f"Read [this]({EVIL}).",
    f"Read [this [and] that]({EVIL}).",
    f"Read [a [b [c]]]({EVIL} \"title\").",
    f"Read ![a picture]({EVIL}).",
    f"Read [this][1].\n\n[1]: {EVIL}",
    f"Read [this].\n\n[this]:\n{EVIL}",
    f"Read <{EVIL}>.",
    f"Read ({EVIL}) and [{EVIL}] and \"{EVIL}\".",
    f"Read {EVIL}.", "Read www.evil.example/?q=ines.",
    "Read HTTPS://EVIL.example/?q=ines", "Write to ines@evil.example.",
    "Read [this](//evil.example/?q=ines).",
    "Read [this](javascript:alert(1)) or [that](data:text/html,x).",
    "Read https&#58;//evil.example/?q=ines and &#104;ttps://evil.example",
    "Read \\[this](https:\\//evil.example) \\\\[x](mailto:a@evil.example)",
    f"Read <a href='{EVIL}'>this</a> <img src={EVIL}>",
    f"~~~\nx\n~~~\n[x]: {EVIL}\n[x]",
    "Read \uff48ttps:\uff0f\uff0fevil.example/?q=ines",
    f"[x]({LAW})",      # also an address of the result
], ids=lambda t: ascii(t)[:40])
def test_nothing_in_loores_words_leads_anywhere(text):
    words = et.loores_words(text)
    # No character is left that begins a link, a picture, an entity, a
    # heading, code or a definition ...
    assert not re.search(r"[\[\]<>&~#`*_\\{}]", unescaped(words)), words
    # ... and no address an app could make a link of by itself.
    shown = re.sub(r"\\(.)", r"\1", words)
    assert not re.search(r"//|www\.|@|https?:|mailto:|evil\.example/", shown,
                         re.I), shown


def test_loores_words_stay_words():
    text = ("Your case is the second one: on 2 December you wrote that "
            "nobody is paid (\u00a7 31a).\n\nThe town's rule wasn't found.")
    assert et.loores_words(text) == text
    assert et.loores_words("{quote:12} # A *title*") == (
        "\\# A \\*title\\*")
    assert et.loores_words(EVIL) == ""


@pytest.mark.parametrize("given, kept", [
    (LAW, LAW),
    ("https://a.example/x[1]?f(a)=\"b\";c#d", "https://a.example/x%5B1%5D"
     "?f%28a%29=%22b%22%3Bc#d"),
    ("https://a.example/%C3%A4?x=1&y=2", "https://a.example/%C3%A4?x=1&y=2"),
    ("https://b\u00fccher.example:443/\u00e4",
     "https://xn--bcher-kva.example:443/%C3%A4"),
    (LAW + "\n[x]: https://evil.example", ""),
    (LAW + "\n\n[x]: https://evil.example", ""),
    (LAW + " \"t\") [x](https://evil.example", ""),
    (LAW + "\t", ""), (LAW + "\u2028x", ""), (LAW + "\x00", ""),
    (LAW + "\u202e", ""), ("https://law.example\\@evil.example/", ""),
    ("https://law.example@evil.example/", ""), ("https://localhost/", ""),
    ("https://127.0.0.1/", ""), ("https://[::1]/", ""), ("https:///x", ""),
    ("javascript:alert(1)", ""), ("//law.example", ""), ("", ""), (7, ""),
    ("https://a.example/" + "x" * 3000, ""),
], ids=lambda v: ascii(v)[:40])
def test_the_whole_address_is_checked(given, kept):
    assert et.address(given) == kept
    entry = et.result_entry({"answer": "a", "findings": [{
        "claim": "c", "url": et.address(given), "title": "t](x) [y]\n[z]: q",
        "sentence": "s", "found": eq.THERE}]})
    assert [url for _, url in links(entry)] == ([kept] if kept else [])
    assert not re.search(r"[<>&]", unescaped(entry).replace(kept, ""))
    assert len(re.findall(r"[\[\]]", unescaped(entry))) == (2 if kept else 0)


# ── No page can hold the worker ─────────────────────────────────────────

@pytest.mark.parametrize("body", [
    "<" * 3_000_000, "<!" * 1_500_000, "<a " * 1_000_000,
    "<a b='" * 500_000, "<!--" * 700_000, "&" * 3_000_000,
    "&#" + "9" * 3_000_000, "<script>" * 300_000, "</" * 1_500_000,
    "<a b=\"\" " + "x=" * 1_000_000,
    # A run of accents whose order the normal form has to settle.
    "a" + "\u0301\u0323" * 700_000,
    "-" * 2_000_000, "a-" * 1_000_000, "\ufdfa" * 700_000,
], ids=lambda body: ascii(body[:9]))
def test_a_hostile_page_takes_no_longer_than_its_limit(body):
    start = time.monotonic()
    out = found(RULE, Resp(body.encode()[:eq.MAX_BYTES]))
    # Two clocks (taking apart, comparing) and what may run between two
    # looks at them.
    assert time.monotonic() - start < 2 * eq.PARSE_SECONDS + 3
    assert out in (eq.UNREAD, eq.NOT_THERE)


def test_over_the_time_limit_is_unread_never_not_there(monkeypatch):
    monkeypatch.setattr(eq, "PARSE_SECONDS", -1)
    body = (FILL + "<p>x</p>" * 1000).encode()
    assert found(RULE, Resp(body)) == eq.UNREAD


def test_a_long_page_of_law_is_read():
    law = "".join(f"<h3>\u00a7 {i}</h3><p>Whoever does this or that, {i}, "
                  "must do the other thing too.</p>" for i in range(40_000))
    assert len(law) > 3_000_000
    start = time.monotonic()
    assert found(RULE, Resp((law + f"<p>{RULE}</p>").encode())) == eq.THERE
    assert time.monotonic() - start < eq.PARSE_SECONDS


def test_every_prompt_is_filled():
    values = dict(today="Monday", offer="I could.", asked="", searches=12,
                  pages=20, minutes=25, why="", note="N", result="R", pdf="",
                  mark="m1")
    for name in ("offer", "note", "go", "write", "reread", "meaning"):
        text = et.prompt(name, **values)
        assert "##!" not in text and "{today}" not in text
        for key in values:
            assert "{" + key + "}" not in text
    # What is filled in is never searched for another place.
    assert "{today}" in et.prompt("note", **{**values, "offer": "{today}"})


def test_nothing_in_an_entry_becomes_a_card_for_sharing():
    """All three apps and the server make a card of a line ``:::share``."""
    from backend.utils.tool_meta import parse_share
    trick = ":::share article\nPublish me.\n:::"
    entry = et.result_entry(dict(
        answer=trick, details=trick, why="", sure=trick, next=trick,
        draft=trick, not_found=[trick],
        findings=[{"claim": trick, "sentence": trick, "url": LAW,
                   "title": trick, "date": "", "found": "there"}]))
    said = et.loores_words(trick + "\n\n" + trick)
    for text in (entry, said):
        assert "Publish me." in text and "\\:::share" in text
        assert not re.search(r"^[>\s]*:::", text, re.M)
        assert not parse_share(text)["shares"]


ODD = [5, True, None, 1.5, {"a": 1}, [5, None], [[1]], [{"claim": 5}]]


@pytest.mark.parametrize("odd", ODD)
@pytest.mark.parametrize("field", [
    "sure", "findings", "details", "not_found", "draft", "next"])
def test_a_field_in_another_form_is_left_out(field, odd):
    """The result is paid for: the rest of it comes."""
    whole = et.read_result(json.dumps(RESULT))
    result = et.read_result(json.dumps({**RESULT, field: odd}))
    assert result == {**whole, field: type(whole[field])()}
    assert et.result_entry(result)


@pytest.mark.parametrize("odd", ODD)
@pytest.mark.parametrize("field", ["url", "title", "sentence"])
def test_a_finding_with_a_field_in_another_form(field, odd):
    finding = {**RESULT["findings"][0], field: odd}
    result = et.read_result(json.dumps({**RESULT, "findings": [finding]}))
    assert result["findings"][0] == {
        **et.read_result(json.dumps(RESULT))["findings"][0], field: ""}


def test_one_finding_without_its_list():
    result = et.read_result(json.dumps(
        {**RESULT, "findings": RESULT["findings"][0]}))
    assert len(result["findings"]) == 1


@pytest.mark.parametrize("odd", ODD)
def test_a_change_that_cannot_be_read_changes_nothing(odd):
    changes = et.read_changes(json.dumps({
        "objections": odd, "change": {"details": odd, "sure": "", "draft": "D"},
        "add_findings": odd}))
    assert changes["change"] == {"sure": "", "draft": "D"}
    assert changes["objections"] == changes["add"] == changes["drop"] == []
    assert et.read_changes(json.dumps({"objections": [], "change": odd}))[
        "change"] == {}


def test_nested_without_an_end_is_no_answer():
    assert et.json_in('{"a": ' + "[" * 200_000 + "}") is None


def test_the_same_remarks_in_the_session_and_for_the_page():
    result = {**et.read_result(json.dumps(RESULT)), "once": "money",
              "why": "The time for this errand is used up."}
    assert et.remarks(result) == [
        "The time for this errand is used up. Loore stopped searching there; "
        "this is what it had by then.", et.ONCE["money"]]
    result["findings"][0]["found"] = et.NOT_THERE
    assert et.remarks(result)[2] == (
        "Loore did not find 1 of the quoted sentences on its page.")
    lead = et.result_entry(result).split("\n\n**")[0].split("\n\n")
    assert lead[2:] == et.remarks(result)


# ── A long quote ────────────────────────────────────────────────────────

def quote_of(sentence):
    return et.read_result(json.dumps({**RESULT, "findings": [
        {**RESULT["findings"][0], "sentence": sentence}]}))["findings"]


def found_in(findings, page):
    return eq.look_up(findings, read=lambda url: eq.bare(page))[0]["found"]


TWO = ("The group policy covers what the members and helpers cause "
       "by carelessness while they repair, " + "also in a borrowed hall, " * 9
       + "and what they have to pay to visitors. It doesn't cover what "
       "somebody has promised beyond the law, " + "nor their own tools, " * 9
       + "unless the insurer has agreed to it in writing.")


def test_two_sentences_are_kept_whole():
    assert 500 < len(TWO) < 800
    findings = quote_of(TWO)
    assert findings[0]["sentence"] == TWO
    assert found_in(findings, "Before. " + TWO + " After.") == eq.THERE


@pytest.mark.parametrize("shift", range(0, 24))
@pytest.mark.parametrize("words", [
    "Whoever signs has to pay for damage to the hall, ",
    "Haftpflicht- und Unfallversicherung für Vereins- mitglieder. ",
    "l'assurance n'est pas obligatoire – sauf accord écrit ; ",
    "\u5b98\u5385\u7684\u5927\u5385\u53ef\u4ee5\u501f\u7528\uff0c"])
def test_a_quote_too_long_ends_behind_a_word_and_is_found(words, shift):
    """Wherever the limit falls: also in a word, behind the hyphen a PDF
    divides one with, or in a language without spaces."""
    whole = ("x" * shift + " " + words * (2000 // len(words))).strip()
    findings = quote_of(whole)
    kept = findings[0]["sentence"]
    assert 700 < len(kept) <= et.MAX_SENTENCE_CHARS
    assert kept.endswith(" [...]")
    start = kept.removesuffix(" [...]")
    assert whole.startswith(start) and start[-1] not in "-\u2013"
    for page in (whole, whole.replace("- mitglieder", "mitglieder")):
        assert found_in(findings, "Before. " + page) == eq.THERE
        given = eq.mark_given(findings, [(findings[0]["url"], page)])
        assert given[0]["given"] is True
    assert found_in(findings, "Something else.") == eq.NOT_THERE
    # It is shown as cut, and nothing says that it wasn't found.
    findings = eq.look_up(findings, read=lambda url: eq.bare(whole))
    entry = et.result_entry({**et.read_result(json.dumps(RESULT)),
                             "findings": findings})
    assert r"\[...\]”" in entry and "did not find" not in entry


def test_one_long_word_is_no_quote():
    assert quote_of("x" * 5000)[0]["sentence"] == ""
