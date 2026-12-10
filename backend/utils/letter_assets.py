"""The letter page's preview cards and their pictures (first letters,
COHORT_V1): server data, never in git, and served per letter.

A link in a letter shows a small card on hover (who wrote the post, its
words, its date), and a "note" (words with a card that lead nowhere)
shows its own. Those cards name other people and carry their pictures
and posts, so they live in a directory on the server, LETTER_ASSETS_DIR
(default ``<repo root>/data/letter-assets``, git-ignored):

* ``previews.json``: ``{"links": {"<previewKey>": {entry}}, "notes":
  {"<name>": {entry}}}``. A link's key is its host and path as the web
  app's ``previewKey`` makes it (``x.com/someone/status/1``; preview_key
  here makes the same). An entry's fields are text (``site``, ``kind``,
  ``handle``, ``name``, ``title``, ``description``, ``text``, ``date``),
  pictures by file name (``avatar``, ``image``, ``quoted.avatar``),
  ``quoted`` (a quoted post: ``name``, ``handle``, ``date``, ``text``,
  ``avatar``) and, for a note, ``items`` (``before``, ``text``, ``after``,
  ``href``).
* the picture files, PNG, JPEG or WebP, named in the entries.

The table covers every letter, and a card can tell who was invited, so
it is never served whole: cards_for() gives one letter's caller only the
entries whose links and notes occur in the parts of that letter the
caller may read (routes/letter_cards.py), with each picture's name turned
into a URL under that letter. preview_table() reads the file (kept in
memory until its mtime changes); a missing, oversized or broken file is
an empty table and the page works without cards. picture_path() is the
strict check for a picture's file: one path segment, an allowed
extension, inside the directory.
"""
import json
import logging
import os
import re
import threading
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

PREVIEWS_FILE = "previews.json"
# The largest previews.json read; a bigger one is treated as missing (a
# hand-written table of a few dozen cards is a few kilobytes).
MAX_PREVIEWS_BYTES = 1_000_000
PICTURE_EXTENSIONS = ("png", "jpg", "jpeg", "webp")
# A picture's file name: one path segment of letters, digits, dot,
# underscore and dash, starting with a letter or digit, at most 128
# characters, ending in an allowed extension.
_PICTURE_NAME = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]{0,122}\.(?:png|jpg|jpeg|webp)$",
    re.IGNORECASE)
_TEXT_FIELDS = ("site", "kind", "handle", "name", "title", "description",
                "text", "date")
_QUOTED_TEXT_FIELDS = ("name", "handle", "date", "text")
_ITEM_FIELDS = ("before", "text", "after")
_HREF = re.compile(r"^https?://", re.IGNORECASE)
# A web address in a letter's markdown (a link's target, an autolink, a
# bare address), up to the characters that end one there.
_URL_IN_TEXT = re.compile(r"https?://[^\s<>()\[\]\"'`]+", re.IGNORECASE)
# A note in a letter: a link to "#note-<name>" (the web app's NOTE_HREF).
_NOTE_IN_TEXT = re.compile(r"#note-([^\s<>()\[\]\"'`]+)")
EMPTY = {"links": {}, "notes": {}}

_lock = threading.Lock()
_cached = {"path": None, "mtime": None, "table": EMPTY}


def assets_dir(config):
    return config.get("LETTER_ASSETS_DIR") or ""


def picture_name_ok(name):
    return (isinstance(name, str) and ".." not in name
            and bool(_PICTURE_NAME.match(name)))


def picture_path(config, name):
    """The absolute path of the picture *name* in the assets directory,
    or None: a name that is not one plain file name with an allowed
    extension, a path that leaves the directory once links are resolved,
    or no such file."""
    root = assets_dir(config)
    if not root or not picture_name_ok(name):
        return None
    base = os.path.realpath(root)
    path = os.path.realpath(os.path.join(base, name))
    if os.path.dirname(path) != base or not os.path.isfile(path):
        return None
    return path


def _texts(raw, fields):
    return {k: raw[k] for k in fields if isinstance(raw.get(k), str)}


def _picture(raw):
    return raw if picture_name_ok(raw) else None


def _entry(raw):
    """One card as stored: the known text fields, pictures by file name
    (a bad name is left out), a quoted post, a note's items (a link only
    when it is http or https). None for anything not an object."""
    if not isinstance(raw, dict):
        return None
    out = _texts(raw, _TEXT_FIELDS)
    for key in ("avatar", "image"):
        name = _picture(raw.get(key))
        if name:
            out[key] = name
    quoted = raw.get("quoted")
    if isinstance(quoted, dict):
        q = _texts(quoted, _QUOTED_TEXT_FIELDS)
        name = _picture(quoted.get("avatar"))
        if name:
            q["avatar"] = name
        out["quoted"] = q
    items = raw.get("items")
    if isinstance(items, list):
        out["items"] = []
        for item in items:
            if not isinstance(item, dict) or not isinstance(
                    item.get("text"), str):
                continue
            i = _texts(item, _ITEM_FIELDS)
            href = item.get("href")
            if isinstance(href, str) and _HREF.match(href):
                i["href"] = href
            out["items"].append(i)
    return out


