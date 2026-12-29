"""Azure Speech as the engine that makes speech (A.238): TTS_ENGINE=azure.

utils/azure_speech.py and tasks/tts.AzureSpeechEngine against a small
server on 127.0.0.1 (FakeAzure) that behaves as the requests of the
listening tests (2026-12-14, 2026-12-29) and Microsoft's documentation say:
it reads the SSML as XML, refuses what is none, and sends sound in pieces,
as long as the text needs. No request leaves this machine, and THE ENGINE
HAS NEVER SPOKEN WITH THE REAL SERVICE: what is proven here is what Loore
does.

Covered: what a request carries; that no text can become markup; the
language given, and by what; one voice for a reply; standard and HD voices
and their prices; the name; what is billed; which errors are tried once
more, which wait and which fail at once; the checks of the sound; the ten
minutes; None and a deletion before every request, the spending limit at a
job's start only; a live call; the whole job.
"""
import itertools
import logging
import re
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock
from xml.etree import ElementTree

import httpx
import pytest

from backend.tests.growth import grows_evenly
from backend.tests.test_speech_engine_switch import (  # noqa: F401
    Config, _db, _node, _rows, _settings, alice, app, tts, RealAudioSegment)
from backend.tests.test_speech_parts import (
    Clock, _hostile_lines, _set, sound)
from backend.utils import azure_speech as az
from backend.utils import text_language

VOICE = "de-DE-SeraphinaMultilingualNeural"
HD = "en-US-Nova:DragonHDLatestNeural"
ANTONIN = "cs-CZ-AntoninNeural"
EN = "The river was louder than the gauge said, and you wrote that down."
CS = "Řeka byla hlasitější, než tvrdil vodočet, a ty sis to zapsala."
SK = "Rieka bola hlasnejšia, než tvrdil vodočet, a ty si si to zapísala."
JA = "川は水位計が示すよりも大きな音を立てていて、あなたはそれを書き留めた。"
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None,
                                  reason="encoding needs ffmpeg")
SYNTHESIS = "{http://www.w3.org/2001/10/synthesis}"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


class Request:
    """One request as the server read it."""

    def __init__(self, path, headers, body):
        self.path, self.headers, self.body = path, headers, body
        self.speak = ElementTree.fromstring(body)
        (self.voice,) = self.speak
        # [(language, its words)], and the one language of a text in one.
        # The service reads one sentence in one language: in a text with
        # two, each <lang> is alone in an <s>.
        self.passages = []
        sentences = self.voice.findall(SYNTHESIS + "s")
        assert len(sentences) in (0, len(self.voice))
        assert len(sentences) != 1
        for sentence in sentences or [self.voice] * len(self.voice):
            (element,) = sentence
            assert element.tag == SYNTHESIS + "lang"
            assert not list(element) and not element.tail
            assert not self.voice.text and re.search(r"\w", element.text)
            assert not sentences or element.text == element.text.strip()
            assert not (sentence is not self.voice and sentence.tail)
            self.passages.append((element.get(XML_LANG), element.text))
        langs = [lang for lang, _again in itertools.groupby(
            lang for lang, _text in self.passages)]
        self.lang = langs[0] if len(langs) == 1 else langs or None
        self.text = " ".join(self.voice.itertext())

    @property
    def billed(self):
        """Counted as the documentation says, from the body as it came."""
        inner = re.search(r"<voice [^>]*>(.*)</voice>",
                          self.body.decode("utf-8"), re.DOTALL).group(1)
        return sum(2 if "\u4e00" <= c <= "\u9fff" else 1 for c in inner)


class FakeAzure:
    """Answers each request with the next of *answers*: seconds or bytes of
    sound, a status, "broken" (the connection ends in the middle) or None
    (sound as long as the text needs). The last answer repeats. *then*()
    runs while the first request is answered."""

    def __init__(self, *answers, then=None):
        self.answers = list(answers) or [None]
        self.requests, self.opened, self.then = [], 0, then
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_HEAD(self):
                fake.opened += 1
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                fake.answer(self, body)

            def log_message(self, *args):
                pass

        class Server(ThreadingHTTPServer):
            def handle_error(self, *args):
                """The engine hung up, as it should."""

        self.server = Server(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,),
                         daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def _refuse(self, http, status):
        # What it says can quote the request.
        words = b"Private words from the request: the river was louder"
        http.send_response(status)
        http.send_header("Content-Length", str(len(words)))
        http.end_headers()
        http.wfile.write(words)

    def answer(self, http, body):
        headers = http.headers
        if headers["Content-Type"] != "application/ssml+xml":
            return self._refuse(http, 415)
        try:
            request = Request(http.path, dict(headers), body)
        except ElementTree.ParseError:
            return self._refuse(http, 400)
        self.requests.append(request)
        if self.then and len(self.requests) == 1:
            self.then()
        answer = (self.answers.pop(0) if len(self.answers) > 1
                  else self.answers[0])
        if isinstance(answer, int):
            return self._refuse(http, answer)
        if answer is None:
            answer = az.expected_seconds(request.text)
        pcm = (sound(answer) if isinstance(answer, float) else
               sound(2.0) if answer == "broken" else answer)
        http.send_response(200)
        http.send_header("Content-Type", "audio/basic")
        http.send_header("Transfer-Encoding", "chunked")
        http.end_headers()
        try:
            for i in range(0, len(pcm), 32_000):
                part = pcm[i:i + 32_000]
                http.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
                if answer == "broken":
                    http.close_connection = True
                    return None
            http.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            http.close_connection = True


@pytest.fixture
def azure():
    servers = []

    def make(*answers, **kw):
        servers.append(FakeAzure(*answers, **kw))
        return servers[-1]
    yield make
    for server in servers:
        server.close()


@pytest.fixture
def speaker():
    made = []

    def make(server, voice=VOICE, **kw):
        clock = Clock()
        kw.setdefault("clock", clock)
        kw.setdefault("sleep", clock.sleep)
        s = az.Speaker("key-1", "germanywestcentral", voice,
                       **({"base_url": server.url} if server else {}), **kw)
        s.test_clock = clock
        made.append(s)
        return s
    yield make
    for s in made:
        s.close()


@pytest.fixture
def switched_on(app, monkeypatch):  # noqa: F811
    """The app with this engine, its requests led to *server*."""
    def on(server, **config):
        app.config.update(TTS_ENGINE="azure", AZURE_SPEECH_KEY="key-1",
                          OPENAI_API_KEY=None, **config)
        real = httpx.Client
        monkeypatch.setattr(az.httpx, "Client", lambda **kw: real(
            **{**kw, "base_url": server.url}))
        monkeypatch.setattr(az, "BUSY_WAITS", (0.0, 0.0))
    return on


# ── What is sent ────────────────────────────────────────────────────────

