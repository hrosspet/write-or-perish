"""Speech from Microsoft's Azure Speech: text in, 24 kHz PCM out
(TTS_ENGINE=azure, A.238).

THIS CODE HAS NEVER SPOKEN WITH THE REAL SERVICE. It is written after
Microsoft's documentation and after the requests of two listening tests, 15
on 2026-12-14 and one by each voice on 2026-12-29. They were made as here
(the ``<lang>`` element too, with standard and HD voices), but for MP3: raw
sound was not asked for yet. docs/SPEECH-AZURE.md says what to try first.

``Speaker.speak(text)`` makes one part. The text step (``plain_text``), the
finish of the sound and the bounds are speech_parts': nothing that plays or
joins parts sees a difference between the engines. What is Azure's own:

- **The language is given.** The multilingual voice garbled the beginning
  of a short Czech text when it had to guess. text_language.py finds the
  language on this server: of the part; when the part does not say it, of
  the whole reply; then of the parts before; then of what stands before
  the reply in its thread. Only when none of them says it does the voice
  guess. A sentence or a quotation in another language than its part has
  its own ``<lang>``, all in one request and one reading. The voice reads
  one sentence in one language, so there each sentence is an ``<s>``.
  What is marked as another language in the text itself
  (language_marks.py) is taken as it says (``in_languages``).
- **One voice for all languages** (90 locales), so a reply never changes
  its voice. A setting can name another voice for a language; then the
  reply's language decides once, and a part keeps that voice as long as it
  can say the part's language.
- **The text is only ever text.** Every sign that means something in XML is
  escaped, every character XML can't hold is left out (``xml_text``).
- **Ten minutes.** Azure cuts longer sound off without a word. A part that
  could come near is sent in pieces, and sound that long is refused.

Privacy: a request carries the text, its language and the voice; no name,
number or address of a person. For this interface Microsoft writes that it
keeps neither text nor sound (docs/SPEECH-AZURE.md), so there is nothing
to delete afterwards.

This module has no Flask, database or Celery code. Nothing here logs or
raises with the text in it: messages carry lengths, codes, request ids.
"""
import logging
import re
import time
from dataclasses import dataclass

import httpx

from backend.utils.language_marks import read_tags
from backend.utils.realtime_speech import quiet_profile
from backend.utils.speech_parts import (
    BUSY_WAITS, FLOOR_SECS, MAX_HOLE_SECS, MIN_FRACTION, PCM_BYTES_PER_SEC,
    QUIET_AFTER_SECS, QUIET_BEFORE_SECS, SAMPLE_RATE, Reading, SpeechGivenUp,
    Timeouts, _voiced_db, finish, plain_text)
from backend.utils.text_language import (
    _NAMES, is_short, joined, language_around_quotations, language_in,
    language_of, passages, sentences)

logger = logging.getLogger(__name__)

# The names the costs are recorded under: Microsoft has one price for its
# standard voices ("Neural") and a higher one for the HD ones ("Neural HD",
# a colon in the voice's name).
MODEL = "azure-neural"
HD_MODEL = "azure-neural-hd"

# Raw 16-bit sound at the rate Loore stores
# (learn.microsoft.com/azure/ai-services/speech-service/rest-text-to-speech,
# 2026-12-16).
OUTPUT_FORMAT = "raw-24khz-16bit-mono-pcm"
# Required by the service, below 255 characters.
USER_AGENT = "Loore"

# ── Voices and languages ────────────────────────────────────────────────

# The locales the multilingual and the HD voices say when they are named:
# what Microsoft's list of voices has for every one of them (2026-12-29),
# but for Jenny and Ryan (_FEWER).
LOCALES = frozenset(
    "af-ZA sq-AL am-ET ar-EG ar-SA hy-AM az-AZ eu-ES bn-IN bs-BA bg-BG my-MM "
    "ca-ES zh-HK zh-CN zh-TW hr-HR cs-CZ da-DK nl-BE nl-NL en-AU en-CA "
    "en-IN en-IE en-GB en-US et-EE fil-PH fi-FI fr-BE fr-CA fr-FR fr-CH "
    "gl-ES ka-GE de-AT de-DE de-CH el-GR he-IL hi-IN hu-HU is-IS id-ID ga-IE "
    "it-IT ja-JP jv-ID kn-IN kk-KZ km-KH ko-KR lo-LA lv-LV lt-LT mk-MK ms-MY "
    "ml-IN mt-MT mn-MN ne-NP nb-NO ps-AF fa-IR pl-PL pt-BR pt-PT ro-RO ru-RU "
    "sr-RS si-LK sk-SK sl-SI so-SO es-MX es-ES su-ID sw-KE sv-SE ta-IN te-IN "
    "th-TH tr-TR uk-UA ur-PK uz-UZ vi-VN cy-GB zu-ZA".split())

