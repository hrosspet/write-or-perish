"""A played Loore for VoiceThreadUITests: whole Voice turns with nothing real behind
them, so nothing is billed. Serves the unit tests' fixtures on 127.0.0.1.

  python3 -I ios/scripts/voice_server.py [port]   # default 5098

Every entry can be opened, with the same text. Its reply is "written" at once and
read as a minute of silence. `POST /played` says what was recorded where; a test
sets with it `{"piece": s, "words": s, "refuse": 0 or 1, "anew": 1}`: how long
each piece of a recording is held (a slow connection), how long the words take
after Stop's request, whether that request is refused, and that everything so
far is forgotten.
"""
import io
import itertools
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
SET = {"piece": 0, "words": 8, "refuse": 0}
VOICE_MODE = []  # entries "Voice Mode" was pressed on
# {"id": session, "parent": entry or None, "pieces": the numbers that came, "sent": when it
# was told to make an entry of it, each time}
RECORDINGS = []
NUMBERS = itertools.count(int(time.time()))  # never one a phone still knows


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
        piece = re.search(rb'name="chunk_index"\r\n\r\n(\d+)', raw)
        if piece:
            body = {"piece": int(piece[1])}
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
            if body.pop("anew", None):
                VOICE_MODE.clear()
                RECORDINGS.clear()
            SET.update(body)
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
        if path == "/api/drafts/interrupted":
            # The real one waits 45 s after the last piece; this one lists at once.
            return 200, [{"id": 5, "session_id": it["id"], "parent_id": it["parent"], "chunk_count": len(it["pieces"]),
                          "streaming_mime_type": "audio/mp4"}
                         for it in reversed(RECORDINGS) if it["pieces"] and not it["sent"]]
        if path == "/api/tool-approvals":
            return 200, []
        if path == "/api/drafts/streaming/init":
            RECORDINGS.append({"id": f"s{next(NUMBERS)}", "parent": body.get("parent_id"), "pieces": [], "sent": []})
            return 200, {"session_id": RECORDINGS[-1]["id"], "draft_id": 5}
        if "/streaming/s" in path:
            return self.session(path, re.search(r"/(s\d+)", path)[1], body)
        if path in ("/api/updates", "/api/drafts/"):
            return 404, {"error": "none"}
        return 200, {}

    def session(self, path, session, body):
        recording = next((it for it in RECORDINGS if it["id"] == session), None)
        if recording is None:
            return 404, {"error": "Streaming session not found"}
        if path.endswith("/audio-chunk"):
            if body["piece"] not in recording["pieces"]:
                recording["pieces"].append(body["piece"])
            time.sleep(SET["piece"])
        if path.endswith("/finalize"):
            if SET["refuse"]:
                return 503, {"error": "not now"}
            if recording["sent"]:
                return 400, {"error": "Streaming session is not in recording state"}
            recording["sent"].append(time.time())
            return 202, {"message": "ok", "draft_id": 5}
        if path.endswith("/status"):
            if recording["sent"] and time.time() - recording["sent"][0] > SET["words"]:
                number = RECORDINGS.index(recording)
                return 200, {"streaming_status": "completed", "content": "words",
                             "llm_node_id": 501 + number, "user_node_id": 1501 + number}
            return 200, {"streaming_status": "finalizing", "content": ""}
        return 200, {"ok": True}

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = go


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Played).serve_forever()