def _table(data):
    if not isinstance(data, dict):
        return EMPTY
    out = {}
    for part in ("links", "notes"):
        raw = data.get(part)
        entries = {}
        if isinstance(raw, dict):
            for key, value in raw.items():
                entry = _entry(value)
                if isinstance(key, str) and entry is not None:
                    entries[key] = entry
        out[part] = entries
    return out


def _read(path):
    """The table in *path*, or EMPTY when it is too large or can't be
    read and checked as one (any failure: an unreadable file, bad JSON,
    nesting too deep for the parser)."""
    try:
        if os.path.getsize(path) > MAX_PREVIEWS_BYTES:
            logger.warning("Letter previews at %s are larger than %d bytes; "
                           "the page shows no cards", path,
                           MAX_PREVIEWS_BYTES)
            return EMPTY
        with open(path, encoding="utf-8") as f:
            return _table(json.load(f))
    except Exception:  # noqa: BLE001 - no cards, never an error page
        logger.warning("Letter previews at %s could not be read; the page "
                       "shows no cards", path, exc_info=True)
        return EMPTY


def preview_table(config):
    """Every card ({"links", "notes"}, pictures by file name), read from
    previews.json once and again whenever the file changes. Empty when
    the file is missing, too large, or can't be read as such a table.
    Never served whole (cards_for)."""
    root = assets_dir(config)
    path = os.path.join(root, PREVIEWS_FILE) if root else None
    try:
        mtime = os.stat(path).st_mtime if path else None
    except OSError:
        mtime = None
    if mtime is None:
        return EMPTY
    with _lock:
        if _cached["path"] == path and _cached["mtime"] == mtime:
            return _cached["table"]
    table = _read(path)
    with _lock:
        _cached.update(path=path, mtime=mtime, table=table)
    return table


def preview_key(href):
    """The table's key for a link, as the web app's previewKey makes it:
    host without "www."/"mobile.", twitter.com as x.com, the path
    without a trailing slash, no query or fragment; X's paths in lower
    case. None for anything but an http(s) address."""
    try:
        url = urlsplit(href)
    except ValueError:
        return None
    if url.scheme.lower() not in ("http", "https") or not url.hostname:
        return None
    host = re.sub(r"^(www|mobile)\.", "", url.hostname.lower())
    if host == "twitter.com":
        host = "x.com"
    path = url.path.rstrip("/")
    if host == "x.com":
        path = path.lower()
    return f"{host}{path}"


def _keys_and_notes(texts):
    keys, notes = set(), set()
    for text in texts:
        if not text:
            continue
        for match in _URL_IN_TEXT.finditer(text):
            # A bare address ends before the sentence's own punctuation.
            key = preview_key(match.group(0).rstrip(".,;:!?*_~"))
            if key:
                keys.add(key)
        notes.update(_NOTE_IN_TEXT.findall(text))
    return keys, notes


def _with_urls(entry, picture_url):
    out = dict(entry)
    for key in ("avatar", "image"):
        if key in out:
            out[key] = picture_url(out[key])
    if "quoted" in out:
        quoted = dict(out["quoted"])
        if "avatar" in quoted:
            quoted["avatar"] = picture_url(quoted["avatar"])
        out["quoted"] = quoted
    return out


def cards_for(table, texts, picture_url=None):
    """The cards of the links and notes that occur in *texts* (the parts
    of one letter its caller may read), {"links", "notes"}; nothing else
    of the table. With *picture_url* (a file name -> its URL), pictures
    are URLs; without it, file names."""
    keys, notes = _keys_and_notes(texts)
    links = {k: e for k, e in table["links"].items() if k in keys}
    found = {n: e for n, e in table["notes"].items() if n in notes}
    if picture_url is not None:
        links = {k: _with_urls(e, picture_url) for k, e in links.items()}
        found = {n: _with_urls(e, picture_url) for n, e in found.items()}
    return {"links": links, "notes": found}


def picture_names(cards):
    """The picture file names *cards* (cards_for without URLs) name."""
    names = set()
    for entry in list(cards["links"].values()) + list(
            cards["notes"].values()):
        names.update(entry[k] for k in ("avatar", "image") if k in entry)
        if "avatar" in entry.get("quoted", {}):
            names.add(entry["quoted"]["avatar"])
    return names