# The two oldest multilingual voices say about half of them: no Slovak,
# Ukrainian, Romanian, Greek, Hebrew.
_FEWER = frozenset(
    ("en-US-JennyMultilingualNeural", "en-US-RyanMultilingualNeural"))
_FEWER_LANGUAGES = frozenset(
    "ar ca cs da de en es fi fr hi hu id it ja ko nb nl pl pt ru sv th tr "
    "zh".split())

# A standard voice ("de-DE-SeraphinaMultilingualNeural") or a released HD
# one ("en-US-Nova:DragonHDLatestNeural"; "HDOmni" is the newer kind). Not
# "HDV3", a preview Microsoft may take away, and not "HDFlash", which reads
# a few languages only.
_VOICE_NAME = re.compile(
    r"([a-z]{2,3})-[A-Z]{2}-(?:[A-Za-z]+|[A-Za-z]+:DragonHD(?:Omni)?Latest)"
    r"Neural")
_LANGUAGE = re.compile(r"[a-z]{2,3}")
_REGION = re.compile(r"[a-z][a-z0-9]{2,39}")


def is_voice(name):
    return bool(_VOICE_NAME.fullmatch(name or ""))


def is_region(name):
    """It becomes part of the address the text is sent to."""
    return bool(_REGION.fullmatch(name or ""))


def parse_voices(setting):
    """TTS_AZURE_VOICES, "cs=cs-CZ-AntoninNeural, sk=sk-SK-LukasNeural", as
    {language: voice}. Raises ValueError for anything else, also for a
    voice that can't say the language it is named for."""
    voices = {}
    for pair in filter(None, (p.strip() for p in (setting or "").split(","))):
        language, _, voice = (p.strip() for p in pair.partition("="))
        if not (_LANGUAGE.fullmatch(language) and is_voice(voice)
                and _says(voice, language)):
            raise ValueError(pair)
        voices[language] = voice
    return voices


def is_hd(voice):
    return ":" in voice


def model_of(voice):
    """The name *voice*'s requests are priced and recorded under."""
    return HD_MODEL if is_hd(voice) else MODEL


def _multilingual(voice):
    """An HD voice says every language too, under any home."""
    return is_hd(voice) or "Multilingual" in voice


def _says(voice, locale):
    """Whether *voice* can say *locale* ("cs-CZ") or a language ("cs")."""
    language = locale.split("-")[0]
    if _VOICE_NAME.fullmatch(voice).group(1) == language:
        return True
    if voice in _FEWER:
        return language in _FEWER_LANGUAGES
    return _multilingual(voice) and any(
        known.split("-")[0] == language for known in LOCALES)


# "Loore" is said like the English word "lore" (docs/SPEECH-AZURE.md, "The
# name"). In languages where those letters are read otherwise it is written
# so that they give the same sound; in all others as in English.
_NAME = re.compile(r"(?<![A-Za-z])loore(?![A-Za-z])", re.IGNORECASE)
_NAME_WITH_ENDING = re.compile(r"(?<![A-Za-z])(l)o(ore)", re.IGNORECASE)
_NAME_WRITTEN = {"cs": "Lór", "sk": "Lór", "de": "Lohr", "ja": "ロア"}


def say_name(text, locale):
    written = _NAME_WRITTEN.get((locale or "en-US").split("-")[0], "Lore")
    return _NAME_WITH_ENDING.sub(r"\1\2", _NAME.sub(written, text))


# ── The request's body ──────────────────────────────────────────────────