def test_a_request_carries_the_text_its_language_and_the_voice_only(
        azure, speaker):
    server = azure()
    reading = speaker(server).speak(CS)
    (request,) = server.requests
    assert request.path == "/cognitiveservices/v1"
    assert request.headers["Ocp-Apim-Subscription-Key"] == "key-1"
    assert request.headers["X-Microsoft-OutputFormat"] == (
        "raw-24khz-16bit-mono-pcm")
    assert request.headers["User-Agent"] == "Loore"
    assert (request.voice.get("name"), request.lang, request.text) == (
        VOICE, "cs-CZ", CS)
    # Nothing else in it, and only what HTTP itself needs around it.
    assert set(h.lower() for h in request.headers) == {
        "host", "accept", "accept-encoding", "connection", "user-agent",
        "ocp-apim-subscription-key", "content-type", "content-length",
        "x-microsoft-outputformat"}
    assert reading.seconds == pytest.approx(az.expected_seconds(CS) + 0.5,
                                            abs=0.1)


def test_the_address_is_the_regions():
    s = az.Speaker("key-1", "germanywestcentral", VOICE)
    assert str(s._http.base_url).rstrip("/") == (
        "https://germanywestcentral.tts.speech.microsoft.com")
    s.close()


ANYTHING = {
    "a voice": "I wrote <voice name='x'>hello</voice> in the page about it.",
    "the end of the body": "It said ]]></lang></voice></speak> and I laughed.",
    "a comment": "What does <!-- this --> do in the page about the river?",
    "a processing instruction": "Then <?xml version='1.0'?> was in the text.",
    "an entity": "The &lt;break/&gt; and &#x26; and &undefined; were there.",
    "a file": "<!DOCTYPE a [<!ENTITY b SYSTEM 'file:///etc/passwd'>]> and "
              "&b; was what they had in the book.",
    "quotes": "He said \"it's fine\" and 'that is that', and it was not.",
    "control characters": "The river\x00 was\x1b[31m loud\x07 and\x9f cold.",
    "half a character": "The river was \ud83d loud and \udc00 cold and wide.",
    "no characters": "The river\ufffe was\uffff loud\ufdd0 and\U0001ffff cold.",
    "emoji": "We went to the river 🌊👩🏽‍🌾 and it was loud and it was cold.",
    "right to left": "The word \u202eשלום\u202c was on the wall of the house.",
    "arithmetic": "If a < b and b > c && d then the water was too high.",
    "Czech": "Řekla <break time='10s'/> „ne & ne“, a já jsem jí to věřila.",
}


@pytest.mark.parametrize("what", sorted(ANYTHING))
def test_a_text_is_only_ever_text(azure, speaker, what):
    """The server reads the body as XML: one voice, one language, and
    everything the person wrote as text (Request checks the elements)."""
    server = azure()
    speaker(server).speak(ANYTHING[what])
    (request,) = server.requests
    said = az.plain_text(ANYTHING[what])
    assert request.text == az._NOT_IN_XML.sub("", said).strip()
    assert request.lang == ("cs-CZ" if what == "Czech" else "en-US")


def test_a_part_with_nothing_to_say_asks_for_nothing(azure, speaker):
    server = azure()
    reading = speaker(server).speak("🙂 \x00")
    assert server.requests == [] and reading.seconds == pytest.approx(0.5)
    assert not any(reading.pcm)


@pytest.mark.parametrize("text, said", [
    ("You wrote it in Loore, and loore.org has it too.",
     "You wrote it in Lore, and Lore.org has it too."),
    ("Is this Loore's idea or the idea of the river?",
     "Is this Lore's idea or the idea of the river?"),
    ("Zapsala sis to v Loore, když jsi byla u řeky.",
     "Zapsala sis to v Lór, když jsi byla u řeky."),
    ("Zapísala si si to v Loore, keď si bola pri rieke.",
     "Zapísala si si to v Lór, keď si bola pri rieke."),
    ("Du hast es in Loore geschrieben, als du nicht schlafen konntest.",
     "Du hast es in Lohr geschrieben, als du nicht schlafen konntest."),
    ("Looreに書いたことを、もう一度読んでみました。",
     "ロアに書いたことを、もう一度読んでみました。"),
    ("Hoy lo escribí en Loore y me sentí mejor que ayer.",
     "Hoy lo escribí en Lore y me sentí mejor que ayer."),
    ("Dnes jsem s Looreem mluvila o tom, co mě trápí.",
     "Dnes jsem s Loreem mluvila o tom, co mě trápí."),
    ("The folklore of the river is all we have, and it was enough.",
     "The folklore of the river is all we have, and it was enough."),
])
def test_the_name_is_written_as_it_is_said(azure, speaker, text, said):
    server = azure()
    speaker(server).speak(text)
    assert server.requests[0].text == said


# ── The language and the voice ──────────────────────────────────────────

def test_every_language_found_is_one_the_voice_can_be_given():
    assert text_language.LOCALES <= az.LOCALES
    assert len(az.LOCALES) == 90


def test_a_part_is_given_its_own_language_and_the_voice_stays(azure, speaker):
    server = azure()
    s = speaker(server)
    for text in (EN, CS, SK, JA):
        s.speak(text)
    assert [r.lang for r in server.requests] == [
        "en-US", "cs-CZ", "sk-SK", "ja-JP"]
    assert {r.voice.get("name") for r in server.requests} == {VOICE}


def test_a_part_that_does_not_show_its_language_gets_the_whole_replys(
        azure, speaker):
    server = azure()
    s = speaker(server)
    s.reply_text = lambda: "Ano. " + CS
    s.earlier_texts = lambda: iter([EN])
    s.speak("Ano.")
    assert server.requests[0].lang == "cs-CZ"


LONG_SK = " ".join([SK] * 3)


def test_then_the_parts_before_then_what_stands_before_the_reply(
        azure, speaker):
    server = azure()
    asked = []

    def earlier():
        for text in ("OK.", LONG_SK, EN):
            asked.append(text)
            yield text
    s = speaker(server)
    s.reply_text, s.earlier_texts = (lambda: "OK."), earlier
    s.speak("OK.")
    # Read one at a time, and no further than needed.
    assert server.requests[-1].lang == "sk-SK" and asked == ["OK.", LONG_SK]
    s.reply_text = lambda: " ".join(("OK.", CS, CS, "OK."))
    s.speak(CS)
    s.speak("OK.")
    assert server.requests[-1].lang == "cs-CZ" and asked == ["OK.", LONG_SK]


LONG_CS = " ".join([
    "Dneska jsem se vzbudila v pět a už neusnula.",
    "Celý den pršelo a mně to vůbec nevadilo.",
    "Večer přišla máma a povídaly jsme si."])
LONG_EN = " ".join([
    "I woke up at five and did not fall asleep again.",
    "It rained all day and I did not mind.",
    "In the evening my mother came and we talked."])
# Alone it is Galician: every word but one is.
DREAM = "Ten sen se vrací."


