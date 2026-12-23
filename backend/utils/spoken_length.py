"""How long a text takes to say, by the script it is written in.

A character of Chinese is a syllable, a letter of the Latin alphabet a
sound: read aloud, 350 Chinese characters take as long as 1,250 letters.
Every estimate made from a number of characters (how long a reading of a
part may last, how much text one part may hold, when the next part has to
be cut) therefore counts letters: a character of another script counts as
the number of Latin letters that take as long to say. A text in the Latin,
Cyrillic or Greek alphabet counts its characters, as before.

INTRODUCED HEURISTIC, the numbers (2026-12-23): seconds per character of
the same invented text read by the same four macOS voices in English,
Chinese, Japanese and Korean, and by one voice each in the other languages,
against English; and one short reading each in Chinese, Japanese, Korean,
Thai and Arabic by gpt-realtime-2.1-mini. In letters per character:

            macOS voices   the model    used
  Chinese   3.3 - 4.5      3.7          3.6
  Japanese  2.9 - 3.3      2.5          kana 2.2, kanji 3.6 (2.6 mixed)
  Korean    2.4 - 2.8      2.3          2.8 a syllable, spaces 1
  Thai      1.9            1.3          1.4
  Arabic    2.4            1.3 or more  1.5
  Hebrew    1.6            -            1.2
  Hindi     1.7            -            1.3
  Tamil     1.3            -            1.3
  (German 1.1 - 1.2, Czech 1.4, Russian 1.4, Greek 1.2, Vietnamese 1.4: 1)

The single voices are slower than the English one they are compared with
(Czech 1.4, where the model reads at the English pace), so the numbers
used are below theirs. Ethiopic, Lao, Khmer and Burmese are not measured:
taken by what a character stands for. The limits built on these numbers
leave 0.6 to 1.8 times the expected length.
"""
import re

_HAN = ("\u2e80-\u2fdf\u3005-\u3007\u3021-\u3029\u3400-\u4dbf"
        "\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003ffff")
_KANA = "\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fc-\u30ff\u31f0-\u31ff" \
        "\uff66-\uff9d"
_HANGUL = "\uac00-\ud7a3"
# Thai, Lao, Burmese, Khmer: words are not divided by spaces. Their vowel
# signs above and below the line count one each, as separators do.
_SOUTHEAST = "\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff"

# (characters, letters each one counts as). Punctuation of a script counts
# as its letters do: a pause takes as long.
_SCRIPTS = tuple((re.compile(f"[{chars}]"), weight) for chars, weight in (
    (_HAN, 3.6),
    (_KANA, 2.2),
    (_HANGUL, 2.8),
    (_SOUTHEAST, 1.4),
    # Arabic, also Persian and Urdu: short vowels are not written.
    ("\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufefc", 1.5),
    ("\u0590-\u05ff\ufb1d-\ufb4f", 1.2),     # Hebrew
    ("\u0900-\u0dff", 1.3),                  # the scripts of India
    ("\u1200-\u139f\u2d80-\u2ddf", 2.3),     # Ethiopic: syllables
))
_OTHER_SCRIPTS = re.compile(
    "[" + "".join(p.pattern[1:-1] for p, _ in _SCRIPTS) + "]")
# Scripts written without spaces between words (and Korean, whose spaces
# two writers set differently): the unit to compare is the character.
UNSPACED = re.compile(f"[{_HAN}{_KANA}{_HANGUL}{_SOUTHEAST}]")
# Vowel points of Arabic and Hebrew: written now and then, said always.
_POINTS = re.compile("[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7"
                     "\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06dc"
                     "\u06df-\u06e8\u06ea-\u06ed]")


def without_points(text):
    return _POINTS.sub("", text)


def letters_of(char):
    """How many Latin letters take as long to say as *char*."""
    if char < "\u0590":
        return 1
    for pattern, weight in _SCRIPTS:
        if pattern.match(char):
            return weight
    return 1


def extra_letters(text):
    """What *text* counts beyond one letter a character: 0 for alphabets."""
    if text.isascii() or not _OTHER_SCRIPTS.search(text):
        return 0
    return sum((weight - 1) * len(pattern.findall(text))
               for pattern, weight in _SCRIPTS)


def spoken_length(text):
    """The number of Latin letters that take as long to say as *text*:
    its number of characters, for a text in an alphabet."""
    return len(text) + extra_letters(text)


def reach(text, letters):
    """How many characters of *text*, from its start, take at most as long
    to say as *letters* letters (at least one, for any room at all). Looks
    at no more of *text* than could fit."""
    most = int(letters)
    if letters <= 0:
        return 0
    if len(text) <= most and spoken_length(text) <= letters:
        return len(text)
    head = text[:max(most, 1)]
    if not extra_letters(head):
        return len(head)
    said = 0
    for i, char in enumerate(head):
        said += letters_of(char)
        if said > letters:
            return max(i, 1)
    return len(head)


# ── Where such a text may be cut ────────────────────────────────────────

# A space or a new line has to follow these: Latin, Hindi, Arabic, Urdu.
SENTENCE_ENDS = ".!?।؟۔"
# The full-width marks end a sentence or a clause without a space after.
WIDE_SENTENCE_ENDS = "。！？｡"
WIDE_CLAUSE_ENDS = "，、；："
WIDE_CLOSING = "」』”’）】》〉" + WIDE_SENTENCE_ENDS
# How many of these may stay with a sentence that ends right at a limit:
# they take no time to say. A longer row of them is cut at the limit.
CLOSING_ROOM = 4


def past_wide_end(text, i, most):
    """The index just past the sentence that ends with the full-width mark
    at *i*, its closing quotation marks and brackets included, as far as
    *most*; 0 when there is no such mark at *i*."""
    if text[i] not in WIDE_SENTENCE_ENDS:
        return 0
    i += 1
    while i < min(most, len(text)) and text[i] in WIDE_CLOSING:
        i += 1
    return i


def clause_or_space(text, max_chars, spaces=" "):
    """Index just past the last space within *max_chars*; 0 when there is
    none. In a script without spaces, just past the last full-width end of
    a sentence, else of a clause, or a space; the few such places there
    are can be far from the limit, and one in the first half is not
    used."""
    chunk = text[:max_chars]
    best = max(chunk.rfind(mark) for mark in spaces) + 1
    if not UNSPACED.search(chunk):
        return best
    sentence = max(chunk.rfind(mark) for mark in WIDE_SENTENCE_ENDS)
    if sentence + 1 >= max_chars / 2:
        return past_wide_end(text, sentence, max_chars + CLOSING_ROOM)
    best = max([best] + [chunk.rfind(m) + 1 for m in WIDE_CLAUSE_ENDS])
    return best if best >= max_chars / 2 else 0
