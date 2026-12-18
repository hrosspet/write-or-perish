"""Twitter/X archive parsing that stays flat in memory, plus a per-user
on-disk stash between the analyze and confirm steps of the import.

Why this exists: ``data/tweets.js`` for a heavy account is a single JSON
array of 60k+ objects. ``json.loads`` of the whole thing materialises
every entry at once (hundreds of MB for a 25 MB file), and the old
analyze endpoint then echoed all of it back to the browser (23 MB) only
so the confirm step could POST the same list back up. That combination
OOM-killed the 512 MB staging backend on the first large archive.

Now analyze walks the array one element at a time with
``json.JSONDecoder.raw_decode`` (peak memory ≈ the decoded text plus one
tweet), writes the compact per-tweet rows it needs as JSON lines under
the shared ``data/`` volume, and hands the browser an opaque token. The
confirm step passes the token back and the Celery worker streams the
rows off disk.

The stash lives under ``<AUDIO_STORAGE_PATH>/../imports/<user_id>/`` —
the same ``data/`` volume the audio files use, which is the one path
that is shared between the web and worker containers in every
deployment. Files are removed when the import finishes and swept when
older than STASH_TTL regardless.
"""
import io
import json
import os
import pathlib
import re
import secrets
import time
import zipfile

from backend.utils import archive_limits, run_locks

STASH_ROOT = pathlib.Path(
    os.environ.get("AUDIO_STORAGE_PATH", "data/audio")
).resolve().parent / "imports"
STASH_TTL_SECONDS = 24 * 3600
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def approximate_token_count(text):
    """~4 chars per token — the same heuristic the import routes use."""
    return len(text or "") // 4


class TwitterArchiveError(ValueError):
    """User-facing archive problem (missing/unparseable tweets.js)."""


CHUNK_CHARS = 1 << 20  # 1M characters per read while streaming tweets.js

# ── Limits on one archive (heuristics, listed in the PR) ──────────────────
# Unpacked size of tweets.js. A real one is about 1.7 KB a tweet (the
# owner's: 7.4 MB for 4,400 tweets), so 1 GB is about 600,000 tweets,
# more than all but a handful of accounts ever wrote.
MAX_TWEETS_JS_BYTES = 1024 * 1024 * 1024
# Tweets (rows) one archive stashes for its import: above the 600,000 the
# byte limit allows for real tweets.
MAX_TWEET_ROWS = 1_000_000
# Characters of one element of tweets.js. A real tweet with its entities
# is a few KB.
MAX_TWEET_ELEMENT_CHARS = 1024 * 1024
# Bytes of one stash (the compact rows written for the confirm): a real
# row is about 350 bytes, so this holds well over MAX_TWEET_ROWS of them.
MAX_STASH_BYTES = 512 * 1024 * 1024
# Characters of a tweet's date kept (rows and sort keys). The export's
# dates are 30 ("Wed Aug 26 08:17:00 +0000 2026").
MAX_CREATED_AT_CHARS = 64

MSG_ARCHIVE_TOO_LARGE = (
    "This archive holds more than Loore imports at once. Please contact "
    "us if it is your own X export.")
MSG_ARCHIVE_UNSUPPORTED = (
    "tweets.js in this zip is compressed in a way Loore can't read. Please "
    "upload the original Twitter/X data export.")


def open_tweets_js(zip_source):
    """Return (ZipFile, text stream) for ``data/tweets.js`` inside an export
    zip; the caller closes the ZipFile. Raises TwitterArchiveError when
    the archive is invalid, has no tweets.js, or is past the limits
    above (the stream raises it while it is read)."""
    try:
        zf = archive_limits.open_zip(zip_source)
    except zipfile.BadZipFile:
        raise TwitterArchiveError("Invalid zip file")
    except archive_limits.ArchiveTooLarge:
        raise TwitterArchiveError(MSG_ARCHIVE_TOO_LARGE)
    for info in zf.infolist():
        name = info.filename
        if name == "data/tweets.js" or name.endswith("/data/tweets.js"):
            try:
                archive_limits.check_member(info)
            except archive_limits.UnsupportedMember:
                zf.close()
                raise TwitterArchiveError(MSG_ARCHIVE_UNSUPPORTED)
            raw = _TweetsJsReader(zf.open(info), MAX_TWEETS_JS_BYTES)
            return zf, io.TextIOWrapper(
                io.BufferedReader(raw, buffer_size=CHUNK_CHARS),
                encoding="utf-8")
    zf.close()
    raise TwitterArchiveError(
        "Could not find data/tweets.js in the zip archive. "
        "Please upload the original Twitter/X data export."
    )


class _TweetsJsReader(archive_limits.BoundedReader):
    """tweets.js read within MAX_TWEETS_JS_BYTES; past it, the message
    the analyze step shows."""

    def readinto(self, buf):
        try:
            return super().readinto(buf)
        except archive_limits.ArchiveTooLarge:
            raise TwitterArchiveError(MSG_ARCHIVE_TOO_LARGE)