@pytest.mark.parametrize("reply, earlier, locale", [
    (DREAM, [LONG_CS], "cs-CZ"),
    # A short entry before it is no surer: what stands before that one says.
    (DREAM, [DREAM, "Ano.", LONG_CS], "cs-CZ"),
    ("Take a deep breath.", [LONG_EN], "en-US"),
    # Clearly another language than the conversation's.
    ("What do you think it is telling you?", [LONG_CS], "en-US"),
    ("That sounds like a lot. What do you need now?", [LONG_CS], "en-US"),
    (CS, [LONG_EN], "cs-CZ"),
    (LONG_EN, [LONG_CS], "en-US"),
])
def test_a_short_reply_has_its_conversations_language(azure, speaker, reply,
                                                      earlier, locale):
    """One or two sentences leave it only on the evidence that a sentence
    inside a text needs."""
    server = azure()
    s = speaker(server)
    s.reply_text, s.earlier_texts = (lambda: reply), lambda: iter(earlier)
    s.speak(reply)
    (request,) = server.requests
    assert request.lang == request.speak.get(XML_LANG) == locale


MOSTLY_EN = """## What stayed

You named one thing you would like to keep.

Každé ráno si chceš na chvíli sednout ke stromu.

- no phone
- a cup of tea
- ten minutes 🌿

Shall we start tomorrow?"""
MOSTLY_CS = """## Co zůstalo

Pojmenovala sis jednu věc, kterou si chceš nechat.

I want to sit by the tree for a while every morning.

- žádný telefon
- hrnek čaje
- deset minut 🌿

Začneme zítra?"""


@pytest.mark.parametrize("earlier", [None, LONG_CS, LONG_EN])
@pytest.mark.parametrize("text, most, line", [
    (MOSTLY_EN, "en-US", "Každé ráno si chceš na chvíli sednout ke stromu."),
    (MOSTLY_CS, "cs-CZ",
     "I want to sit by the tree for a while every morning.")])
def test_a_mixed_text_has_the_language_of_most_of_it(azure, speaker, text,
                                                     most, line, earlier):
    """Its headings and short lines too, whatever the conversation's."""
    server = azure()
    s = speaker(server)
    if earlier:
        s.earlier_texts = lambda: iter([earlier])
    s.speak(text)
    (request,) = server.requests
    assert request.speak.get(XML_LANG) == most
    assert [(its == most, words.strip()) for its, words in request.passages
            if its != most] == [(False, line)]


@pytest.mark.parametrize("earlier, locale", [
    (None, "en-US"), (LONG_CS, "cs-CZ"), (LONG_EN, "en-US"),
    # A third language decides nothing.
    (JA * 3, "en-US")])
def test_two_languages_in_equal_parts(azure, speaker, earlier, locale):
    """The conversation's, or the first sentence's."""
    text = f"{EN} {CS} {EN[:-1]}! {CS[:-1]}!"
    server = azure()
    s = speaker(server)
    if earlier:
        s.earlier_texts = lambda: iter([earlier])
    s.speak(text)
    (request,) = server.requests
    assert request.speak.get(XML_LANG) == locale
    assert {its for its, _words in request.passages} == {"en-US", "cs-CZ"}


def test_a_short_part_has_its_replys_language(azure, speaker):
    server = azure()
    s = speaker(server)
    s.reply_text = lambda: f"{LONG_CS} {DREAM} What does it mean for you?"
    s.earlier_texts = lambda: iter([LONG_EN])
    for part in (LONG_CS, DREAM, "What does it mean for you?"):
        s.speak(part)
    assert [r.lang for r in server.requests] == ["cs-CZ", "cs-CZ", "en-US"]


def test_the_next_reply_asks_its_own_conversation(azure, speaker):
    """A Voice turn of several replies has one speaker."""
    server = azure()
    s = speaker(server)
    for earlier in (LONG_CS, LONG_EN):
        s.reply_text, s.earlier_texts = (
            lambda: "OK."), lambda text=earlier: iter([text])
        s.speak("OK.")
        s._language = None
    assert [r.lang for r in server.requests] == ["cs-CZ", "en-US"]


def test_when_nothing_shows_it_the_voice_finds_it_itself(azure, speaker):
    """The request of the listening test: no <lang>, and English as the
    body's language, also for a voice at home in German."""
    server = azure()
    speaker(server).speak("OK.")
    (request,) = server.requests
    assert request.lang is None and request.text == "OK."
    assert request.speak.get(XML_LANG) == "en-US"


def test_a_voice_for_one_language_reads_the_whole_reply(azure, speaker):
    server = azure()
    s = speaker(server, voices={"cs": ANTONIN})
    s.reply_text = lambda: "OK. " + CS + " " + CS
    for part in ("OK.", CS, "OK."):
        s.speak(part)
    assert [r.voice.get("name") for r in server.requests] == [ANTONIN] * 3
    # A voice of one language is not told it (it refuses the element).
    assert {r.lang for r in server.requests} == {None}
    assert {r.speak.get(XML_LANG) for r in server.requests} == {"cs-CZ"}


def test_the_voice_changes_only_for_what_it_cannot_say(azure, speaker):
    server = azure()
    s = speaker(server, voices={"cs": ANTONIN})
    s.reply_text = lambda: " ".join((CS, CS, CS, EN, CS))
    for part in (CS, EN, CS):
        s.speak(part)
    assert [(r.voice.get("name"), r.lang) for r in server.requests] == [
        (ANTONIN, None), (VOICE, "en-US"), (ANTONIN, None)]
    # The other way round there is no reason: Seraphina can say Czech.
    s = speaker(server, voices={"cs": ANTONIN})
    s.reply_text = lambda: " ".join((EN, EN, EN, CS))
    s.speak(EN)
    s.speak(CS)
    assert [(r.voice.get("name"), r.lang) for r in server.requests[3:]] == [
        (VOICE, "en-US"), (VOICE, "cs-CZ")]


@pytest.mark.parametrize("setting, voices", [
    ("", {}), (None, {}),
    ("cs=cs-CZ-AntoninNeural, sk = sk-SK-LukasNeural",
     {"cs": ANTONIN, "sk": "sk-SK-LukasNeural"}),
    ("de=en-US-AndrewMultilingualNeural",
     {"de": "en-US-AndrewMultilingualNeural"}),
    ("sk=" + HD, {"sk": HD})])
def test_the_setting_for_single_languages(setting, voices):
    assert az.parse_voices(setting) == voices


# ── HD voices ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, voice", [
    (VOICE, True), (HD, True), ("cs-CZ-AntoninNeural", True),
    ("en-US-Andrew:DragonHDOmniLatestNeural", True),
    ("zh-CN-Xiaoyue:DragonHDOmniLatestNeural", True),
    # A preview, and a kind that reads a few languages only.
    ("en-US-Ava:DragonHDV3Neural", False),
    ("en-US-Tiana:DragonHDFlashLatestNeural", False),
    ("en-US-Nova:Neural", False), ("en-US-Nova:DragonHDLatest", False),
    ("en-US-:DragonHDLatestNeural", False), ("Nova", False), ("", False),
    ("en-US-Nova:DragonHDLatestNeural'><x/>", False), (None, False)])
