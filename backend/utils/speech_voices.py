"""Loore's voice, chosen by each person (A.259; Peter, 2026-12-29: "we
could just set a default and let users choose").

``speech_voices.json`` is the one list of the voices that can be chosen:
Microsoft's released voices that read every language Loore's text may be in
(all 90 of azure_speech.LOCALES). Voices of one language aren't on it, nor
the two old multilingual ones that say 42. For each: ``id`` (what the
account stores), ``voice`` (Microsoft's name), the ``name`` people see (each
only once: "Ava", "Ava HD" and "Ava HD 2" are three voices),
``sex`` ("woman", "man", or null where Microsoft doesn't say), ``home`` and
``kind`` ("standard", or "hd": it reads a text a little differently each
time and costs more). A voice Microsoft withdraws is taken off the list.

``User.speech_voice`` holds an id, or NULL: the server's default
(TTS_AZURE_VOICE), also when that changes later. An id that isn't on the
list reads in the default too.

The choice is there only while the server speaks with Microsoft
(TTS_ENGINE=azure).
"""
import functools
import json
import pathlib
from typing import NamedTuple, Optional

from flask import current_app

_LIST = pathlib.Path(__file__).with_name("speech_voices.json")


class Voice(NamedTuple):
    id: str
    voice: str
    name: str
    sex: Optional[str]
    home: str
    kind: str


@functools.lru_cache(maxsize=1)
def _by_id():
    return {row["id"]: Voice(**row)
            for row in json.loads(_LIST.read_text("utf-8"))}


def listed():
    """The voices, in the order they are shown."""
    return list(_by_id().values())


def by_id(voice_id):
    """The listed voice with this id, or None (also for a value that is no
    text)."""
    return _by_id().get(voice_id) if isinstance(voice_id, str) else None


def choice_is_on(config=None):
    config = current_app.config if config is None else config
    return config.get("TTS_ENGINE") == "azure"


def default_voice(config=None):
    """The listed voice that is the server's default, or None when the
    server was given one that isn't listed."""
    config = current_app.config if config is None else config
    name = config.get("TTS_AZURE_VOICE")
    return next((v for v in listed() if v.voice == name), None)


def reading_voice(user_id, config=None):
    """Microsoft's name of the voice that reads for *user_id*, the person
    who has something read aloud; "" for the server's default. Asked once
    for a reading, which then keeps its voice to the end."""
    from backend.extensions import db
    from backend.models import User
    if user_id is None or not choice_is_on(config):
        return ""
    chosen = by_id(db.session.query(User.speech_voice).filter(
        User.id == user_id).scalar())
    return chosen.voice if chosen else ""
