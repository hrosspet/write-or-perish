"""The letter page's preview cards and their pictures (first letters,
COHORT_V1): server data, never in git.

A link in a letter shows a small card on hover (who wrote the post, its
words, its date), and a "note" (words with a card that lead nowhere)
shows its own. Those cards name other people and carry their pictures
and posts, so they live in a directory on the server, LETTER_ASSETS_DIR
(default ``<repo root>/data/letter-assets``, git-ignored):

* ``previews.json``: ``{"links": {"<previewKey>": {entry}}, "notes":
  {"<name>": {entry}}}``. A link's key is its host and path as the web
  app's ``previewKey`` makes it (``x.com/someone/status/1``). An entry's
  fields are text (``site``, ``kind``, ``handle``, ``name``, ``title``,
  ``description``, ``text``, ``date``), pictures by file name
  (``avatar``, ``image``, ``quoted.avatar``), ``quoted`` (a quoted
  post: ``name``, ``handle``, ``date``, ``text``, ``avatar``) and, for a
  note, ``items`` (``before``, ``text``, ``after``, ``href``).
* the picture files, PNG, JPEG or WebP, named in the entries.

preview_table() reads the file (kept in memory until its mtime changes)
and answers it with each picture's name turned into the URL that serves
it; a missing or broken file is an empty table and the page works
without cards. picture_path() is the strict check for that URL: one
path segment, an allowed extension, inside the directory.
"""
import json
import logging
import os
import re
import threading

logger = logging.getLogger(__name__)

PREVIEWS_FILE = "previews.json"
PICTURE_EXTENSIONS = ("png", "jpg", "jpeg", "webp")
PICTURE_URL = "/api/letter-assets/pictures/"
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


def _picture_url(name):
    return PICTURE_URL + name if picture_name_ok(name) else None


def _texts(raw, fields):
    return {k: raw[k] for k in fields if isinstance(raw.get(k), str)}


def _entry(raw):
    """One card as the page gets it: the known text fields, pictures as
    URLs (a bad name is left out), a quoted post, a note's items (a link
    only when it is http or https). None for anything not an object."""
    if not isinstance(raw, dict):
        return None
    out = _texts(raw, _TEXT_FIELDS)
    for key in ("avatar", "image"):
        url = _picture_url(raw.get(key))
        if url:
            out[key] = url
    quoted = raw.get("quoted")
    if isinstance(quoted, dict):
        q = _texts(quoted, _QUOTED_TEXT_FIELDS)
        url = _picture_url(quoted.get("avatar"))
        if url:
            q["avatar"] = url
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


def preview_table(config):
    """The cards for the letter page: {"links": {...}, "notes": {...}},
    read from previews.json once and again whenever the file changes.
    Empty when the file is missing or can't be read as such a table."""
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
    try:
        with open(path, encoding="utf-8") as f:
            table = _table(json.load(f))
    except (OSError, ValueError):
        logger.warning("Letter previews at %s could not be read; the page "
                       "shows no cards", path, exc_info=True)
        table = EMPTY
    with _lock:
        _cached.update(path=path, mtime=mtime, table=table)
    return table