def test_what_is_the_name_of_a_voice(name, voice):
    assert az.is_voice(name) is voice


def test_an_hd_voice_is_told_the_language_as_the_others_are(azure, speaker):
    """As the listening test of 2026-12-29 asked four HD voices for a Czech
    text."""
    server = azure()
    s = speaker(server, voice=HD)
    for text in (CS, SK, EN):
        s.speak(text)
    assert [(r.voice.get("name"), r.lang, r.speak.get(XML_LANG))
            for r in server.requests] == [
        (HD, "cs-CZ", "cs-CZ"), (HD, "sk-SK", "sk-SK"), (HD, "en-US", "en-US")]


# ── A sentence in another language ──────────────────────────────────────

WALK = ("That walk by the river after the rain sounds like it gave you room "
        "to breathe.")
BRIDGE = "Někde u starého mostu mě přešel strach z odchodu."
MIXED = [
    # The two texts heard on 2026-12-29, marked as in the requests that read
    # "You wrote:" and "Píšeš:" in their own languages.
    (f"{WALK} You wrote: “{BRIDGE}” What made you sure it was time to go?",
     [("en-US", WALK), ("en-US", "You wrote:"), ("cs-CZ", f"“{BRIDGE}”"),
      ("en-US", "What made you sure it was time to go?")]),
    ("Ta procházka podél řeky zní, jako by ti dala prostor se nadechnout. "
     "Píšeš: „Somewhere by the old bridge I stopped being afraid of "
     "leaving.“ Co tě tam venku přesvědčilo nejvíc?",
     [("cs-CZ", "Ta procházka podél řeky zní, jako by ti dala prostor se "
       "nadechnout."), ("cs-CZ", "Píšeš:"),
      ("en-US", "„Somewhere by the old bridge I stopped being afraid of "
       "leaving.“"), ("cs-CZ", "Co tě tam venku přesvědčilo nejvíc?")]),
    # A quotation inside a sentence, and what stands right behind it.
    (f"{WALK} Your line (“{BRIDGE}”), and the day after it, stayed with me.",
     [("en-US", WALK), ("en-US", "Your line,"), ("cs-CZ", f"“{BRIDGE}”,"),
      ("en-US", "and the day after it, stayed with me.")]),
    (f"You wrote: “{BRIDGE}”", [("en-US", "You wrote:"),
                                ("cs-CZ", f"“{BRIDGE}”")]),
    # A quotation that isn't marked as one.
    (f"{WALK}\n\nYou wrote:\n\n> {BRIDGE}\n\nWhat made you sure?",
     [("en-US", WALK), ("en-US", "You wrote:"), ("cs-CZ", BRIDGE),
      ("en-US", "What made you sure?")]),
    # The name as each language says it, and signs that mean something.
    (f"{WALK} She wrote in Loore: “V Loore <tu> byla & řeka klidná, "
     "když jsme tam přišli.”",
     [("en-US", WALK), ("en-US", "She wrote in Lore:"),
      ("cs-CZ", "“V Lór tu byla & řeka klidná, když jsme tam přišli.”")]),
]


@pytest.mark.parametrize("voice", [VOICE, HD])
@pytest.mark.parametrize("text, passages", MIXED)
def test_a_passage_in_another_language_is_read_in_it(
        azure, speaker, voice, text, passages):
    """In the one request of its part, and with one voice."""
    server = azure()
    s = speaker(server, voice=voice)
    s.reply_text = lambda: f"{text}\n\n{WALK}"
    reading = s.speak(text)
    (request,) = server.requests
    assert request.passages == passages
    assert request.speak.get(XML_LANG) == passages[0][0]
    # The marks are billed; the time it may take is that of the words.
    assert reading.chars == request.billed > len(request.text) + 60
    assert reading.seconds == pytest.approx(
        az.expected_seconds(request.text) + 0.5, abs=0.1)


@pytest.mark.parametrize("text", [
    EN, CS, SK, JA, f"{WALK} {EN}\n\n{WALK}", "Karel, Jana, Petr.",
    "OK.", "Mám ráda „Yesterday“ a taky „Ústí“, ale dnes ne.",
    # Foreign words in a sentence that aren't quoted.
    "Možná je to přesně ten fresh start, o kterém mluvíš už od jara.",
    "設定\n\n" + JA])
def test_a_text_in_one_language_is_sent_as_it_was(azure, speaker, text):
    """One <lang> around all of it, or none; no <s>."""
    server = azure()
    speaker(server).speak(text)
    locale = text_language.language_of(text)
    inner = az.xml_text(text)
    assert server.requests[0].body.decode() == (
        "<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' "
        "xmlns:mstts='https://www.w3.org/2001/mstts' "
        f"xml:lang='{locale or 'en-US'}'><voice name='{VOICE}'>"
        + (f"<lang xml:lang='{locale}'>{inner}</lang>" if locale else inner)
        + "</voice></speak>")


def test_two_languages_that_hide_each_other_are_both_said(azure, speaker):
    text = f"{BRIDGE}\n\nWe sat on the steps and it was fun."
    assert text_language.language_of(text) is None
    server = azure()
    speaker(server).speak(text)
    assert server.requests[0].lang == ["cs-CZ", "en-US"]


def test_what_a_part_quotes_does_not_decide_its_language(azure, speaker):
    server = azure()
    s = speaker(server)
    quotation = f"You wrote: “{BRIDGE}”"
    # Nothing else says it: better the quotation's than none.
    s.speak(quotation)
    s.reply_text = lambda: f"{quotation} {EN}"
    s.speak(quotation)
    s.speak(f"“{BRIDGE}”")
    s.speak(f"{EN} “{BRIDGE} {CS}”")
    assert [(r.speak.get(XML_LANG), r.lang) for r in server.requests] == [
        ("cs-CZ", "cs-CZ"), ("en-US", ["en-US", "cs-CZ"]),
        ("en-US", "cs-CZ"), ("en-US", ["en-US", "cs-CZ"])]


def test_a_language_the_voice_cannot_say_is_not_asked_for(azure, speaker):
    text = f"{WALK} You wrote: “{SK}”"
    server = azure()
    speaker(server, voice="en-US-JennyMultilingualNeural").speak(text)
    speaker(server, voice="en-GB-SoniaNeural").speak(text)
    assert [r.lang for r in server.requests] == ["en-US", None]


