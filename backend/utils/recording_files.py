"""The files of a recording in its folder, in the recording's order (A.247).

A piece arrives as ``chunk_<number>.<webm|mp4>``. The transcription joins
neighbouring pieces of one audio stream into ``batch_<first>-<last>.<ext>``
and deletes them. (A name with one number, or with more after it, is read by
its first number.) A stream's technical header, which every later piece of
the stream needs to be read, is kept beside them: ``init.<ext>`` for the
stream that starts at number 0, ``init.<number>.<ext>`` for one that starts
at another (a continued recording). Each is ``.enc`` when encrypted at rest.

The numbers are the pieces' places in the recording
(utils/recording_pieces), so everything that reads the files sorts by them,
as numbers: ``chunk_100000`` comes after ``chunk_20000``.
"""
import pathlib
import re
import shutil
import time
from typing import NamedTuple

from backend.utils.recording_pieces import stretch_of

_AUDIO_RE = re.compile(
    r"(chunk|batch)_(\d+)(?:-(\d+))?([^.]*)\.(?:webm|mp4)(?:\.enc)?")
_HEADER_RE = re.compile(r"init(?:\.(\d+))?(\.webm|\.mp4)(?:\.enc)?")
# A request writes its ``upload-*`` file within seconds; a day is far longer.
HALF_FINISHED_KEPT_FOR = 24 * 3600


class AudioFile(NamedTuple):
    """One file of a recording: the pieces *first* to *last*."""
    first: int
    last: int
    path: pathlib.Path


def piece_name(number, ext):
    return f"chunk_{number:04d}{ext}"


def joined_name(first, last, ext):
    return f"batch_{first:04d}-{last:04d}{ext}"


def _plain_first(paths):
    """Names with their unencrypted form before the encrypted one."""
    return sorted(paths, key=lambda p: (p.name.endswith(".enc"), p.name))


def audio_files(folder):
    """The recording's audio in *folder* as AudioFile, in its order: joined
    files and pieces not joined yet together. A file that is there both
    plain and encrypted is listed once, plain."""
    found = {}
    if folder.is_dir():
        for path in _plain_first(folder.iterdir()):
            match = _AUDIO_RE.fullmatch(path.name)
            if match is None:
                continue
            kind, first, last, more = match.groups()
            first = int(first)
            last = int(last) if last else first
            found.setdefault((first, last, kind == "chunk", more), path)
    return [AudioFile(place[0], place[1], path)
            for place, path in sorted(found.items())]


def has_single_pieces(folder):
    """Whether *folder* holds pieces that were never joined, which need
    their stream's header to be read."""
    return folder.is_dir() and any(
        path.name.startswith("chunk_") for path in folder.iterdir())


def remove_folder(folder, logger):
    """Delete a recording's folder with everything in it. A piece that is
    being taken in at this moment may put its file there in between: then
    once more."""
    for _attempt in range(3):
        try:
            shutil.rmtree(folder)
            return
        except FileNotFoundError:
            if not folder.exists():
                return
        except OSError as exc:
            logger.info("Folder %s not empty yet: %s", folder.name,
                        exc.strerror)
    logger.warning("Folder %s could not be deleted", folder.name)


def remove_half_finished(root=None):
    """The daily clean-up (tasks/recording_cleanup): delete the ``upload-*``
    files in the recordings' folders (``drafts/<uid>/<session>/``) that are
    older than a day. The request that writes such a file puts the piece in
    its place or takes the file away; one whose server was stopped does
    neither, and the device sends that piece again. Nothing else is touched,
    no piece and no folder. Returns the storage's FolderDeletion."""
    from backend.utils import audio_storage
    root = pathlib.Path(audio_storage.AUDIO_STORAGE_ROOT
                        if root is None else root)
    old = []
    for path in root.glob("drafts/*/*/upload-*"):
        try:
            if time.time() - path.lstat().st_mtime > HALF_FINISHED_KEPT_FOR:
                old.append(path)
        except FileNotFoundError:
            pass    # its request has just ended
    return audio_storage.delete_files(old, root)


def headers(folder, ext):
    """{number of the stream's first piece: its header's path} for the
    streams of a recording in *folder*."""
    found = {}
    if folder.is_dir():
        for path in _plain_first(folder.iterdir()):
            match = _HEADER_RE.fullmatch(path.name)
            if match is not None and match.group(2) == ext:
                found.setdefault(int(match.group(1) or 0), path)
    return found


def header_start(starts, number):
    """The first piece of the stream that piece *number* belongs to, out of
    *starts* (the streams known): the nearest at or before it in its
    stretch. None when none is known."""
    before = [start for start in starts
              if start <= number and stretch_of(start) == stretch_of(number)]
    return max(before, default=None)


def parts(numbers, starts):
    """*numbers* split into runs whose pieces can be joined as they are: one
    stream, nothing missing in between. A new stretch, a stream's first
    piece (*starts*) and a missing number each begin a new part, so a piece
    that comes late has its own place in the text too."""
    runs = []
    for number in sorted(numbers):
        if (runs and number == runs[-1][-1] + 1 and number not in starts
                and stretch_of(number) == stretch_of(runs[-1][-1])):
            runs[-1].append(number)
        else:
            runs.append([number])
    return runs
