"""Plays Anthropic's and OpenAI's streams on 127.0.0.1, with searches,
opened pages, pauses and breaks (errands, A.240). No request leaves the
machine and nothing is paid.

A play is a list of steps, the same for both providers:

    [("say", "The town's liability"), ("search", "words", [(url, title)]),
     ("page", url, title, text), ("wait", 0.2), ("pause",)]

"pause" ends an Anthropic answer that wants to be asked to go on, "break"
closes the connection in the middle, "cut" and "refuse" end at the output
limit and with a refusal, ("fail", code) with an error of OpenAI's; without
one of them the answer ends as usual. ("pdf", url, part) calls Loore's own
tool, and the answer ends with it; a "loose" search beside it hasn't run.

``FakeProvider(plays).start()`` gives a server; every request's path,
headers and body are in ``requests``. ``plays``: a list used up in order, or
a function of the request that returns a play (or an int: an HTTP error)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeProvider:
    def __init__(self, plays=()):
        self.plays = plays if callable(plays) else list(plays)
        self.requests = []
        self.gone = 0       # streams whose reader went away before the end
        self._lock = threading.Lock()

    def start(self, port=0):
        self.server = ThreadingHTTPServer(("127.0.0.1", port), _handler(self))
        self.server.daemon_threads = True
        # A reader that went away is no error here (``gone`` counts it).
        self.server.handle_error = lambda *args: None
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    @property
    def environment(self):
        """What the two SDKs read their address from."""
        base = f"http://127.0.0.1:{self.port}"
        return {"ANTHROPIC_BASE_URL": base, "OPENAI_BASE_URL": base + "/v1"}

    def play_for(self, request):
        with self._lock:
            self.requests.append(request)
            if callable(self.plays):
                return self.plays(request)
            if not self.plays:
                raise AssertionError("one request too many")
            play = self.plays.pop(0)
        return play(request) if callable(play) else play


def _handler(fake):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(size) or b"{}")
            request = {"path": self.path, "headers": dict(self.headers),
                       "body": body}
            if self.path.endswith("/count_tokens"):
                return self._json(200, {"input_tokens": 1000})
            try:
                play = fake.play_for(request)
            except AssertionError as e:
                return self._json(400, {"type": "error", "error": {
                    "type": "invalid_request_error", "message": str(e)}})
            if isinstance(play, int):
                return self._json(play, {"type": "error", "error": {
                    "type": "overloaded_error", "message": "no",
                    "code": None}})
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            events = (_anthropic if "/messages" in self.path
                      else _openai)(play, body)
            try:
                for event in events:
                    if event is None:       # a break
                        self.close_connection = True
                        self.connection.close()
                        return
                    if isinstance(event, float):
                        time.sleep(event)
                        continue
                    data = (f"event: {event['type']}\n"
                            f"data: {json.dumps(event)}\n\n").encode()
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError, OSError):
                fake.gone += 1
                self.close_connection = True

        def _json(self, status, value):
            data = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    return Handler


# ── Anthropic ───────────────────────────────────────────────────────────

def _anthropic(play, body):
    usage = {"input_tokens": 100, "output_tokens": 1,
             "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    yield {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant",
        "model": body.get("model"), "content": [], "stop_reason": None,
        "stop_sequence": None, "usage": usage}}
    index, searches, pages, stop = 0, 0, 0, "end_turn"

    def block(start, deltas=()):
        nonlocal index
        yield {"type": "content_block_start", "index": index,
               "content_block": start}
        for delta in deltas:
            yield {"type": "content_block_delta", "index": index,
                   "delta": delta}
        yield {"type": "content_block_stop", "index": index}
        index += 1

    def call(name, given):
        text = json.dumps(given)
        return block({"type": "server_tool_use", "id": f"srvtoolu_{index}",
                      "name": name, "input": {}},
                     [{"type": "input_json_delta", "partial_json": part}
                      for part in (text[:5], text[5:])])

    for step in play:
        kind = step[0]
        if kind == "wait":
            yield float(step[1])
        elif kind == "break":
            yield None
            return
        elif kind == "think":
            yield from block(
                {"type": "thinking", "thinking": "", "signature": ""},
                [{"type": "thinking_delta", "thinking": step[1]},
                 {"type": "signature_delta", "signature": "sig"}])
        elif kind == "say":
            half = len(step[1]) // 2
            yield from block({"type": "text", "text": ""}, [
                {"type": "text_delta", "text": part}
                for part in (step[1][:half], step[1][half:]) if part])
        elif kind == "search":
            tool = f"srvtoolu_{index}"
            yield from call("web_search", {"query": step[1]})
            if step[2] == "limit":
                yield from block(_error("web_search", tool))
                continue
            searches += 1
            yield from block({
                "type": "web_search_tool_result", "tool_use_id": tool,
                "content": [{
                    "type": "web_search_result", "url": url, "title": title,
                    "encrypted_content": "sealed==", "page_age": None}
                    for url, title in step[2]]})
        elif kind == "page":
            tool = f"srvtoolu_{index}"
            yield from call("web_fetch", {"url": step[1]})
            pages += 1
            yield from block({
                "type": "web_fetch_tool_result", "tool_use_id": tool,
                "content": {
                    "type": "web_fetch_result", "url": step[1],
                    "retrieved_at": "2027-01-04T21:00:00Z",
                    "content": {"type": "document", "title": step[2],
                                "source": {"type": "text",
                                           "media_type": "text/plain",
                                           "data": step[3]}}}})
        elif kind == "loose":
            # A page asked for whose text never came.
            yield from call("web_fetch", {"url": step[1]})
        elif kind == "pdf":
            given = json.dumps({"url": step[1], **(
                {"part": step[2]} if len(step) > 2 else {})})
            yield from block(
                {"type": "tool_use", "id": f"toolu_{index}",
                 "name": "read_pdf", "input": {}},
                [{"type": "input_json_delta", "partial_json": given}])
            stop = "tool_use"
        else:
            stop = {"pause": "pause_turn", "cut": "max_tokens",
                    "refuse": "refusal"}[kind]
    yield {"type": "message_delta",
           "delta": {"stop_reason": stop, "stop_sequence": None},
           "usage": {"input_tokens": 1000 + 2000 * (searches + pages),
                     "output_tokens": 200,
                     "cache_read_input_tokens": 0,
                     "cache_creation_input_tokens": 0,
                     "server_tool_use": {"web_search_requests": searches,
                                         "web_fetch_requests": pages}}}
    yield {"type": "message_stop"}


def _error(tool, tool_id):
    return {"type": f"{tool}_tool_result", "tool_use_id": tool_id,
            "content": {"type": f"{tool}_tool_result_error",
                        "error_code": "max_uses_exceeded"}}


# ── OpenAI ──────────────────────────────────────────────────────────────

def _openai(play, body):
    output, searches, pages, status, number = [], 0, 0, "completed", 0

    def response(state):
        return {"id": "resp_1", "object": "response", "created_at": 0,
                "model": body.get("model"), "status": state,
                "output": output, "parallel_tool_calls": True,
                "tool_choice": "auto", "tools": [], "error": None,
                "incomplete_details": (
                    {"reason": "max_output_tokens"}
                    if state == "incomplete" else None),
                "usage": {
                    "input_tokens": 1000 + 2000 * (searches + pages),
                    "input_tokens_details": {"cached_tokens": 0},
                    "output_tokens": 200,
                    "output_tokens_details": {"reasoning_tokens": 0},
                    "total_tokens": 1200}}

    def event(kind, **fields):
        nonlocal number
        number += 1
        return {"type": kind, "sequence_number": number, **fields}

    def item(value):
        yield event("response.output_item.added", output_index=len(output),
                    item={**value, "status": "in_progress"})
        output.append({**value, "status": "completed"})
        yield event("response.output_item.done",
                    output_index=len(output) - 1, item=output[-1])

    yield event("response.created", response={
        **response("in_progress"), "output": [], "usage": None})
    for step in play:
        kind = step[0]
        if kind == "wait":
            yield float(step[1])
        elif kind == "break":
            yield None
            return
        elif kind == "fail":
            yield event("response.failed", response={
                **response("failed"), "error": {
                    "code": step[1], "message": "no"}})
            return
        elif kind in ("say", "refuse"):
            content = ({"type": "output_text", "text": step[1],
                        "annotations": []} if kind == "say"
                       else {"type": "refusal", "refusal": "no"})
            yield from item({"type": "message", "id": f"msg_{number}",
                             "role": "assistant", "content": [content]})
        elif kind == "search" and step[2] != "limit":
            searches += 1
            yield from item({
                "type": "web_search_call", "id": f"ws_{number}",
                "action": {"type": "search", "query": step[1],
                           "queries": [step[1]], "sources": [
                               {"type": "url", "url": url}
                               for url, _title in step[2]]}})
        elif kind == "page":
            pages += 1
            yield from item({
                "type": "web_search_call", "id": f"ws_{number}",
                "action": {"type": "open_page", "url": step[1]}})
        elif kind == "cut":
            status = "incomplete"
    yield event(f"response.{status}", response=response(status))