def test_a_long_text_keeps_its_passages_when_it_is_cut(azure, speaker,
                                                       monkeypatch):
    monkeypatch.setattr(az, "REQUEST_SECS", 9.0)
    text = " ".join([f"{WALK} You wrote: “{BRIDGE} {BRIDGE} {BRIDGE}”"] * 3)
    server = azure()
    paid = []
    speaker(server, on_request=lambda r, a: paid.append(r.chars)).speak(text)
    assert len(server.requests) > 3
    assert re.sub(r"\s", "", "".join(r.text for r in server.requests)) == (
        re.sub(r"\s", "", text))
    assert paid == [r.billed for r in server.requests]
    for request in server.requests:
        for lang, words in request.passages:
            assert (words.strip(" “”") in " ".join([BRIDGE] * 3)) == (
                lang == "cs-CZ")


@pytest.mark.parametrize("home", ["ja-JP-Nanami:DragonHDLatestNeural",
                                  "fr-FR-RemyMultilingualNeural"])
def test_a_voice_says_every_language_whatever_its_home(home):
    assert all(az._says(home, locale) for locale in text_language.LOCALES)


def test_the_two_oldest_voices_say_fewer_languages():
    for name in ("en-US-JennyMultilingualNeural",
                 "en-US-RyanMultilingualNeural"):
        assert az._says(name, "cs-CZ") and not az._says(name, "sk-SK")
    assert az._says("en-US-Jenny:DragonHDLatestNeural", "sk-SK")


@needs_ffmpeg
def test_each_reading_is_recorded_at_the_price_of_its_voice(
        azure, switched_on, app, alice, tts, tmp_path):  # noqa: F811
    """Also in one job: Czech by an HD voice, the rest by the default."""
    server = azure()
    switched_on(server, TTS_AZURE_VOICES="cs=" + ANTONIN)
    app.config["TTS_AZURE_VOICE"] = HD
    engine = tts.open_speech_engine(None, alice.id)
    assert engine.model == "azure-neural-hd"
    for text in (EN, CS):
        engine.speaker._reply_voice = None      # another reply
        engine.synthesize(text, tmp_path / "p.mp3")
    engine.close()
    assert [r.voice.get("name") for r in server.requests] == [HD, ANTONIN]
    assert [(r.model_id, r.cost_microdollars) for r in _rows()] == [
        ("azure-neural-hd", server.requests[0].billed * 22),
        ("azure-neural", server.requests[1].billed * 15)]
    from backend.utils.spend import get_month_spend_microdollars as spend
    assert spend(app.config, provider="azure") == sum(
        r.cost_microdollars for r in _rows())


# ── The sound ───────────────────────────────────────────────────────────

@needs_ffmpeg
def test_the_file_is_the_mp3_the_speech_api_sends(
        azure, switched_on, app, tts, tmp_path):  # noqa: F811
    switched_on(azure())
    engine = tts.open_speech_engine(None)
    path = tmp_path / "part.mp3"
    segment = engine.synthesize(EN, path, section_end=True)
    engine.close()
    assert path.stat().st_size % 384 == 0
    assert path.stat().st_size / tts.TTS_MP3_BYTES_PER_SEC == pytest.approx(
        len(segment) / 1000, abs=0.1)
    told = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_name,sample_rate,channels", "-of", "csv=p=0",
         str(path)], capture_output=True, text=True).stdout.strip()
    assert told == "mp3,24000,1"


@pytest.mark.parametrize("trouble", [
    500, 502, 504, 408, "broken", b"", b"\0" * 96_000, 0.4, 60.0,
    sound(3.0) + b"\0" * 48_000 * 5 + sound(1.0)],
    ids=["500", "502", "504", "408", "broken off", "nothing", "silence",
         "too short", "too long", "a hole"])
def test_a_broken_answer_is_asked_for_once_more(azure, speaker, trouble):
    server = azure(trouble, None)
    reading = speaker(server).speak(EN)
    assert len(server.requests) == 2 and reading.seconds > 3
    server = azure(trouble)
    with pytest.raises(az.AzureSpeechFailed):
        speaker(server).speak(EN)
    assert len(server.requests) == 2


@pytest.mark.parametrize("status, code", [
    (400, "bad_request"), (401, "wrong_key_or_region"), (403, "not_allowed"),
    (415, "wrong_content_type"), (404, "not_found")])
def test_what_asking_again_cannot_help_fails_at_once(azure, speaker, status,
                                                     code):
    server = azure(status)
    with pytest.raises(az.AzureSpeechFailed, match=code):
        speaker(server).speak(EN)
    assert len(server.requests) == 1


@pytest.mark.parametrize("status", [429, 503])
def test_a_full_service_is_waited_for(azure, speaker, status):
    server = azure(status, status, status, None)
    s = speaker(server)
    s.speak(EN)
    assert len(server.requests) == 4
    assert sum(s.test_clock.slept) == pytest.approx(3.5)
    server = azure(status)
    s = speaker(server)
    with pytest.raises(az.AzureSpeechFailed):
        s.speak(EN)
    assert sum(s.test_clock.slept) == pytest.approx(15.5)
    assert len(server.requests) == 1 + len(az.BUSY_WAITS) + 1


def test_no_text_no_key_in_an_error_or_a_log(azure, speaker, caplog):
    caplog.set_level(logging.DEBUG, logger="backend")
    for answer in (400, 500, 0.4, b"", "broken", 429):
        with pytest.raises(az.AzureSpeechFailed) as e:
            speaker(azure(answer)).speak(EN)
        told = [str(e.value), repr(e.value.__cause__)] + [
            r.getMessage() for r in caplog.records]
        assert not any(word in line for line in told
                       for word in ("river", "Private", "key-1"))


def test_a_slow_answer_is_cancelled(speaker):
    """Two seconds of sound every ten seconds."""
    clock = Clock()

    def drops():
        for _ in range(20):
            clock.now += 10
            yield sound(1.75)
    asked = []

    def answer(request):
        asked.append(request)
        return httpx.Response(200, content=drops())
    s = speaker(None, clock=clock, transport=httpx.MockTransport(answer))
    with pytest.raises(az.AzureSpeechFailed, match="slow"):
        s.speak(EN * 5)
    assert len(asked) == 2 and clock.now == 60


def test_an_answer_that_says_it_is_no_sound_is_not_played(speaker):
    """Even when it is as long as sound would be."""
    def answer(request):
        return httpx.Response(200, content=sound(4.0),
                              headers={"Content-Type": "application/json"})
    with pytest.raises(az.AzureSpeechFailed, match="no_audio"):
        speaker(None, transport=httpx.MockTransport(answer)).speak(EN)


def test_a_line_of_signs_does_not_make_a_reading_too_short(azure, speaker):
    server = azure(1.2)
    assert speaker(server).speak("Well " + "-" * 200 + " okay then.")
    assert len(server.requests) == 1


@pytest.mark.parametrize("error", [
    httpx.ConnectTimeout("x"), httpx.ReadTimeout("x"),
    httpx.ConnectError("x")])
def test_no_answer_is_tried_once_more_and_costs_nothing(speaker, error):
    asked, paid = [], []

    def answer(request):
        asked.append(request)
        raise error
    s = speaker(None, transport=httpx.MockTransport(answer),
                on_request=lambda r, a: paid.append(r))
    with pytest.raises(az.AzureSpeechFailed, match=type(error).__name__):
        s.speak(EN)
    assert len(asked) == 2 and paid == []


