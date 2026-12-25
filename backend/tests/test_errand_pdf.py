"""A PDF is read by Loore and not by the provider's opener (A.240,
utils/errand_pdf): which addresses, how much of it, what the model is told
when it can't be read, and how the conversation goes on."""
import json

import pytest

from backend.models import Node
from backend.tests.errand_world import (  # noqa: F401
    ENOUGH, LAW, MEANING, RESULT, ROUND, RULE, _db, app, ines, offer, pages,
    play, real_app, row, says, text_of, workers)
from backend.tests.test_errand_run import away
from backend.utils import errand_pdf, errand_quotes, errands
from backend.utils import errand_text as et
from backend.utils import web_requests as wr

PDF = "https://town.example/hall/rules.pdf"
FOUND = [("say", "The town's own rules"),
         ("search", "town hall rules", [(PDF, "Rules of the hall")])]


@pytest.fixture
def pdfs(monkeypatch):
    """The PDFs of the web: {address: (text, "") or (None, why)}."""
    known, asked = {PDF: ("The hall is free.\n\n" + RULE, "")}, []

    def text(url):
        asked.append(url)
        return known.get(url, (None, "unread"))
    monkeypatch.setattr(errand_quotes, "pdf_text", text)
    known["asked"] = asked
    return known


def results_in(request):
    """What a request answers the model's calls with."""
    last = request["body"]["messages"][-1]
    assert last["role"] == "user"
    assert {b["type"] for b in last["content"]} == {"tool_result"}
    return [b["content"][0]["text"] for b in last["content"]]


def test_loore_reads_the_pdf_and_the_search_goes_on(
        ines, offer, workers, pages, pdfs, play):  # noqa: F811
    result = {**RESULT, "findings": [
        {**RESULT["findings"][0], "url": PDF, "title": "Rules"}]}
    fake = play(FOUND + [("say", "The rules themselves"), ("pdf", PDF)],
                ENOUGH, says(result), says(MEANING))
    pages[PDF] = "The hall is free. " + RULE
    errand = away(ines, offer, workers)
    workers.run()
    errand = row(errand)
    assert errand.state == "back" and pdfs["asked"] == [PDF]
    first, second = (r["body"] for r in fake.requests[:2])
    # The call goes back as it came, with its answer behind it and nothing
    # else, and the tools never change.
    assert second["messages"][-2]["content"][-1] == {
        "type": "tool_use", "id": "toolu_4", "name": "read_pdf",
        "input": {"url": PDF}}
    assert second["messages"][-1]["content"][0]["tool_use_id"] == "toolu_4"
    assert results_in(fake.requests[1]) == [pdfs[PDF][0]]
    assert first["tools"] == second["tools"]
    assert [t["name"] for t in first["tools"]] == [
        "web_search", "web_fetch", "read_pdf"]
    # A page like every other on the way there.
    assert (errand.searches, errand.pages) == (2, 2)
    step = errand.read("trail")[1]
    assert (step["kind"], step["line"], step["url"]) == (
        "page", "The rules themselves", PDF)
    said = _db.session.get(Node, errand.result_node_id).get_content()
    assert f"[Rules]({PDF})" in said and "stands there" in said