def read_tweets_js(zip_source):
    """Whole ``data/tweets.js`` as text (small archives / tests)."""
    zf, stream = open_tweets_js(zip_source)
    with zf:
        return stream.read()


def iter_tweets_js(text):
    """Yield tweets from an in-memory tweets.js string."""
    return iter_tweets_stream(io.StringIO(text))


def iter_tweets_stream(stream):
    """Yield one tweet dict per element of ``window.YTD.tweets.part0 =
    [...]`` while reading ``stream`` in CHUNK_CHARS pieces, so memory is
    bounded by the chunk size plus one tweet — not the file.

    Entries are ``{"tweet": {...}}`` in native exports; the wrapper is
    unwrapped here. Raises TwitterArchiveError on a malformed file.
    """
    decoder = json.JSONDecoder()
    buf = stream.read(CHUNK_CHARS)
    eof = len(buf) < CHUNK_CHARS
    # Header is "window.YTD.tweets.part0 = [" — keep reading until the
    # array opens (or give up at EOF / an implausibly long preamble).
    while True:
        start = buf.find("[", buf.find("=") if "=" in buf else 0)
        if start >= 0:
            break
        if eof or len(buf) > 4096:
            raise TwitterArchiveError("Could not parse tweets.js — unexpected format.")
        more = stream.read(CHUNK_CHARS)
        eof = len(more) < CHUNK_CHARS
        buf += more
    buf = buf[start + 1:]
    pos = 0
    while True:
        while pos < len(buf) and buf[pos] in " \t\r\n,":
            pos += 1
        if pos >= len(buf) or buf[pos] != "]":
            try:
                entry, end = decoder.raw_decode(buf, pos)
            except json.JSONDecodeError as e:
                if eof:
                    raise TwitterArchiveError(f"Failed to parse tweets JSON: {e}")
                if len(buf) - pos > MAX_TWEET_ELEMENT_CHARS:
                    # Longer than any tweet, or not JSON from here on:
                    # nothing past it is read.
                    raise TwitterArchiveError(
                        "Could not parse tweets.js — unexpected format.")
                # Element (or the whitespace after it) may be cut off by the
                # chunk boundary: drop what's consumed, read more, retry.
                more = stream.read(CHUNK_CHARS)
                eof = len(more) < CHUNK_CHARS
                buf = buf[pos:] + more
                pos = 0
                continue
            yield entry.get("tweet", entry) if isinstance(entry, dict) else entry
            pos = end
            continue
        return


def _date_text(created_at):
    """A row's date as text of at most MAX_CREATED_AT_CHARS characters
    ("" when it is not text): the analyze step keeps one sort key per row
    in memory, so its size must not depend on the archive."""
    if not isinstance(created_at, str):
        return ""
    return created_at[:MAX_CREATED_AT_CHARS]


def compact_row(tweet):
    """The subset of a raw tweet the import needs, or None for retweets."""
    full_text = tweet.get("full_text", "") or ""
    if full_text.startswith("RT @"):
        return None
    return {
        "id_str": tweet.get("id_str", "") or "",
        "full_text": full_text,
        "created_at": _date_text(tweet.get("created_at")),
        "is_reply": bool(tweet.get("in_reply_to_status_id_str")),
        "in_reply_to_screen_name": tweet.get("in_reply_to_screen_name"),
        "favorite_count": int(tweet.get("favorite_count", 0) or 0),
        "retweet_count": int(tweet.get("retweet_count", 0) or 0),
        "token_count": approximate_token_count(full_text),
    }


def analyze_archive(zip_source):
    """Small-archive convenience: rows (sorted by created_at) + summary,
    all in memory. The import route uses analyze_archive_to_stash."""
    zf, stream = open_tweets_js(zip_source)
    rows, skipped = [], 0
    with zf:
        tweets = list(iter_tweets_stream(stream))
    for tweet in tweets:
        row = compact_row(tweet)
        if row is None:
            skipped += 1
        else:
            rows.append(row)
    rows.sort(key=lambda r: _sort_key(r["created_at"]))
    return rows, _summarize(rows, skipped)