# ── Ten minutes ─────────────────────────────────────────────────────────

def test_a_part_of_loores_is_one_request_in_an_alphabet(azure, speaker):
    from backend.utils.audio_processing import TTS_MAX_CHARS
    longest = (CS + " ") * (TTS_MAX_CHARS // len(CS))
    assert az.pieces(longest.strip()) == [longest.strip()]
    # The slowest voice of the test (0.084 s a character) ends in time too.
    assert TTS_MAX_CHARS * 0.084 < az.CUT_AT_SECS


def test_a_long_part_in_signs_is_sent_in_pieces(azure, speaker, monkeypatch):
    """4,096 Chinese characters take about 16 minutes: Azure would leave
    out the last six without a word."""
    sentence = "今天我去河边散步，说了很多话，心里慢慢安静下来。"
    text = sentence * (4096 // len(sentence))
    cut = az.pieces(text)
    assert "".join(cut) == text and len(cut) == 3
    assert all(piece.endswith("。") for piece in cut)
    assert all(az.expected_seconds(p) <= az.REQUEST_SECS for p in cut)
    # The same path with short ones: one part, its pieces in order.
    monkeypatch.setattr(az, "REQUEST_SECS", 12.0)
    server = azure()
    paid = []
    s = speaker(server, on_request=lambda r, a: paid.append((r.chars, a)))
    asked = []
    s.before_request = lambda: asked.append(1)
    reading = s.speak(sentence * 6)
    assert "".join(r.text for r in server.requests) == sentence * 6
    assert len(server.requests) == len(asked) == len(paid) > 2
    assert {r.lang for r in server.requests} == {"zh-CN"}
    assert reading.chars == sum(chars for chars, _ in paid)
    assert reading.seconds == pytest.approx(
        az.expected_seconds(sentence * 6) + 0.5 * len(paid), abs=0.5)


def test_sound_that_reached_the_cut_is_refused(monkeypatch):
    monkeypatch.setattr(az, "CUT_AT_SECS", 20.0)
    with pytest.raises(az.AzureError, match="cut off") as e:
        az._check("a" * 200, sound(20.0, before=0, after=0))
    assert not e.value.again


def test_sound_a_little_over_the_cut_is_paid_once(azure, speaker,
                                                  monkeypatch):
    monkeypatch.setattr(az, "CUT_AT_SECS", 20.0)
    server = azure(20.2)
    with pytest.raises(az.AzureSpeechFailed, match="cut off"):
        speaker(server).speak(EN * 3)
    assert len(server.requests) == 1


@pytest.mark.parametrize("text", ["word " * 9000, "x" * 40_000,
                                  "1" * 9000, "川" * 9000])
def test_pieces_lose_nothing(text):
    cut = az.pieces(text)
    assert len(cut) > 1
    assert re.sub(r"\s", "", "".join(cut)) == re.sub(r"\s", "", text)


@pytest.mark.parametrize("what", sorted(_hostile_lines(0)))
def test_the_time_grows_with_the_text(what):
    def read(line):
        text = az.plain_text(line)
        said = az.in_languages(text, VOICE, text_language.language_of(text))[1]
        for one in az.requests_of(said):
            az.ssml(one, VOICE, "en-US")
    grows_evenly(read, lambda n: _hostile_lines(n)[what], 2000)


# ── What is decided while a text is read ────────────────────────────────

def _decide(tts, user, node_id, decided):  # noqa: F811
    user_id, user_class = user.id, type(user)
    month = datetime.utcnow().strftime("%Y-%m")

    def decide():
        if decided == "entry None":
            _set(tts.Node, node_id, ai_usage="none")
        elif decided == "deleted":
            _set(tts.Node, node_id, deleted_at=datetime.utcnow())
        elif decided == "account None":
            _set(user_class, user_id, default_ai_usage="none")
        elif decided == "spending limit":
            _set(user_class, user_id, spend_blocked_month=month)
    return decide


DECIDED = ["entry None", "account None", "deleted"]


def _then(monkeypatch, decide):
    """*decide* right after the first request was sent (in the job's
    thread: the tests' database lives in one)."""
    sent = []
    real = az.Speaker._receive

    def receive(self, *args):
        try:
            return real(self, *args)
        finally:
            sent.append(1)
            if len(sent) == 1:
                decide()
    monkeypatch.setattr(az.Speaker, "_receive", receive)


@needs_ffmpeg
@pytest.mark.parametrize("answer", [429, 500, 0.4, None],
                         ids=["busy", "broken", "thrown away", "next part"])
@pytest.mark.parametrize("decided", DECIDED)
def test_nothing_more_is_sent_after_a_no(
        app, tts, alice, azure, switched_on, monkeypatch,  # noqa: F811
        answer, decided):
    text = "## The river\n" + EN * 3 + "\n\n## The café\n" + EN * 3
    node_id = _node(alice, text).id
    server = azure(answer, None)
    switched_on(server)
    _then(monkeypatch, _decide(tts, alice, node_id, decided))
    result = tts.generate_tts_audio(MagicMock(), node_id,
                                    str(app.audio_root), alice.id)
    assert result["status"] == "refused"
    assert len(server.requests) == 1
    _db.session.expire_all()
    node = _db.session.get(tts.Node, node_id)
    assert (node.tts_task_status, node.audio_tts_url) == ("failed", None)


@needs_ffmpeg
@pytest.mark.parametrize("decided", DECIDED)
def test_nothing_more_of_a_voice_reply_is_sent_after_a_no(
        app, tts, alice, azure, switched_on, monkeypatch, tmp_path,  # noqa: F811,E501
        decided):
    from backend.utils.tts_stream import OpenAITTSAudio, VoiceTTSStream
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    node = _node(alice, EN)
    node_id = node.id
    server = azure(429, None)
    switched_on(server)
    _then(monkeypatch, _decide(tts, alice, node_id, decided))
    turn = VoiceTTSStream(app, alice.id, tmp_path, threaded=False,
                          audio=OpenAITTSAudio("key-1", alice.id))
    speech = turn.open_node(node)
    speech.feed(EN)
    speech.release()
    turn.finish()
    assert len(server.requests) == 1
    assert _db.session.get(tts.Node, node_id).tts_task_status == "failed"


@needs_ffmpeg
def test_a_reading_that_has_begun_is_finished_at_the_spending_limit(
        app, tts, alice, azure, switched_on, monkeypatch):  # noqa: F811
    """As with OpenAI's engines: the limit counts when a job starts. No
    voice stops in the middle of a sentence."""
    from backend.utils.spend import user_is_capped
    text = "## The river\n" + EN * 3 + "\n\n## The café\n" + EN * 3
    node_id, next_id = _node(alice, text).id, _node(alice, EN).id
    server = azure(429, 0.4, None)      # also what is sent again
    switched_on(server)
    _then(monkeypatch, _decide(tts, alice, node_id, "spending limit"))
    result = tts.generate_tts_audio(MagicMock(), node_id,
                                    str(app.audio_root), alice.id)
    _db.session.expire_all()    # the job had a session of its own
    assert result["status"] == "completed" and user_is_capped(alice.id)
    assert len(server.requests) == 4
    # Every part has its cost row, also the reading thrown away.
    assert [r.request_ref for r in _rows()] == ["speech:rejected", None, None]
    # The next job is not started.
    tts.generate_tts_audio(MagicMock(), next_id, str(app.audio_root), alice.id)
    assert _db.session.get(tts.Node, next_id).tts_task_status == "failed"
    assert len(server.requests) == 4


@needs_ffmpeg
def test_a_voice_reply_is_spoken_to_its_end_at_the_spending_limit(
        app, tts, alice, azure, switched_on, monkeypatch, tmp_path):  # noqa: F811,E501
    from backend.utils.tts_stream import OpenAITTSAudio, VoiceTTSStream
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    node = _node(alice, EN)
    node_id = node.id
    server = azure()
    switched_on(server)
    _then(monkeypatch, _decide(tts, alice, node_id, "spending limit"))
    turn = VoiceTTSStream(app, alice.id, tmp_path, threaded=False,
                          audio=OpenAITTSAudio("key-1", alice.id))
    speech = turn.open_node(node)
    speech.feed((EN + " ") * 12)
    speech.release()
    turn.finish()
    assert len(server.requests) > 1
    assert "".join(r.text for r in server.requests).count("gauge") == 12
    assert _db.session.get(tts.Node, node_id).tts_task_status == "completed"
    assert len(_rows()) == len(server.requests)


# ── A live call ─────────────────────────────────────────────────────────

def test_a_part_is_given_up_when_the_person_speaks(
        azure, switched_on, alice, tts, tmp_path):  # noqa: F811
    from backend.utils.speech_parts import SpeechGivenUp
    asked = []
    server = azure()
    switched_on(server)
    engine = tts.open_speech_engine(None, alice.id)
    engine.stop = lambda: asked.append(1) or len(asked) > 1
    path = tmp_path / "part.mp3"
    with pytest.raises(SpeechGivenUp):
        engine.synthesize(EN, path)
    engine.close()
    assert not path.exists()
    (row,) = _rows()
    assert row.request_ref == "speech:rejected"
    assert row.cost_microdollars == server.requests[0].billed * 15


def test_the_connection_is_opened_ahead_at_no_cost(azure, switched_on, tts):  # noqa: F811,E501
    server = azure()
    switched_on(server)
    engine = tts.open_speech_engine(None)
    engine.open()
    engine.close()
    assert server.opened == 1 and server.requests == [] and engine.costs == []


# ── Costs ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [EN, CS, JA, "AT&T <3 the river, she said "
                                  "to them, and it was so."])
