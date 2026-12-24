"""A played Loore for VoiceThreadUITests: whole Voice turns with nothing real behind
them, so nothing is billed. Serves the unit tests' fixtures on 127.0.0.1.

  python3 -I ios/scripts/voice_server.py [port]   # default 5098

Every entry can be opened, with the same text. Its reply is "written" at once and
read as a minute of silence. `GET /played` says what was recorded where; a test
sets `POST /played {"hold": s, "words": s}`: how long Stop's request is held
(a slow connection) and how long the words take after it.
"""
import io
import json
import re
import sys
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5098
FIXTURES = Path(__file__).resolve().parent.parent / "LooreTests" / "Fixtures"


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def silence(seconds):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 8000, 0, "NONE", ""))
        w.writeframes(bytes(2 * 8000 * seconds))
    return out.getvalue()


DASHBOARD, NODE, LOG, AUDIO = fixture("dashboard"), fixture("node_detail"), fixture("log"), silence(60)
DASHBOARD["user"]["craft_mode"] = False
LOG["has_more"] = False
WAITS = {"hold": 0, "words": 8}
VOICE_MODE = []  # entries "Voice Mode" was pressed on
RECORDINGS = []  # {"parent": entry or None, "sent": time or None}


class Played(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def answer(self, code, data, kind="application/json", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def audio(self):
        part = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        if not part:
            return self.answer(200, AUDIO, "audio/wav", [("Accept-Ranges", "bytes")])
        first, last = int(part[1]), min(int(part[2] or len(AUDIO)), len(AUDIO) - 1)
        self.answer(206, AUDIO[first:last + 1], "audio/wav",
                    [("Content-Range", f"bytes {first}-{last}/{len(AUDIO)}"), ("Accept-Ranges", "bytes")])

    def go(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.loads(raw) if raw[:1] == b"{" else {}
        path = self.path.partition("?")[0]
        number = int((re.search(r"(\d+)(/[a-z-]+)?$", path) or [0, 0])[1])
        if path.startswith("/media/"):
            return self.audio()
        if path.endswith("/tts-stream"):
            return self.answer(200, (
                f'event: chunk_ready\ndata: {{"chunk_index":0,"audio_url":"/media/{number}.wav","duration":60}}\n\n'
                f'event: all_complete\ndata: {{"tts_url":"/media/{number}.wav"}}\n\n').encode(), "text/event-stream")
        code, out = self.reply(path, body, number)
        self.answer(code, json.dumps(out).encode())

    def reply(self, path, body, number):
        if path == "/played":
            WAITS.update(body)
            return 200, {"voice_mode": VOICE_MODE, "recordings": RECORDINGS}
        if path == "/api/dashboard/":
            return 200, DASHBOARD
        if path == "/api/log":
            return 200, LOG
        if re.fullmatch(r"/api/nodes/\d+", path):
            return 200, dict(NODE, id=number)
        if path.endswith("/llm-status"):
            return 200, {"status": "completed", "content": "A reply.", "tts_task_status": "completed", "warnings": []}
        if path.endswith("/tts"):
            return 200, {"tts_url": f"/media/{number}.wav"}
        if "/voice/from-node/" in path:
            VOICE_MODE.append(number)
            return 200, {"mode": "ready", "parent_id": number, "llm_node_id": number}
        if path == "/api/voice/availability":
            return 200, {"allowed": True}
        if path in ("/api/drafts/interrupted", "/api/tool-approvals"):
            return 200, []
        if path == "/api/drafts/streaming/init":
            RECORDINGS.append({"parent": body.get("parent_id"), "sent": None})
            return 200, {"session_id": f"s{len(RECORDINGS)}", "draft_id": 5}
        if "/streaming/s" in path:
            return self.session(path, int(re.search(r"/s(\d+)/", path)[1]))
        if path in ("/api/updates", "/api/drafts/"):
            return 404, {"error": "none"}
        return 200, {}

    def session(self, path, number):
        recording = RECORDINGS[number - 1]
        if path.endswith("/finalize"):
            time.sleep(WAITS["hold"])
            recording["sent"] = time.time()
            return 202, {"message": "ok", "draft_id": 5}
        if path.endswith("/status"):
            if recording["sent"] and time.time() - recording["sent"] > WAITS["words"]:
                return 200, {"streaming_status": "completed", "content": "words",
                             "llm_node_id": 500 + number, "user_node_id": 1500 + number}
            return 200, {"streaming_status": "finalizing", "content": ""}
        return 200, {"ok": True}

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = go


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Played).serve_forever()