# What XML 1.0 can't hold, the control characters it discourages, and
# places in Unicode that are no characters.
_NOT_IN_XML = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x84\x86-\x9f\ud800-\udfff"
    "\ufdd0-\ufdef\ufffe\uffff"
    + "".join(f"{chr(plane * 0x10000 + 0xfffe)}{chr(plane * 0x10000 + 0xffff)}"
              for plane in range(1, 17)) + "]")
# Quotation marks mean nothing inside an element; they stood as they are in
# the test's requests too.
_ESCAPES = {ord("&"): "&amp;", ord("<"): "&lt;", ord(">"): "&gt;"}
_CHINESE_CHARACTER = re.compile(
    "[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]")


def xml_text(text):
    """*text* as the content of an XML element: no sign in it can open or
    close anything."""
    return _NOT_IN_XML.sub("", text).translate(_ESCAPES)


def ssml(said, voice, locale):
    """(the request's body, the characters it is billed for). *said*: the
    text as [(piece, its locale)], *locale* the text's own; None: the voice
    finds the language itself. Billed is all inside ``<voice>``, its marks
    included, a Chinese character twice (.../speech-service/text-to-speech,
    "Billable characters", 2026-12-16).

    The body's own language is the text's, and English when none was found:
    so the listening tests asked, also Seraphina, whose home is German. A
    voice of one language gets its own.

    Where the language changes every sentence is an ``<s>``: without it the
    words before a Czech quotation were read in Czech too (heard on
    2026-12-29)."""
    def named(words, its):
        words = xml_text(words)
        return f"<lang xml:lang='{its}'>{words}</lang>" if its else words
    if _multilingual(voice):
        whole = locale or "en-US"
        if len(said) > 1:
            inner = "".join(f"<s>{named(one.strip(), its)}</s>"
                            for piece, its in said for one in sentences(piece))
        else:
            inner = "".join(named(*one) for one in said)
    else:
        whole = "-".join(voice.split("-")[:2])
        inner = xml_text("".join(piece for piece, _its in said))
    body = ("<speak version='1.0' "
            "xmlns='http://www.w3.org/2001/10/synthesis' "
            "xmlns:mstts='https://www.w3.org/2001/mstts' "
            f"xml:lang='{whole}'><voice name='{voice}'>{inner}</voice>"
            "</speak>")
    return body, len(inner) + len(_CHINESE_CHARACTER.findall(inner))


# {language: its locale} for a code without a region, or with one that no
# voice has.
_USUAL = {**{locale.split("-")[0]: locale for locale in sorted(LOCALES)},
          **{name: locale for name, locale in _NAMES.items()
             if locale in LOCALES}}
_ALSO_CALLED = {"no": "nb", "nn": "nb", "tl": "fil", "iw": "he", "in": "id"}


def _locale_of(code):
    """The locale of a language as a mark names it ("cs", "pt-BR"); None
    for one that no voice has."""
    language, _, region = code.partition("-")
    language = _ALSO_CALLED.get(language, language)
    exact = f"{language}-{region}"
    return exact if exact in LOCALES else _USUAL.get(language)


def _heeded(marks, voice, locale):
    """Which of the text's *marks*, [(start, end, code)], the voice is told,
    as [(start, end, locale)]: every one, also around a single word (Peter,
    2026-12-29); it is then read as a sentence of its own. But for a language
    that is unknown or that *voice* can't say, and for the text's own: there
    the text is looked at as if it weren't marked."""
    told = []
    for start, end, code in marks:
        its = _locale_of(code)
        if its and _says(voice, its) and (
                its.split("-")[0] != (locale or "").split("-")[0]):
            told.append((start, end, its))
    return told


def in_languages(text, voice, locale, marks=()):
    """(the text's locale, [(piece, its locale)]) as *voice* reads *text*:
    the pieces in another language than *locale* apart, and "Loore" written
    for the language it stands in. *marks*: _heeded."""
    said = [(text, locale)]
    if _multilingual(voice):
        marked = _heeded(marks, voice, locale)
        found = passages(text, locale, marked)
        if locale is None:
            # Two languages in equal parts show none: the one with more of
            # the text. One alone leaves it to the voice, as without it.
            letters = {}
            for piece, its in found:
                letters[its] = letters.get(its, 0) + len(piece)
            letters.pop(None, None)
            if len(letters) > 1:
                locale = max(letters, key=letters.get)
                marked = _heeded(marks, voice, locale)
                found = passages(text, locale, marked)
        if locale is not None or marked:
            said = joined((piece, its if its and _says(voice, its) else locale)
                          for piece, its in found)
    return locale, [(say_name(piece, its), its) for piece, its in said]