def test_the_characters_are_counted_as_microsoft_counts_them(azure, speaker,
                                                             text):
    server = azure()
    reading = speaker(server).speak(text)
    assert reading.chars == server.requests[0].billed > len(text)


@needs_ffmpeg
def test_every_request_the_service_took_is_paid(
        azure, switched_on, app, alice, tts, tmp_path):  # noqa: F811
    server = azure(500, 0.4, None)
    switched_on(server)
    engine = tts.open_speech_engine(None, alice.id, "cohort_tts")
    with pytest.raises(tts.TTSCallFailed):
        engine.synthesize(EN, tmp_path / "p.mp3")
    engine.synthesize(EN, tmp_path / "p.mp3")
    engine.close()
    thrown, kept = _rows()      # the 500 is not charged
    assert [r.request_ref for r in (thrown, kept)] == ["speech:rejected", None]
    for row in (thrown, kept):
        assert (row.model_id, row.request_type) == (
            "azure-neural", "cohort_tts")
        assert row.cost_microdollars == server.requests[-1].billed * 15
    from backend.utils.spend import get_month_spend_microdollars as spend
    total = sum(r.cost_microdollars for r in _rows())
    assert spend(app.config) == spend(app.config, provider="azure") == total
    assert spend(app.config, provider="openai") == 0


def test_the_price(app):  # noqa: F811
    from backend.utils.cost import (
        calculate_azure_speech_cost_microdollars as cost)
    assert cost("azure-neural", 1_000_000) == 15_000_000
    assert cost("azure-neural-hd", 1_000_000) == 22_000_000
    # A price of one's own is one kind of voice's.
    app.config["TTS_AZURE_USD_PER_1M_CHARS"] = 12.0
    assert cost("azure-neural", 1000) == 12_000
    assert cost("azure-neural-hd", 1000) == 22_000
    app.config["TTS_AZURE_HD_USD_PER_1M_CHARS"] = 20.0
    assert cost("azure-neural-hd", 1000) == 20_000
    with pytest.raises(KeyError):
        cost("azure-other", 10)


# ── The engine in the app ───────────────────────────────────────────────

def test_off_by_default_and_one_key_and_one_switch_away():
    from backend import validate_tts_settings
    from backend.utils.api_keys import get_speech_key
    assert Config.TTS_ENGINE == "speech"
    validate_tts_settings(_settings())
    validate_tts_settings(_settings(TTS_ENGINE="azure",
                                    AZURE_SPEECH_KEY="key-1"))
    assert get_speech_key({"OPENAI_API_KEY": "sk", "TTS_ENGINE": "azure",
                           "AZURE_SPEECH_KEY": "az"}) == "az"
    assert not get_speech_key({"OPENAI_API_KEY": "sk", "TTS_ENGINE": "azure"})


def test_the_setting_picks_the_engine_and_its_voices(app, tts):  # noqa: F811
    app.config.update(TTS_ENGINE="azure", AZURE_SPEECH_KEY="key-1")
    engine = tts.open_speech_engine("sk-openai")
    assert isinstance(engine, tts.AzureSpeechEngine)
    engine.close()
    assert tts.speech_settings() == ("azure", "azure-neural", VOICE)
    digests = [tts.tts_chunk_digest("Some text.", False)]
    app.config["TTS_AZURE_VOICES"] = "cs=" + ANTONIN
    digests.append(tts.tts_chunk_digest("Some text.", False))
    app.config["TTS_AZURE_VOICE"] = "en-US-AndrewMultilingualNeural"
    digests.append(tts.tts_chunk_digest("Some text.", False))
    app.config.update(TTS_AZURE_VOICE=HD, TTS_AZURE_VOICES="")
    assert tts.speech_settings() == ("azure", "azure-neural-hd", HD)
    digests.append(tts.tts_chunk_digest("Some text.", False))
    assert len(set(digests)) == 4
    from backend.utils.audio_processing import speech_rates
    assert speech_rates().gen_chars_per_sec == 106.0