def analyze_archive_to_stash(zip_source, path):
    """Walk an export once and write its compact rows to ``path`` sorted
    by created_at, holding only one read chunk plus one tweet at a time.

    Two passes on disk: rows go to ``<path>.unsorted`` as they stream by
    (remembering just (sort_key, offset, length) per row), then are
    copied into ``path`` in order via seek. Peak memory is therefore
    independent of the number of tweets except for the index tuples.

    Held to MAX_TWEET_ROWS rows and MAX_STASH_BYTES written (and, while
    reading, to the limits of open_tweets_js); past them
    TwitterArchiveError. ``<path>.unsorted`` is removed however this
    ends, and ``path`` too when it fails.

    Returns the summary dict for the confirm dialog.
    """
    zf, stream = open_tweets_js(zip_source)
    tmp = pathlib.Path(str(path) + ".unsorted")
    index = []  # (sort_key, offset, length)
    counts = {"total": 0, "originals": 0, "skipped": 0,
              "tokens": 0, "original_tokens": 0, "size": 0}
    written = 0
    done = False
    try:
        with zf, open(tmp, "wb") as f:
            for tweet in iter_tweets_stream(stream):
                row = compact_row(tweet)
                if row is None:
                    counts["skipped"] += 1
                    continue
                line = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
                written += len(line)
                if (counts["total"] >= MAX_TWEET_ROWS
                        or written > MAX_STASH_BYTES):
                    raise TwitterArchiveError(MSG_ARCHIVE_TOO_LARGE)
                index.append((_sort_key(row["created_at"]), f.tell(), len(line)))
                f.write(line)
                counts["total"] += 1
                counts["tokens"] += row["token_count"]
                counts["size"] += len(row["full_text"].encode("utf-8"))
                if not row["is_reply"]:
                    counts["originals"] += 1
                    counts["original_tokens"] += row["token_count"]
        index.sort(key=lambda t: t[0])
        with open(tmp, "rb") as src, open(path, "wb") as dst:
            for _, offset, length in index:
                src.seek(offset)
                dst.write(src.read(length))
        done = True
    finally:
        stash_delete(tmp)
        if not done:
            stash_delete(path)
    return {
        "total_tweets": counts["total"],
        "original_count": counts["originals"],
        "reply_count": counts["total"] - counts["originals"],
        "skipped_retweets": counts["skipped"],
        "total_tokens": counts["tokens"],
        "original_tokens": counts["original_tokens"],
        "total_size": counts["size"],
    }


def _summarize(rows, skipped_retweets):
    originals = [r for r in rows if not r["is_reply"]]
    return {
        "total_tweets": len(rows),
        "original_count": len(originals),
        "reply_count": len(rows) - len(originals),
        "skipped_retweets": skipped_retweets,
        "total_tokens": sum(r["token_count"] for r in rows),
        "original_tokens": sum(r["token_count"] for r in originals),
        "total_size": sum(len(r["full_text"].encode("utf-8")) for r in rows),
    }


def _sort_key(created_at):
    """Chronological key for the export's 'Wed Aug 26 08:17:00 +0000 2026'
    strings; falls back to the text (at most MAX_CREATED_AT_CHARS of it)
    when unparseable."""
    from datetime import datetime
    try:
        return (0, datetime.strptime(created_at, "%a %b %d %H:%M:%S %z %Y").timestamp())
    except (ValueError, TypeError):
        return (1, _date_text(created_at))


# ---- stash ----------------------------------------------------------------

def _user_dir(user_id):
    return STASH_ROOT / str(int(user_id))


def stash_path(user_id, token):
    """Path for a token, or None when the token is malformed (never
    trust it into a filesystem path)."""
    if not token or not _TOKEN_RE.match(token):
        return None
    return _user_dir(user_id) / f"{token}.jsonl"


def stash_new(user_id):
    """Allocate a fresh (token, path) for a user; sweeps expired files."""
    sweep_expired()
    d = _user_dir(user_id)
    d.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(24)
    return token, stash_path(user_id, token)


def stash_write(user_id, rows):
    """Write rows as JSON lines; returns the token."""
    token, path = stash_new(user_id)
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False))
            f.write("\n")
    return token


# Where a stash's tweets came from, when not the person's own archive
# upload: a file next to it holding one word. Written by the server only
# (a client names a stash by its token and can never write one), so the
# import reads the entries' provenance from it, never from a request.
_SOURCE_SUFFIX = ".source"
_SOURCE_RE = re.compile(r"^[a-z_]{1,32}$")


# How the read behind a fetched stash went (own_tweets.analyze): a small
# JSON object next to it, written by the server only, which the import
# job reads once the import has finished (own_tweets.record_full_read).
_READ_SUFFIX = ".read"


def stash_rows(user_id, rows, source=None, read=None):
    """Write *rows* (compact rows, already in import order) as a new stash
    and, with *source*, the file that names where they came from; with
    *read* (a dict of plain values), the file that says how the read went.
    Returns (token, path)."""
    if source is not None and not _SOURCE_RE.match(source):
        raise ValueError(f"Bad stash source {source!r}")
    token, path = stash_new(user_id)
    # The source first: a stash never exists without it, even for a moment.
    if source is not None:
        pathlib.Path(str(path) + _SOURCE_SUFFIX).write_text(source)
    if read is not None:
        pathlib.Path(str(path) + _READ_SUFFIX).write_text(json.dumps(read))
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False))
            f.write("\n")
    return token, path