# ── How long a text takes ───────────────────────────────────────────────
# INTRODUCED HEURISTIC. Seconds of sound per Latin letter: 0.057 (English)
# and 0.078 (Czech) with the default voice, 0.044 to 0.071 in English with
# the others (2026-12-29). A digit is a word. The other scripts' weights are the
# measurements of four macOS voices (fix/realtime-long-scripts); no Azure
# reading in them was made.
SECS_PER_LETTER = 0.066
DIGIT_EXTRA_LETTERS = 4
_SLOW_SCRIPTS = (
    (_CHINESE_CHARACTER, 2.6),
    (re.compile("[\u3041-\u3096\u30a1-\u30fa]"), 1.2),              # kana
    (re.compile("[\uac00-\ud7a3]"), 1.8),                           # Korean
    (re.compile("[\u1200-\u139f]"), 1.3),                           # Ethiopic
    (re.compile("[\u0620-\u06ff\u0900-\u109f\u1780-\u17ff]"), 0.4),
)
# A reading may take at most this many times the expected length (and
# FLOOR_SECS more: short texts are read slower).
MAX_MULTIPLE = 3.0

# Azure ends the sound of a request after ten minutes, and nothing in the
# answer says so (.../rest-text-to-speech, 2026-12-16).
CUT_AT_SECS = 600.0
# One request gets at most this much, so that a voice a third slower than
# expected still ends in time.
REQUEST_SECS = 400.0

# A line of dashes or dots is not said sign by sign.
_RUN_OF_SIGNS = re.compile(r"([^\w\s])\1{2,}")
_ENDS = re.compile(r"[.!?…։။](?=\s)|[。！？｡]|\n")


def expected_seconds(text):
    text = _RUN_OF_SIGNS.sub(r"\1", text)
    letters = len(text) + DIGIT_EXTRA_LETTERS * sum(map(str.isdigit, text))
    if not text.isascii():
        letters += sum(more * len(pattern.findall(text))
                       for pattern, more in _SLOW_SCRIPTS)
    return letters * SECS_PER_LETTER


def length_bounds(text):
    expected = expected_seconds(text)
    return expected * MIN_FRACTION, expected * MAX_MULTIPLE + FLOOR_SECS