def test_the_engine_does_what_the_settings_say(
        app, tts, monkeypatch):  # noqa: F811
    """None of them at its default. The texts must go to the region that
    was chosen, and to no other."""
    app.config.update(
        TTS_ENGINE="azure", AZURE_SPEECH_KEY="key-2",
        AZURE_SPEECH_REGION="swedencentral",
        TTS_AZURE_VOICE="en-US-AndrewMultilingualNeural",
        TTS_AZURE_VOICES=f"cs={ANTONIN}")
    monkeypatch.setattr(tts, "TTS_SLOW_CHECK_SECS", 7.0)
    monkeypatch.setattr(tts, "TTS_SLOW_MIN_REALTIME", 1.7)
    monkeypatch.setattr(tts, "TTS_CUTOFF_SECS", 77.0)
    engine = tts.open_speech_engine("sk-openai")
    speaker = engine.speaker
    engine.close()
    assert speaker._http.base_url.host == (
        "swedencentral.tts.speech.microsoft.com")
    assert speaker._http.base_url.scheme == "https"
    assert speaker._http.headers["Ocp-Apim-Subscription-Key"] == "key-2"
    assert (speaker.voice, speaker.voices) == (
        "en-US-AndrewMultilingualNeural", {"cs": ANTONIN})
    limits = speaker._timeouts
    assert (limits.idle, limits.slow_check, limits.slow_min_realtime,
            limits.cutoff) == (7.0, 7.0, 1.7, 77.0)


@needs_ffmpeg
def test_an_entry_is_read_from_its_chapters_to_the_joined_file(
        app, tts, alice, azure, switched_on):  # noqa: F811
    """The whole task. The first chapter alone would not say that it is
    Czech; the entry does."""
    server = azure()
    switched_on(server)
    node = _node(alice, "## Marit\n\nMarit. Ano. Marit.\n\n## Řeka\n\n"
                 + (CS + " ") * 6)
    result = tts.generate_tts_audio(MagicMock(), node.id, str(app.audio_root))
    assert result["status"] == "completed"
    chunks = tts.TTSChunk.query.filter_by(node_id=node.id).order_by(
        tts.TTSChunk.chunk_index).all()
    assert {c.section_title for c in chunks} == {"Řeka", "Marit"}
    assert text_language.language_of(server.requests[0].text) is None
    assert {(r.voice.get("name"), r.lang) for r in server.requests} == {
        (VOICE, "cs-CZ")}
    whole = RealAudioSegment.from_file(
        str(app.audio_root / f"user/{alice.id}/node/{node.id}/tts.mp3"))
    assert len(whole) / 1000 == pytest.approx(
        sum(c.duration for c in chunks), abs=0.1)
    assert len(_rows(model_id="azure-neural")) == len(chunks)


@needs_ffmpeg
def test_a_short_voice_reply_takes_the_language_of_what_the_person_wrote(
        app, tts, alice, azure, switched_on, monkeypatch, tmp_path):  # noqa: F811,E501
    from backend.utils.tts_stream import OpenAITTSAudio, VoiceTTSStream
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    server = azure()
    switched_on(server)
    instructions = _node(alice, EN)
    instructions.prompt_key = "voice"
    wrote = _node(alice, CS)
    wrote.parent_id = instructions.id
    reply = _node(alice, "Ano.")
    reply.parent_id = wrote.id
    _db.session.commit()
    assert list(tts.texts_before(reply)) == [CS]
    # An entry with AI usage None is not even looked at.
    wrote.ai_usage = "none"
    assert list(tts.texts_before(reply)) == []
    wrote.ai_usage = "chat"
    _db.session.commit()
    turn = VoiceTTSStream(app, alice.id, tmp_path, threaded=False,
                          audio=OpenAITTSAudio("key-1", alice.id))
    speech = turn.open_node(reply)
    speech.feed("Ano.")
    speech.release()
    turn.finish()
    assert [(r.text, r.lang) for r in server.requests] == [("Ano.", "cs-CZ")]


def test_an_earlier_entry_that_cannot_be_decrypted_says_nothing(
        app, tts, alice, monkeypatch):  # noqa: F811
    first, broken = _node(alice, CS), _node(alice, SK)
    reply = _node(alice, "Ano.")
    broken.parent_id, reply.parent_id = first.id, broken.id
    _db.session.commit()
    real = tts.Node.get_content

    def get_content(self):
        if self.id == broken.id:
            raise ValueError("Private words from the entry")
        return real(self)
    monkeypatch.setattr(tts.Node, "get_content", get_content)
    log = MagicMock()
    monkeypatch.setattr(tts, "logger", log)
    assert list(tts.texts_before(reply)) == [CS]
    (told,) = log.mock_calls
    assert "ValueError" in str(told) and "Private" not in str(told)


@needs_ffmpeg
def test_for_an_engine_that_does_not_ask_nothing_is_read(
        app, tts, alice, monkeypatch, tmp_path):  # noqa: F811
    """With the setting off a spoken reply is made as before: no reading of
    its entry for a language, and no transaction open during a request."""
    from backend.utils import tts_stream
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    open_transactions, read = [], []
    monkeypatch.setattr(tts, "texts_before", read.append)
    monkeypatch.setattr(tts_stream.NodeSpeech, "written",
                        lambda self: read.append(self))

    class Today:
        def synthesize(self, text, path, section_end=False, mark=None):
            open_transactions.append(_db.session().in_transaction())
            sound = RealAudioSegment.silent(500)
            sound.export(str(path), format="mp3")
            return sound

        def close(self):
            pass
    monkeypatch.setattr(tts, "open_speech_engine", lambda *a, **k: Today())
    node = _node(alice, EN)
    turn = tts_stream.VoiceTTSStream(
        app, alice.id, tmp_path, threaded=False,
        audio=tts_stream.OpenAITTSAudio("key-1", alice.id))
    speech = turn.open_node(node)
    speech.feed((EN + " ") * 12)
    speech.release()
    turn.finish()
    # Before the first part the row's number is read for its address.
    assert len(open_transactions) > 1 and not any(open_transactions[1:])
    assert read == []


def test_a_reply_that_starts_over_forgets_what_was_written(
        app, tts, alice, monkeypatch, tmp_path):  # noqa: F811
    from backend.utils.tts_stream import VoiceTTSStream
    turn = VoiceTTSStream(app, alice.id, tmp_path, threaded=False,
                          audio=MagicMock())
    speech = turn.open_node(_node(alice, EN))
    speech.feed("Řeka")
    assert speech.written() == "Řeka"
    assert speech.restart() and speech.written() == ""


def test_an_announcement_is_read_with_this_engine_too(
        app, tts, alice, azure, switched_on, monkeypatch, tmp_path):  # noqa: F811,E501
    from backend.utils import announcement_audio
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    server = azure()
    switched_on(server)
    announcement_audio._synthesize(EN, tmp_path / "clip.mp3", alice.id)
    assert [r.lang for r in server.requests] == ["en-US"]