def test_a_search_beside_it_runs_with_the_answer(
        ines, offer, workers, pages, pdfs, play):  # noqa: F811
    fake = play(FOUND + [("loose", LAW), ("pdf", PDF)], ENOUGH, says(RESULT),
                says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert row(errand).state == "back"
    kept = fake.requests[1]["body"]["messages"][-2]["content"]
    assert [b["type"] for b in kept[-2:]] == ["server_tool_use", "tool_use"]


def test_only_what_the_web_named_is_opened(
        ines, offer, workers, pages, pdfs, play):  # noqa: F811
    linked = "https://law.example/files/act.pdf"
    fake = play(
        [("page", LAW, "31a", "See [the act](/files/act.pdf)."),
         ("pdf", "https://elsewhere.example/a.pdf"), ("pdf", PDF),
         ("pdf", linked)], ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    # Neither a result nor on a page: not asked for at all, and no page.
    assert pdfs["asked"] == [linked]
    trail = row(errand).read("trail")
    assert [s["url"] for s in trail if s["kind"] == "page"] == [
        LAW, linked, LAW]
    assert row(errand).pages == 3
    first, second, third = results_in(fake.requests[1])
    assert first == second == errand_pdf._NOT_KNOWN
    assert third == errand_pdf._UNREAD


def test_a_long_one_comes_in_parts(
        app, ines, offer, workers, pages, pdfs, play,  # noqa: F811
        monkeypatch):
    monkeypatch.setitem(app.config, "ERRAND_PAGE_TOKENS", 1000)
    pdfs[PDF] = ("\n\n".join(f"Section {n}. " + "word " * 100
                             for n in range(1, 13)), "")
    fake = play(FOUND + [("pdf", PDF)], [("pdf", PDF, 2), ("pdf", PDF, 9)],
                ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    one, = results_in(fake.requests[1])
    two, none = results_in(fake.requests[2])
    assert one.startswith("[Part 1 of 3; parts 2 and 3 haven't been read.]")
    assert one.endswith("[Part 1 of 3 ends here; parts 2 and 3 haven't been "
                        "read.]") and len(one) < 3150
    assert "Section 1." in one and "Section 6." not in one
    assert two.startswith("[Part 2 of 3; part 3 hasn't been read.]")
    assert "Section 6." in two
    assert none == "This PDF has only 3 parts."
    # Every part is a page of the errand's; it is loaded once.
    assert row(errand).pages == 4 and len(pdfs["asked"]) == 1
    # The trail names the part behind the address, and the download too.
    trail = errands.view(row(errand))["trail"]
    host = et.host(PDF)
    assert [s["host"] for s in trail if s["url"] == PDF] == [
        f"{host}, part 1 of 3", f"{host}, part 2 of 3", host]
    assert {key for s in trail for key in s} == {
        "kind", "line", "words", "url", "host"}
    assert f"{PDF}, part 2 of 3" in "".join(
        errands.iter_export_part(ines))


@pytest.mark.parametrize("parts, told", [
    ((1,), "parts 2 and 3 haven't been read"), ((1, 2), "part 3 hasn't been"),
    ((1, 2, 3), "")])
def test_the_second_reading_knows_what_was_read_in_part(
        app, ines, offer, workers, pages, pdfs, play,  # noqa: F811
        monkeypatch, parts, told):
    for name, value in (("ERRAND_PAGE_TOKENS", 1000),
                        ("ERRAND_READ_AGAIN", True)):
        monkeypatch.setitem(app.config, name, value)
    pdfs[PDF] = ("\n\n".join(f"Section {n}. " + "word " * 100
                             for n in range(1, 13)), "")
    fake = play(FOUND + [("pdf", PDF, n) for n in parts], ENOUGH,
                says(RESULT), says({"objections": []}), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert row(errand).state == "back"
    last = results_in(fake.requests[1])[-1]
    asked = fake.requests[3]["body"]["messages"][-1]["content"][0]["text"]
    if told:
        assert f"{et.host(PDF)} ({told}" in asked and PDF not in asked
    else:
        assert asked == et.prompt("reread")
        assert last.startswith("[Part 3 of 3.]")


def test_the_parts_that_were_not_read():
    def step(url, part, parts):
        return {"kind": "page", "url": url, "part": part, "parts": parts}
    assert errand_pdf.unread([
        step("a", 3, 4), {"kind": "page", "url": "b"}, step("c", 1, 2),
        step("c", 2, 2), step("d", 1, 5)]) == {
            "a": "parts 1, 2 and 4 haven't been read",
            "d": "parts 2, 3, 4 and 5 haven't been read"}
    assert errand_pdf.in_part([]) == ""


@pytest.mark.parametrize("given", [None, 5, [PDF], "x", {"url": 5}, {}])
def test_a_call_in_another_form(given):
    call = errand_pdf.asked({"id": "1", "input": given})
    assert call["part"] == 1 and isinstance(call["url"], str)


def test_an_address_in_the_note_is_read(
        ines, offer, workers, pages, pdfs, play):  # noqa: F811
    fake = play([("pdf", PDF)], ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers, f"What do the rules say? {PDF}")
    workers.run()
    assert results_in(fake.requests[1]) == [pdfs[PDF][0]]
    assert row(errand).read("trail")[0]["url"] == PDF


def test_a_space_around_the_address(
        ines, offer, workers, pages, pdfs, play):  # noqa: F811
    """One address, cleaned once: what is opened stands in the trail and is
    counted."""
    fake = play(FOUND + [("pdf", f" {PDF}\n")], ENOUGH, says(RESULT),
                says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert results_in(fake.requests[1]) == [pdfs[PDF][0]]
    assert pdfs["asked"] == [PDF] and row(errand).pages == 2
    assert row(errand).read("trail")[1]["url"] == PDF


def test_one_pdf_too_many_is_not_opened(
        app, ines, offer, workers, pages, pdfs, play,  # noqa: F811
        monkeypatch):
    monkeypatch.setitem(app.config, "ERRAND_MAX_PAGES", 1)
    fake = play(FOUND + [("pdf", PDF), ("pdf", PDF, 2)], says(RESULT),
                says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    # The answers stand before what the model is told to do now.
    told = fake.requests[1]["body"]["messages"]
    assert errand_pdf._TOO_MANY in json.dumps(told)
    assert pdfs["asked"] == [PDF] and row(errand).pages == 1
    assert row(errand).state == "back"


def test_asking_in_vain_again_and_again_ends(
        ines, offer, workers, pages, pdfs, play):  # noqa: F811
    made_up = [("pdf", "https://elsewhere.example/a.pdf")]
    play(*[made_up] * 4, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert row(errand).state == "back" and not pdfs["asked"]
    assert row(errand).requests == 5 and row(errand).pages == 0


@pytest.mark.parametrize("usd, may", [(3, True), (0.5, False)])
def test_a_scanned_one_says_that_it_has_no_text(
        app, ines, offer, workers, pages, pdfs, play,  # noqa: F811
        monkeypatch, usd, may):
    monkeypatch.setitem(app.config, "ERRAND_MAX_USD", usd)
    monkeypatch.setattr("backend.tasks.errands.A_ROUND", 0)
    pdfs[PDF] = (None, "scanned")
    fake = play(FOUND + [("pdf", PDF)], ENOUGH, says(RESULT), says(MEANING))
    away(ines, offer, workers)
    workers.run()
    told, = results_in(fake.requests[1])
    assert told.startswith("This PDF is scanned")
    # The provider's own opener shows the pictures; that is dear.
    assert ("web_fetch" in told) is may


def test_reading_pdfs_uses_up_no_steps_but_pages(
        app, ines, offer, workers, pages, pdfs, play,  # noqa: F811
        monkeypatch):
    monkeypatch.setitem(app.config, "ERRAND_MAX_REQUESTS", 1)
    fake = play(FOUND + [("pdf", PDF)], *[[("pdf", PDF)]] * 12,
                says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    errand = row(errand)
    # The thirteenth page is one too many: it isn't opened and isn't one,
    # and what there is gets written up.
    assert (errand.state, errand.pages) == ("back", 12)
    assert len(pdfs["asked"]) == 12
    write = fake.requests[-2]["body"]
    assert "used up. Stop searching" in write["messages"][-1][
        "content"][0]["text"]
    ids = [b["id"] for m in write["messages"] for b in m["content"]
           if b["type"] == "tool_use"]
    answered = [b["tool_use_id"] for m in write["messages"]
                for b in m["content"] if b["type"] == "tool_result"]
    assert ids == answered and len(ids) == 13


def test_out_of_time_with_a_pdf_just_read(
        app, ines, offer, workers, pages, pdfs, play,  # noqa: F811
        monkeypatch):
    fake = play(FOUND + [("loose", LAW), ("pdf", PDF)], says(RESULT),
                says(MEANING))
    errand = away(ines, offer, workers)
    workers.step()
    monkeypatch.setitem(app.config, "ERRAND_MAX_MINUTES", 0.00001)
    workers.run()
    assert row(errand).state == "back"
    messages = fake.requests[1]["body"]["messages"]
    # The text it has read stays; the search that never ran doesn't.
    assert messages[-2]["content"][0]["type"] == "tool_result"
    assert "server_tool_use" not in [b["type"]
                                     for b in messages[-3]["content"][-2:]]
    assert messages[-1]["content"][0]["text"].startswith("The time")


def test_openai_has_no_such_tool(
        ines, offer, workers, pages, pdfs, play):  # noqa: F811
    offer.llm_model = ines.preferred_model = "gpt-6.3-astra"
    _db.session.commit()
    fake = play(ROUND + says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert row(errand).state == "back"
    assert "read_pdf" not in text_of(fake.requests[0])
    assert fake.requests[0]["body"]["tools"] == [{"type": "web_search"}]


def test_what_a_pdf_costs_when_the_provider_opens_it(app):  # noqa: F811
    assert wr.new_tokens_cost("claude-opus-5.6", 100_000) == 500_000


class Response:
    status_code, encoding = 200, None

    def __init__(self, body, kind):
        self.body, self.headers = body, {"Content-Type": kind}

    def iter_content(self, chunk_size):
        yield self.body

    def close(self):
        pass


@pytest.mark.parametrize("body, kind, why", [
    (b"<p>Hello</p>", "text/html", "no_pdf"),
    (b"%PDF-1.4 broken", "application/pdf", "unread")])
def test_what_is_no_pdf_that_can_be_read(body, kind, why):
    assert errand_quotes.pdf_text(
        PDF, get=lambda *a: Response(body, kind),
        check=lambda url: url) == (None, why)


def test_a_pdf_without_text_is_a_scanned_one(tmp_path):
    from pypdf import PdfWriter
    empty = PdfWriter()
    empty.add_blank_page(300, 300)
    path = tmp_path / "scan.pdf"
    empty.write(path)
    assert errand_quotes.pdf_text(
        PDF, get=lambda *a: Response(path.read_bytes(), "application/pdf"),
        check=lambda url: url) == (None, "scanned")


def test_the_parts_are_the_whole_text():
    text = "\n\n".join(f"{n} " + "abc " * (n * 7 % 90) for n in range(200))
    parts = errand_pdf._parts(text, 1000)
    assert all(len(p) <= 1000 for p in parts) and len(parts) > 5
    assert "".join("".join(parts).split()) == "".join(text.split())
    assert errand_pdf._parts("x" * 2500, 1000) == [
        "x" * 1000, "x" * 1000, "x" * 500]