def pieces(text, limit=None):
    """*text* cut into what one request may have: whole when it is short
    enough, else after a sentence, else at a space, else anywhere."""
    limit = REQUEST_SECS if limit is None else limit
    out = []
    while expected_seconds(text) > limit:
        # The longest beginning that fits.
        low, high = 1, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if expected_seconds(text[:middle]) <= limit:
                low = middle
            else:
                high = middle - 1
        ends = [m.end() for m in _ENDS.finditer(text[:low])]
        cut = ends[-1] if ends and ends[-1] > low // 2 else 0
        cut = cut or text.rfind(" ", low // 2, low) + 1 or low
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    return [piece for piece in out + [text] if piece]


def _unmarked(pieces):
    return " ".join(piece for piece, code in pieces if code is None)


def _marked(text):
    """(*text* as it can be sent, the marks in it: [(start, end,
    code)], the text without what they mark)."""
    out, length, marks = [], 0, []
    for piece, code in read_tags(text):
        piece = _NOT_IN_XML.sub("", piece)
        if not length:
            piece = piece.lstrip()
        if piece:
            out.append((piece, code))
            length += len(piece)
            if code:
                marks.append((length - len(piece), length, code))
    said = "".join(piece for piece, _code in out).rstrip()
    return said, marks, _unmarked(out)


def requests_of(said):
    """The [(piece, its locale)] of each request."""
    text = "".join(piece for piece, _its in said)
    until = 0
    for one in pieces(text):
        since = text.index(one, until)
        until = since + len(one)
        its_own, at = [], 0
        for piece, its in said:
            cut = piece[max(0, since - at):max(0, until - at)]
            at += len(piece)
            if cut:
                its_own.append((cut, its))
        yield joined(its_own)


# ── Errors ──────────────────────────────────────────────────────────────

class AzureError(Exception):
    """One request failed. *code* is this module's name for it, *status*
    the HTTP status. *again*: sending it once more can help; *busy*: after
    waiting."""

    def __init__(self, code, status=None, again=False, busy=False):
        super().__init__(
            f"{code}" + (f" (HTTP {status})" if status else ""))
        self.code = code
        self.status = status
        self.again = again
        self.busy = busy


class AzureSpeechFailed(Exception):
    """Every attempt at one part failed."""


# What the documentation says for each status. The answer's own words are
# never kept: they can quote the request.
_STATUS = {
    400: "bad_request", 401: "wrong_key_or_region", 403: "not_allowed",
    404: "not_found", 408: "timeout", 415: "wrong_content_type",
    429: "too_many_requests", 502: "bad_gateway", 503: "unavailable",
    504: "gateway_timeout"}

# What the service may answer for a voice it no longer has. The documentation
# doesn't say; a text it can't take gives 400 as well.
_MAYBE_THE_VOICE = (400, 403, 404)


def _error_of(status):
    # 429 is mostly a full service for this voice in this region, not the
    # account's limit; it says so for either.
    busy = status in (429, 503)
    return AzureError(_STATUS.get(status, "error"), status,
                      again=busy or status == 408 or status >= 500,
                      busy=busy)


def _check(text, pcm):
    """Raises AzureError (to be made again) for sound that can't be a whole
    reading of *text*. *pcm* as it came, before its finish."""
    seconds = len(pcm) / PCM_BYTES_PER_SEC
    if _silent(pcm):
        raise AzureError(f"silence: {seconds:.1f} s", again=True)
    if seconds >= CUT_AT_SECS - 1:
        raise AzureError(f"cut off at {seconds:.0f} s")
    shortest, longest = length_bounds(text)
    if not shortest <= seconds <= longest:
        raise AzureError(
            f"wrong_length: {seconds:.1f} s, expected {shortest:.1f} to "
            f"{longest:.1f}", again=True)
    longest_quiet, _inner, _tail = quiet_profile(pcm)
    if longest_quiet >= MAX_HOLE_SECS:
        raise AzureError(f"hole: {longest_quiet:.1f} s of quiet", again=True)


def _silent(pcm):
    import numpy as np
    return _voiced_db(
        np.frombuffer(pcm, dtype="<i2", count=len(pcm) // 2)) is None


# ── One part ────────────────────────────────────────────────────────────

@dataclass
class AzureReading(Reading):
    # The voice that read it: the price is the voice's.
    voice: str = None
    # The service answered with 200: from then on the request is paid,
    # whatever comes of it. ``chars`` are the billed ones.
    taken: bool = False


class Speaker:
    """The parts of one speech job over one HTTPS connection.

    *voices*: {language: voice} for languages that shall not have *voice*.
    *on_request(reading, accepted)* is called for every request that was
    answered with 200, also for one that is thrown away: it is paid.
    *stop*, when set (a live call), is asked while a part is received; True
    gives the part up (SpeechGivenUp).
    *before_request*, when set, is called right before every request, also
    before one that is sent again; it raises when the text may not be sent
    any more, and what it raises goes to the caller.
    *instead*: (voice, voices) to read with when the service refuses *voice*
    before it has read anything, as it does with one that was withdrawn;
    *on_voice_refused(voice)* is then called.
    *reply_text*, when set, returns the whole reply a part belongs to, or
    as much of it as is written; *earlier_texts* what stands before it, the
    nearest first. They are read for their language only and never sent."""

    stop = None
    before_request = None
    reply_text = None
    earlier_texts = None

    def __init__(self, api_key, region, voice, voices=None, base_url=None,
                 attempts=2, timeouts=None, on_request=None, transport=None,
                 clock=time.monotonic, sleep=time.sleep, instead=None,
                 on_voice_refused=None):
        # Loaded now, not between the sound's arrival and its finish.
        import numpy  # noqa: F401
        self.voice = voice
        self.voices = dict(voices or {})
        self._instead = instead
        self._on_voice_refused = on_voice_refused or (lambda voice: None)
        self._attempts = attempts
        self._timeouts = timeouts or Timeouts()
        self._on_request = on_request or (lambda reading, accepted: None)
        self._clock = clock
        self._sleep = sleep
        self._reply_voice = None
        self._language = None
        # (the earlier texts it was asked of, their language)
        self._conversation = None, None
        self._http = httpx.Client(
            base_url=base_url or f"https://{region}.tts.speech.microsoft.com",
            headers={"Ocp-Apim-Subscription-Key": api_key,
                     "User-Agent": USER_AGENT,
                     "Accept-Encoding": "identity"},
            timeout=httpx.Timeout(self._timeouts.idle,
                                  connect=self._timeouts.connect),
            # A call's next part can be a while away.
            limits=httpx.Limits(keepalive_expiry=60.0),
            transport=transport)

    # ── the connection ──────────────────────────────────────────────────
    def open(self):
        """Connect ahead (a live call): a question without a text opens the
        connection the first part then uses. Any answer will do."""
        self._http.head("/", timeout=5.0)

    def close(self):
        self._http.close()

    # ── language and voice ──────────────────────────────────────────────
    def choose(self, text, rest=None):
        """(locale or None, voice) for the part *text*: the part's own
        language, a short part's in its reply; what it quotes, and what is
        marked as another language (*rest*: the text without it), says one
        only when nothing else in the reply does."""
        own = text if rest is None else rest
        locale = None if is_short(own) else language_around_quotations(
            own, lambda: self._of_reply(own))
        if locale is None or self._reply_voice is None:
            of_reply = self._of_reply(own)
            locale = (locale or language_in(own, of_reply)
                      or language_of(text) or self._language
                      or self._of_conversation())
            if self._reply_voice is None:
                self._reply_voice = self._voice_of(of_reply or locale)
        self._language = locale or self._language
        voice = self._reply_voice
        if locale is not None and not _says(voice, locale):
            # The one reason to change it: this voice can't say this part.
            voice = self._voice_of(locale)
        return locale, voice

    def _of_reply(self, part):
        """The language of the reply *part* belongs to, as far as it is
        written; a short reply's in its conversation."""
        pieces = read_tags((self.reply_text() if self.reply_text is not None
                            else "") or part)
        rest = _unmarked(pieces)
        if is_short(rest):
            its = language_in(rest, self._of_conversation())
        else:
            its = language_around_quotations(rest, self._of_conversation)
        return its or language_of("".join(piece for piece, _its in pieces))

    def _of_conversation(self):
        """The language of what stands before the reply: that of the nearest
        text that shows one. A short one is looked at in what stands before
        it, so that is read too, and no more than needed."""
        if self._conversation[0] is not self.earlier_texts:
            locale, short = None, []
            for text in self.earlier_texts():
                if is_short(text):
                    short.append(text)
                else:
                    locale = language_of(text)
                    if locale:
                        break
            for text in reversed(short):
                locale = language_in(text, locale)
            self._conversation = self.earlier_texts, locale
        return self._conversation[1]

    def _voice_of(self, locale):
        return self.voices.get((locale or "").split("-")[0], self.voice)

    # ── speaking ────────────────────────────────────────────────────────
    def speak(self, text, mark=None):
        """The reading of *text* as finished PCM. Raises AzureSpeechFailed
        when no attempt gave one, SpeechGivenUp when *stop* said so."""
        text, marks, rest = _marked(plain_text(text))
        if not text:
            # Nothing a voice could say (a line of pictures).
            return Reading(pcm=b"\0" * (int(
                SAMPLE_RATE * (QUIET_BEFORE_SECS + QUIET_AFTER_SECS)) * 2))
        try:
            reading = self._read(text, marks, rest, mark)
        except AzureSpeechFailed as e:
            if self._instead is None or getattr(
                    e.__cause__, "status", None) not in _MAYBE_THE_VOICE:
                raise
            reading = self._read_instead(text, marks, rest, mark)
        # It can read: what is refused from now on isn't the voice, and a
        # reading keeps the voice it began with.
        self._instead = None
        return reading

    def _read_instead(self, text, marks, rest, mark):
        """The part once more with the voice that stands in. If that one is
        refused too, the voice wasn't the reason, and all is as it was."""
        refused = self.voice, self.voices
        self.voice, self.voices = self._instead
        self._reply_voice = None
        try:
            reading = self._read(text, marks, rest, mark)
        except BaseException:
            self.voice, self.voices = refused
            self._reply_voice = None
            raise
        self._on_voice_refused(refused[0])
        return reading

    def _read(self, text, marks, rest, mark):
        locale, voice = self.choose(text, rest)
        locale, said = in_languages(text, voice, locale, marks)
        readings = [self._speak_piece(one, voice, locale, mark if n == 0
                                      else None)
                    for n, one in enumerate(requests_of(said))]
        first = readings[0]
        if len(readings) > 1:
            first.pcm = b"".join(r.pcm for r in readings)
            first.chars = sum(r.chars for r in readings)
            first.total_s = sum(r.total_s for r in readings)
        return first

    def _speak_piece(self, said, voice, locale, mark):
        text = "".join(piece for piece, _its in said)
        body, billed = ssml(said, voice, locale)
        attempt = waited = 0
        while True:
            try:
                return self._attempt(text, body, billed, voice, mark)
            except AzureError as e:
                if e.busy and waited < len(BUSY_WAITS):
                    self._wait(BUSY_WAITS[waited])
                    waited += 1
                    continue
                attempt += 1
                if not e.again or attempt >= self._attempts:
                    raise AzureSpeechFailed(
                        f"Azure speech failed after {attempt + waited} "
                        f"attempt(s), {len(text)} characters; last: {e}"
                    ) from e
                logger.warning("Azure speech failed, sending it again "
                               "(attempt %s of %s, %s characters): %s",
                               attempt, self._attempts, len(text), e)

    def _wait(self, seconds):
        until = self._clock() + seconds
        while True:
            self._look_for_a_stop()
            left = until - self._clock()
            if left <= 0:
                return
            self._sleep(min(left, 0.25))

    def _look_for_a_stop(self):
        if self.stop is not None and self.stop():
            raise SpeechGivenUp()

    def _attempt(self, text, body, billed, voice, mark):
        reading = AzureReading(chars=billed, voice=voice)
        accepted = False
        try:
            self._receive(text, body, reading, mark)
            _check(text, reading.pcm)
            reading.pcm = finish(reading.pcm)
            accepted = True
            return reading
        finally:
            if reading.taken:
                self._on_request(reading, accepted)

    def _receive(self, text, body, reading, mark):
        started = self._clock()
        received = bytearray()
        t = self._timeouts
        # Sound of ten minutes is told apart by _check: it is not made again.
        longest = min(length_bounds(text)[1], CUT_AT_SECS + 5)
        self._look_for_a_stop()
        if self.before_request is not None:
            self.before_request()
        try:
            with self._http.stream(
                    "POST", "/cognitiveservices/v1",
                    headers={"Content-Type": "application/ssml+xml",
                             "X-Microsoft-OutputFormat": OUTPUT_FORMAT},
                    content=body.encode("utf-8")) as resp:
                if resp.status_code != 200:
                    raise _error_of(resp.status_code)
                reading.taken = True
                kind = resp.headers.get("content-type", "")
                if any(k in kind for k in ("json", "text", "xml")):
                    raise AzureError("no_audio", 200, again=True)
                for data in resp.iter_bytes():
                    if not received and data:
                        reading.first_audio_s = self._clock() - started
                        if mark is not None:
                            mark("tts_first_byte")
                    received += data
                    reading.pcm = received
                    self._look_for_a_stop()
                    elapsed = self._clock() - started
                    if elapsed >= t.cutoff or (
                            elapsed >= t.slow_check
                            and reading.seconds
                            < elapsed * t.slow_min_realtime):
                        raise AzureError(
                            f"slow: {reading.seconds:.1f} s of audio in "
                            f"{elapsed:.0f} s", again=True)
                    if reading.seconds > longest:
                        raise AzureError(
                            f"wrong_length: more than {longest:.1f} s",
                            again=True)
        except httpx.HTTPError as e:
            raise AzureError(type(e).__name__, again=True) from e
        reading.total_s = self._clock() - started
        if not received:
            # Also what a voice gives that can't say the text's language.
            raise AzureError("no_audio", 200, again=True)
        reading.pcm = bytes(received)
        if mark is not None:
            mark("tts_last_byte")
