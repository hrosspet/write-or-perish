"""A small world for tests of recordings (A.247): one account, the real
routes and the real transcription tasks on a database file of their own, and
devices played by plain classes.

What is not real: the audio (each piece is a few bytes that name its stream
and one spoken word), joining it (which refuses, like a decoder, pieces
whose stream header is missing or another's), the provider (it returns the
words it is sent) and time (pass_time moves every stored time back).

Used by test_recordings_kept.py, test_recordings_kept_random.py and
test_recordings_kept_postgres.py.
"""
import hashlib
import io
import os
import re
import sys
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import urlencode

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")

sys.modules.setdefault("celery", MagicMock())
sys.modules.setdefault("celery.utils", MagicMock())
sys.modules.setdefault("celery.utils.log", MagicMock())
sys.modules.setdefault("celery.result", MagicMock())
sys.modules.setdefault("ffmpeg", MagicMock())

import httpx  # noqa: E402
import openai  # noqa: E402
from flask import Flask  # noqa: E402
from sqlalchemy import event  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login  # noqa: E402
from backend.extensions import db  # noqa: E402
from backend.models import (  # noqa: E402
    Draft, Node, NodeTranscriptChunk, StreamingPiece, StreamingRecording,
    User,
)
import backend.models as _real_backend_models  # noqa: E402
from backend.utils.webm_utils import WEBM_MAGIC  # noqa: E402

_WORD = re.compile(rb"\[(\d+)\.(\d+) ([a-z0-9]+)\]")
_HEAD = re.compile(re.escape(WEBM_MAGIC) + rb"head(\d+);")


def head(stream):
    """The header the recorder of *stream* writes before its first piece."""
    return WEBM_MAGIC + b"head%d;" % stream


def piece_bytes(stream, n, word):
    """What a recorder uploads as the *n*-th piece of *stream*."""
    body = b"[%d.%d %s]" % (stream, n, word.encode())
    return head(stream) + body if n == 0 else body


def words_in(data):
    return [m.group(3).decode() for m in _WORD.finditer(data)]


class NotDecodable(Exception):
    """Joined pieces no player could read."""


def join(paths, init_segment_path=None, output_suffix=None, report=None):
    """Stands in for webm_utils.concat_fragmented_media."""
    data = b""
    for path in ([init_segment_path] if init_segment_path else []) \
            + list(paths):
        with open(path, "rb") as f:
            data += f.read()
    heads = [int(n) for n in _HEAD.findall(data)]
    pieces = [(int(m.group(1)), int(m.group(2))) for m in _WORD.finditer(data)]
    if not data.startswith(WEBM_MAGIC) or len(set(heads)) != 1:
        raise NotDecodable(data)
    if any(stream != heads[0] for stream, _n in pieces):
        raise NotDecodable(data)
    if [n for _s, n in pieces] != list(range(pieces[0][1],
                                             pieces[0][1] + len(pieces))):
        raise NotDecodable(data)
    if report is not None:
        report["holds_all_audio"] = True
    import tempfile
    handle, path = tempfile.mkstemp(suffix=output_suffix or ".webm")
    with os.fdopen(handle, "wb") as f:
        f.write(head(heads[0]) + b"".join(
            m.group(0) for m in _WORD.finditer(data)))
    return path


class WorkerKilled(BaseException):
    """The worker process went away in the middle of a task."""


class _Task:
    """A Celery task: called directly, or queued in the world."""

    def __init__(self, world, fn, base, bind):
        self.world, self.fn, self.base, self.bind = world, fn, base, bind
        self.name = fn.__name__

    def __call__(self, *args, **kwargs):
        return self.fn(*args, **kwargs)

    def delay(self, **kwargs):
        return self.apply_async(kwargs=kwargs)

    def apply_async(self, kwargs=None, countdown=0, **_more):
        task_id = f"task-{len(self.world.sent_tasks) + 1}"
        self.world.sent_tasks.append(self.name)
        self.world.pauses[task_id] = countdown
        self.world.queue.append((self, dict(kwargs or {}), task_id))
        return SimpleNamespace(id=task_id)

    def run(self, kwargs, task_id):
        try:
            return self.fn(self, **kwargs) if self.bind \
                else self.fn(**kwargs)
        except Exception as e:
            if hasattr(self.base, "on_failure"):
                self.base.on_failure(None, e, task_id, (), kwargs, None)
            self.world.failed_tasks.append((self.name, e))
            return None