def stash_source(path):
    """The source a stash was written with (stash_rows), or None for the
    person's own archive upload (analyze_archive_to_stash writes none)."""
    try:
        text = pathlib.Path(str(path) + _SOURCE_SUFFIX).read_text().strip()
    except OSError:
        return None
    return text if _SOURCE_RE.match(text) else None


def stash_read(path):
    """The dict stash_rows wrote as *read*, or None (none written, or not
    readable)."""
    try:
        value = json.loads(pathlib.Path(str(path) + _READ_SUFFIX).read_text())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def stash_iter(path):
    """Yield rows from a stash file, one at a time."""
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


def stash_count(path):
    with open(path, encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def stash_delete(path):
    """Remove a stash file and the files naming its source and its read,
    if any."""
    for name in (path, str(path) + _SOURCE_SUFFIX, str(path) + _READ_SUFFIX):
        try:
            os.remove(name)
        except FileNotFoundError:
            pass


# ---- one import per account ------------------------------------------------
#
# A confirm queues the import job and takes the account's key (a run lock in
# Redis, utils/run_locks) for it; the job refreshes the key after every batch
# and frees it when it ends. While the key is held, another confirm of the
# same archive answers with the job's id and one of another archive is
# refused. The key's value is "<task id>:<import token>".

IMPORT_LOCK_KEY = "loore:twitter_import:{user_id}"
# ── Heuristics (named here, listed in the PR) ─────────────────────────────
# A confirmed import waits for the one heavy-job slot (utils/heavy_slot),
# behind other accounts' heavy jobs; its key holds the account this long
# before the job starts. A job still waiting after it lets another confirm
# through, which then waits for the same slot (and a second import of the
# same archive skips what the first created); a job whose message was lost
# holds the account no longer than this.
IMPORT_QUEUED_TTL = 30 * 60
# Once running, the job refreshes its key every IMPORT_BEAT_SECONDS from a
# thread, whatever step it is in; a job that was stopped frees the account
# IMPORT_RUNNING_TTL after its last beat, and a confirm frees it at once
# when Celery says the job ended, or when it started and has not beaten
# for three beats (run_locks.job_over).
IMPORT_RUNNING_TTL = 2 * 60
IMPORT_BEAT_SECONDS = 20

_UNKNOWN = object()


def import_lock_key(user_id):
    return IMPORT_LOCK_KEY.format(user_id=int(user_id))


def import_lock_token(task_id, token):
    return f"{task_id}:{token}"


def running_import(user_id):
    """{"task_id", "token"} of the account's queued or running import, or
    None (also when Redis cannot be reached)."""
    held = run_locks.holder(import_lock_key(user_id))
    if not held:
        return None
    task_id, _, token = held.partition(":")
    return {"task_id": task_id, "token": token}


def import_job_over(user_id, running):
    """Whether the import *running* (running_import) names is over though
    its key is still there: it ended, or it was stopped while it ran."""
    return run_locks.job_over(import_lock_key(user_id), running["task_id"],
                              IMPORT_RUNNING_TTL, 3 * IMPORT_BEAT_SECONDS)


def free_import_key(user_id, running):
    """Free the account's key when it still names *running*."""
    run_locks.free_if_held_by(
        import_lock_key(user_id),
        import_lock_token(running["task_id"], running["token"]))


def drop_other_stashes(user_id, keep):
    """One analyzed archive waiting per account: after a new analyze the
    account's other stashes go (a cancelled dialog, a reload, an archive
    analyzed again), except the one a queued or running import reads.
    When that cannot be told (Redis unreachable) none go; the sweep
    removes them after STASH_TTL_SECONDS."""
    held = run_locks.holder(import_lock_key(user_id), unreachable=_UNKNOWN)
    if held is _UNKNOWN:
        return
    keep_tokens = {keep}
    if held:
        keep_tokens.add(held.partition(":")[2])
    for f in _user_dir(user_id).glob("*.jsonl"):
        if f.name[:-len(".jsonl")] not in keep_tokens:
            stash_delete(f)


def sweep_expired(now=None):
    """Remove stash files older than STASH_TTL (abandoned imports), and
    the ``.unsorted`` files of an analyze that never finished (its worker
    stopped part-way)."""
    if not STASH_ROOT.exists():
        return
    now = now or time.time()
    for user_dir in STASH_ROOT.iterdir():
        if not user_dir.is_dir():
            continue
        for pattern in ("*.jsonl", "*.jsonl.unsorted",
                        "*.jsonl" + _SOURCE_SUFFIX, "*.jsonl" + _READ_SUFFIX):
            for f in user_dir.glob(pattern):
                try:
                    if now - f.stat().st_mtime > STASH_TTL_SECONDS:
                        f.unlink()
                except OSError:
                    pass
