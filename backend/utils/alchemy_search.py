"""A plain search in the text of a book's passages (Alchemical Mode,
A.230): the guide's tool find_in_book. It runs here, on the rows; nothing
leaves the server for it.

A phrase is found whatever its case, its kind of quotation marks and the
white space between its words. When no passage has the whole phrase, the
passages that hold most of its words come instead, the rarer words
counting more.
"""
import math
import re

# Heuristics.
MOST_FOUND = 10
LINE_CHARS = 240
WORDS_CHARS = 200

_QUOTES = str.maketrans({**dict.fromkeys("“”„‟«»″", '"'),
                         **dict.fromkeys("‘’‚‛′`´", "'")})
_WORD = re.compile(r"\w+(?:'\w+)*")


def _plain(text):
    """*text* in lower case with one kind of quotation marks, each
    character in its place (one whose lower case is longer stays)."""
    text = (text or "").translate(_QUOTES)
    lower = text.lower()
    if len(lower) == len(text):
        return lower
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in text)


def _phrase(words):
    parts = _plain(words).strip(" \t\r\n\"'.,;:!?").split()
    return re.compile(r"\s+".join(re.escape(p) for p in parts)) if parts \
        else None


def _distinct_words(words):
    found = dict.fromkeys(_WORD.findall(_plain(words)))
    return [w for w in found if len(w) > 2] or list(found)


def line_around(text, start, end):
    """The line of *text* that holds the characters *start* to *end*, cut
    to about LINE_CHARS around them, at spaces."""
    left = text.rfind("\n", 0, start) + 1
    right = text.find("\n", end)
    right = len(text) if right < 0 else right
    if right - left > LINE_CHARS:
        spare = max(0, LINE_CHARS - (end - start)) // 2
        low, high = max(left, start - spare), min(right, end + spare)
        if low > left:
            space = text.find(" ", low, start)
            low = space + 1 if space >= 0 else low
        if high < right:
            space = text.rfind(" ", end, high)
            high = space if space >= 0 else high
        return ("… " if low > left else "") + text[low:high].strip() + (
            " …" if high < right else "")
    return text[left:right].strip()


def matching_line(text, words):
    """The line of *text* with the phrase *words*, or the one with most of
    its words, or None when it has none of them."""
    plain, phrase = _plain(text), _phrase(words)
    match = phrase.search(plain) if phrase else None
    if match:
        return line_around(text, match.start(), match.end())
    wanted, best, span, at = set(_distinct_words(words)), 0, None, 0
    for line in plain.split("\n"):
        here = [m for m in _WORD.finditer(line) if m.group(0) in wanted]
        count = len({m.group(0) for m in here})
        if count > best:
            best, span = count, (at + here[0].start(), at + here[0].end())
        at += len(line) + 1
    return line_around(text, *span) if span else None


def find(texts, words):
    """The indexes in *texts* that answer *words*, at most MOST_FOUND: in
    their order those with the phrase; else those with at least half of its
    words, the best first."""
    phrase = _phrase(words)
    if phrase is None:
        return []
    plain = [_plain(t) for t in texts]
    whole = [i for i, t in enumerate(plain) if phrase.search(t)]
    if whole:
        return whole[:MOST_FOUND]
    wanted = _distinct_words(words)
    held = [set(_WORD.findall(t)) & set(wanted) for t in plain]
    weight = {}
    for word in wanted:
        count = sum(word in h for h in held)
        weight[word] = math.log(1 + len(plain) / count) if count else 0
    scored = [(-sum(weight[w] for w in h), i) for i, h in enumerate(held)
              if h and 2 * len(h) >= len(wanted)]
    return [i for _, i in sorted(scored)[:MOST_FOUND]]