class World:
    """The server, its worker's queue and the account's person."""

    def __init__(self, tmp_path, monkeypatch, database=None):
        self.database = database
        self.root = tmp_path / "audio"
        self.root.mkdir()
        self.queue = []         # tasks waiting: (task, kwargs, id)
        self.sent_tasks = []
        self.pauses = {}        # by task id: the seconds before it may run
        self.failed_tasks = []
        self.heard = []         # words sent to the provider, in order
        self.silent = 0         # requests the provider will not answer
        self.timeouts = []      # how long each request may take, in seconds
        self.streams = 0
        self.piece_seconds = 15.0   # how long a piece is, once measured
        self.between = None     # called while an upload's file is encrypted
        self._load(tmp_path, monkeypatch)
        with self.app.app_context():
            if database is None:
                # Nothing here has to survive a power cut.
                event.listen(db.engine, "connect", lambda connection, _r: (
                    connection.execute("PRAGMA synchronous=OFF"),
                    connection.execute("PRAGMA journal_mode=MEMORY")))
            else:
                db.drop_all()
            db.create_all()
            user = User(username="alice", approved=True, plan="alpha",
                        default_ai_usage="chat")
            db.session.add(user)
            db.session.commit()
            self.user_id = user.id
        self.client = self.login(self.user_id)

    # ── the server ──

    def _load(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AUDIO_STORAGE_PATH", str(self.root))
        for name in [k for k in list(sys.modules)
                     if k.startswith("backend.routes")
                     or k in ("backend.tasks.streaming_transcription",
                              "backend.celery_app", "flask_login",
                              "backend.models")]:
            monkeypatch.delitem(sys.modules, name)
        monkeypatch.setitem(sys.modules, "flask_login", _real_flask_login)
        monkeypatch.setitem(sys.modules, "backend.models",
                            _real_backend_models)
        celery_stub = MagicMock()
        celery_stub.Task = object
        monkeypatch.setitem(sys.modules, "celery", celery_stub)

        app = Flask(__name__)
        app.config["SQLALCHEMY_DATABASE_URI"] = \
            self.database or f"sqlite:///{tmp_path / 'world.sqlite'}"
        if self.database is not None:
            # A connection for each of the threads, and for what they nest.
            app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
                "pool_size": 20, "max_overflow": 20}
        app.config["SECRET_KEY"] = "test-secret"
        app.config["TESTING"] = True
        app.config["SUPPORTED_MODELS"] = {}
        db.init_app(app)
        self.app = app

        glue = MagicMock()
        glue.flask_app = app

        def task(*args, **options):
            def wrap(fn):
                return _Task(self, fn, options.get("base"),
                             options.get("bind", False))
            return wrap(args[0]) if args and callable(args[0]) else wrap
        glue.celery.task = task
        monkeypatch.setitem(sys.modules, "backend.celery_app", glue)

        login_manager = _real_flask_login.LoginManager(app)

        @login_manager.user_loader
        def load_user(user_id):
            return db.session.get(User, int(user_id))

        import backend.tasks.streaming_transcription as tasks
        from backend.routes import drafts as drafts_routes
        from backend.routes.sse import sse_bp
        monkeypatch.setitem(sys.modules,
                            "backend.tasks.streaming_transcription", tasks)
        app.register_blueprint(drafts_routes.drafts_bp,
                               url_prefix="/api/drafts")
        app.register_blueprint(sse_bp, url_prefix="/api/sse")
        self.tasks, self.routes = tasks, drafts_routes

        from backend.utils import webm_utils
        monkeypatch.setattr(webm_utils, "extract_webm_init_segment",
                            lambda raw: _HEAD.match(raw).group(0))
        monkeypatch.setattr(drafts_routes, "AUDIO_STORAGE_ROOT", self.root)
        real_stage = drafts_routes.stage_encrypted_file

        def stage(src, dest):
            if self.between is not None:
                self.between()
            return real_stage(src, dest)
        monkeypatch.setattr(drafts_routes, "stage_encrypted_file", stage)

        monkeypatch.setattr(tasks, "concat_fragmented_media", join)
        monkeypatch.setattr(tasks, "compress_audio_if_needed",
                            lambda path, log: path)
        monkeypatch.setattr(tasks, "decoded_audio_seconds", self._measure)
        monkeypatch.setattr(tasks, "get_openai_chat_key", lambda cfg: "key")
        provider = MagicMock()
        provider.return_value.audio.transcriptions.create = self._transcribe
        monkeypatch.setattr(tasks, "OpenAI", provider)
        self.clock = 0.0

        def sleep(seconds):
            self.clock += seconds
        import time
        monkeypatch.setattr(tasks, "time", SimpleNamespace(
            time=time.time, monotonic=lambda: self.clock, sleep=sleep))
        # A look or two in the first run of the finalize.
        monkeypatch.setattr(tasks, "WAIT_IN_PLACE_SECS", 0.5)

    def _measure(self, path, **_more):
        with open(path, "rb") as f:
            return self.piece_seconds * len(words_in(f.read()))

    def _transcribe(self, model=None, file=None, response_format=None,
                    timeout=None):
        self.timeouts.append(timeout.read)
        if self.silent:
            self.silent -= 1
            raise openai.APITimeoutError(
                request=httpx.Request("POST", "https://provider.example"))
        words = words_in(file[1].read())
        self.heard += words
        return SimpleNamespace(text=" ".join(words))

    def login(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = str(user_id)
            session["_fresh"] = True
        return client

    def work(self, index=0):
        """The worker takes a task from the queue (the first one, or the one
        at *index*)."""
        task, kwargs, task_id = self.queue.pop(index)
        return task.run(kwargs, task_id)

    def work_off(self, most=400):
        """The worker takes tasks until none is left that does not only wait
        for something else to happen."""
        idle = 0
        while self.queue and idle < 2 * len(self.queue) and most:
            result = self.work()
            waits = isinstance(result, dict) \
                and result.get("status") == "waiting"
            idle = idle + 1 if waits else 0
            most -= 1

    def lose_task(self, index=0):
        """The worker goes away with a task (a restart)."""
        return self.queue.pop(index)

    def clean_up(self):
        """The daily clean-up."""
        from backend.utils import (
            recording_files, recording_limits, recording_pieces,
        )
        with self.app.app_context():
            recording_limits.remove_empty_recordings(root=self.root)
            recording_pieces.forget_ended()
            recording_files.remove_half_finished(root=self.root)

    def pass_time(self, **delta):
        """Time goes by: every stored time is that much further back."""
        gone = timedelta(**delta)
        with self.app.app_context():
            for model in (Draft, NodeTranscriptChunk, StreamingPiece,
                          StreamingRecording, Node):
                table = model.__table__
                columns = [c for c in table.columns
                           if isinstance(c.type, db.DateTime)]
                for row in db.session.execute(db.select(
                        table.c.id, *columns)).all():
                    values = {c.name: getattr(row, c.name) - gone
                              for c in columns
                              if getattr(row, c.name) is not None}
                    if values:
                        db.session.execute(table.update().where(
                            table.c.id == row.id).values(**values))
            for draft in Draft.query.filter(
                    Draft.streaming_finish_at.isnot(None)):
                Draft.query.filter_by(id=draft.id).update({
                    Draft.updated_at: Draft.updated_at,
                    Draft.streaming_finish: {
                        **draft.streaming_finish,
                        "stopped_at": draft.streaming_finish["stopped_at"]
                        - gone.total_seconds()}})
            db.session.commit()
        for _task, kwargs, _id in self.queue:
            wait = (kwargs.get("carried") or {}).get("wait")
            for name in ("since", "moved_at"):
                if wait and wait.get(name) is not None:
                    wait[name] -= gone.total_seconds()

    def set_capped(self, capped):
        """The account reaches its monthly usage limit, or a new month
        begins."""
        from datetime import datetime
        from backend.utils.spend import current_month
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            user.spend_blocked_month = (current_month(datetime.utcnow())
                                        if capped else None)
            db.session.commit()

    # ── what there is at the server ──

    def draft(self, session_id):
        """A plain copy of the recording's draft, or None."""
        with self.app.app_context():
            row = Draft.query.filter_by(session_id=session_id).first()
            if row is None:
                return None
            return SimpleNamespace(
                text=row.get_content(),
                **{c.name: getattr(row, c.name)
                   for c in Draft.__table__.columns})

    def memory(self, session_id):
        with self.app.app_context():
            row = StreamingRecording.query.filter_by(
                session_id=session_id).first()
            return None if row is None else SimpleNamespace(
                **{c.name: getattr(row, c.name)
                   for c in StreamingRecording.__table__.columns})

    def allowed(self, session):
        """What the server says may be done with the recording now."""
        from backend.utils.recording_pieces import allowed_now
        with self.app.app_context():
            return allowed_now(
                Draft.query.filter_by(session_id=session).first())

    def missing(self, session, total_chunks=0):
        """The numbers of the announced pieces that are nowhere here."""
        from backend.utils.recording_finish import announced_and_missing
        with self.app.app_context():
            return announced_and_missing(
                Draft.query.filter_by(session_id=session).first(),
                total_chunks)

    def entry(self, node_id):
        """A plain copy of the entry's row, also of one in the trash; None
        when it is gone."""
        with self.app.app_context():
            row = db.session.get(Node, node_id) if node_id else None
            return None if row is None else SimpleNamespace(
                **{c.name: getattr(row, c.name)
                   for c in Node.__table__.columns})

    def drafts(self):
        with self.app.app_context():
            return [s for (s,) in db.session.query(Draft.session_id).filter(
                Draft.session_id.isnot(None)).order_by(Draft.id)]

    def rows(self, session_id):
        """{number: status} of the recording's chunks."""
        with self.app.app_context():
            return dict(db.session.query(
                NodeTranscriptChunk.chunk_index, NodeTranscriptChunk.status,
            ).filter_by(session_id=session_id).order_by(
                NodeTranscriptChunk.chunk_index).all())

    def entries(self):
        """{entry id: its text}: what was saved."""
        with self.app.app_context():
            return {node.id: node.get_content()
                    for node in Node.query.order_by(Node.id)}

    def folders(self):
        """{folder: its words in the order they are played}, for every
        folder that holds audio."""
        found = {}
        for folder in sorted({p.parent for p in self.root.rglob("*")
                              if p.is_file()}):
            name = str(folder.relative_to(self.root))
            words = self.played(name)
            if words:
                found[name] = words
        return found

    def played(self, folder):
        """The words of one folder in the order they are played."""
        from backend.utils.audio_storage import list_streaming_audio_files
        return [word for path in list_streaming_audio_files(self.root / folder)
                for word in words_in(path.read_bytes())]

    def folder(self, session_id):
        return self.folders().get(f"drafts/{self.user_id}/{session_id}", [])

    def interrupted(self, key=None):
        url = "/api/drafts/interrupted"
        if key:
            url += f"?device_key={key}"
        return self.client.get(url).get_json()


class Piece(SimpleNamespace):
    """A piece of audio on a device: the recording it was made for, its
    number, the one word in it, its bytes."""

    def __init__(self, session, number, word, data):
        super().__init__(session=session, number=number, word=word,
                         data=data)


class Device:
    """An app on a phone, or a page: its recorder, its queue of pieces that
    the server has not confirmed yet, and what it told the person.

    *knows*: it follows the contract of A.247; else it does what the apps
    installed before it do."""

    def __init__(self, world, key, knows=True):
        self.world, self.key, self.knows = world, key, knows
        self.http = world.client
        self.queue = []
        self.rec = None
        self.told = []
        self.lost = []      # words it deleted without a yes for that audio

    def _url(self, session, what):
        return f"/api/drafts/streaming/{session}/{what}"

    # ── recording ──

    def start(self, label=None, ai_usage="chat", parent_id=None):
        answer = self.http.post("/api/drafts/streaming/init", json={
            "device_key": self.key, "ai_usage": ai_usage, "label": label,
            "parent_id": parent_id})
        if answer.status_code == 201:
            self._record(answer.get_json()["session_id"], 0, label)
        return answer

    def _record(self, session, first, label=None):
        self.world.streams += 1
        self.rec = SimpleNamespace(
            session=session, first=first, own=0, label=label,
            stream=self.world.streams, state="open", paused=False)

    def say(self, *words):
        """The person says *words*; each becomes a piece, not sent yet."""
        for word in words:
            rec = self.rec
            self.queue.append(Piece(
                rec.session, rec.first + rec.own, word,
                piece_bytes(rec.stream, rec.own, word)))
            rec.own += 1

    def post(self, piece, **more):
        data = {
            "chunk": (io.BytesIO(piece.data), "chunk.webm"),
            "chunk_index": str(piece.number), "mime_type": "audio/webm",
        }
        if self.key is not None:
            data["device_key"] = self.key
        if self.knows:
            data["sha256"] = hashlib.sha256(piece.data).hexdigest()
            data["recorded_by"] = str(self.world.user_id)
        data.update(more)
        return self.http.post(self._url(piece.session, "audio-chunk"),
                              data=data, content_type="multipart/form-data")

    def send_one(self, lost_answer=False):
        """Send the oldest piece and do what the answer says. With
        *lost_answer* the server gets it, and the device never knows."""
        piece = self.queue[0]
        answer = self.post(piece)
        if not lost_answer:
            self._handle(piece, answer)
        return answer

    def send(self):
        """Send what is there, up to the first piece that stays."""
        answers = []
        while self.queue:
            before = len(self.queue)
            answers.append(self.send_one())
            if len(self.queue) == before:
                break
        return answers

    def _confirmed(self, piece):
        """The app deletes its copy (once: two uploads of a piece may have
        been on their way)."""
        if piece in self.queue:
            self.queue.remove(piece)

    def _drop_session(self, session):
        gone = [p.word for p in self.queue if p.session == session]
        self.queue = [p for p in self.queue if p.session != session]
        return gone

    def _handle(self, piece, answer):
        body = answer.get_json() or {}
        code = body.get("code")
        if not self.knows:
            return self._handle_as_installed(piece, answer, code)
        if answer.status_code in (200, 202):
            if body.get("sha256") != hashlib.sha256(piece.data).hexdigest():
                if "sha256" in body:
                    return
            self._confirmed(piece)
            if body.get("message"):
                self._tell(body["message"])
            rec = self.rec
            if rec is not None and rec.session == piece.session:
                rec.state = body.get("recording", "open")
                if body["session_id"] == rec.session:
                    rec.end = max(getattr(rec, "end", rec.first),
                                  piece.number + 1)
        elif code == "session_discarded":
            self._drop_session(piece.session)

    def _handle_as_installed(self, piece, answer, code):
        """The apps of December 2026 (ChunkUploader, VoiceRecorder)."""
        if answer.status_code in (200, 202):
            self._confirmed(piece)
        elif code in ("chunk_index_out_of_range", "recording_too_large",
                      "chunk_too_large"):
            self.lost += self._drop_session(piece.session)
            self._tell(answer.get_json()["error"])
            if self.rec is not None and self.rec.session == piece.session:
                self.rec.state = "full"
        elif code == "chunk_not_announced":
            self._confirmed(piece)
            self.lost.append(piece.word)
        elif code in ("session_not_found", "session_taken_over"):
            self.lost += self._drop_session(piece.session)
            if self.rec is not None and self.rec.session == piece.session:
                self.rec = None

    def _tell(self, message):
        if message not in self.told:
            self.told.append(message)

    # ── the rest ──

    def pause(self):
        self.rec.paused = True
        if self.knows:
            return self.alive()

    def resume(self):
        self.rec.paused = False
        if self.knows:
            return self.alive(resumed=True)

    def alive(self, session=None, **more):
        """*more*: resumed (the person pressed Resume), asleep (the phone is
        about to suspend the app)."""
        answer = self.http.post(
            self._url(session or self.rec.session, "alive"),
            json={"device_key": self.key, **more})
        body = answer.get_json()
        if body.get("message"):
            self._tell(body["message"])
        if self.rec is not None and body.get("recording"):
            self.rec.state = body["recording"]
        return answer

    def finalize(self, total=None, **more):
        rec = self.rec
        if total is None:
            total = (getattr(rec, "end", rec.first) if self.knows
                     else rec.first + rec.own)
        body = {"total_chunks": total, "label": rec.label, **more}
        if self.key is not None:
            body["device_key"] = self.key
        return self.http.post(self._url(rec.session, "finalize"), json=body)

    def stop(self):
        """Stop: an app that knows A.247 finalizes once every piece is
        confirmed; an installed one after it tried them all."""
        self.send()
        rec = self.rec
        if self.knows and (any(p.session == rec.session for p in self.queue)
                           or rec.state in ("continued_elsewhere", "ended")):
            return None
        answer = self.finalize()
        if answer.status_code < 300:
            self.rec = None
        elif answer.status_code == 409:
            self._tell(answer.get_json()["error"])
            self.rec = None
        return answer

    def claim(self, session, take_over=False, label=None):
        body = {"device_key": self.key}
        if take_over:
            body["take_over"] = True
        answer = self.http.post(self._url(session, "claim"), json=body)
        if answer.status_code == 200:
            self._record(session, answer.get_json()["next_chunk_index"],
                         label)
        return answer

    def release(self, session):
        url = self._url(session, "release")
        if self.key is not None:
            url += f"?device_key={self.key}"
        return self.http.post(url)

    def discard(self, session):
        """The person presses Discard on this device: its own unsent pieces
        of the recording go too."""
        url = self._url(session, "discard")
        if self.knows:
            url += f"?device_key={self.key}"
        return self.http.delete(url)


class Form:
    """The writing form of one place, on any device: it takes a dictation
    that was left behind, as it opens.

    *key*: it names itself with it and says what it knows (docs/DRAFTS.md);
    None: the form of an app installed before that."""

    def __init__(self, world, parent_id=None, key=None):
        self.world, self.parent_id, self.key = world, parent_id, key
        self.revision, self.version = 0, None
        self.session = None
        self.text = None
        self.elsewhere = None

    def _address(self, **more):
        """The address of the place's drafts."""
        query = {"parent_id": self.parent_id, "form_key": self.key, **more}
        return "/api/drafts/?" + urlencode(
            {name: value for name, value in query.items()
             if value is not None})

    def _named(self):
        return {} if self.key is None else {
            "form_key": self.key, "revision": self.revision}

    def open(self):
        """Returns the answer's body."""
        self.session = self.text = None
        answer = self.world.client.get(self._address())
        body = answer.get_json()
        self.elsewhere = body.get("live_elsewhere")
        if answer.status_code == 200:
            self.session = body.get("session_id")
            self.version = body.get("version")
            if body.get("has_stored_chunks"):
                self.transcribe()   # poll() has the text once it is whole
            else:
                self.text = body["content"]
        return body

    def transcribe(self):
        return self.world.client.post(
            f"/api/drafts/streaming/{self.session}/transcribe-remaining")

    def poll(self):
        body = self.world.client.get(
            f"/api/drafts/streaming/{self.session}/status").get_json()
        if body.get("streaming_status") == "completed":
            self.text = body["content"]
        return body

    def continue_here(self, device):
        """The person takes over a recording that is open elsewhere; the
        form only wants its text."""
        self.session = self.elsewhere["session_id"]
        answer = device.claim(self.session, take_over=True)
        device.rec = None
        device.release(self.session)
        self.transcribe()
        return answer

    def write(self, text, **settings):
        """The person changes the text to *text*, and the form saves it."""
        self.text = text
        self.revision += 1
        body = {"content": text, "parent_id": self.parent_id, **settings}
        if self.key is not None:
            body.update(self._named(), session_id=self.session,
                        continues=self.version)
        answer = self.world.client.post("/api/drafts/", json=body)
        self.version = answer.get_json().get("version")
        return answer

    def choose(self, **settings):
        """The person chooses *settings* before the recording's text is
        in."""
        return self.world.client.post(
            f"/api/drafts/streaming/{self.session}/settings", json=settings)

    def discard_text(self):
        """"Discard draft"."""
        return self.world.client.delete(
            self._address() if self.key is None else self._address(
                revision=self.revision, shown=self.version))

    def send(self, text=None, **more):
        """Save the text as an entry; its id."""
        answer = self.world.client.post(
            f"/api/drafts/streaming/{self.session}/save-as-node",
            json={"content": self.text if text is None else text,
                  **self._named(), **more})
        self.session = self.text = None
        return answer


def new_key():
    return f"device-{uuid.uuid4().hex[:12]}"
