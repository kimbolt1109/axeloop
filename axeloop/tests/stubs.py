"""Local HTTP stubs for the tests. Nothing here talks to a real service.

``ScriptedServer`` plays back a list of canned responses (status, body, headers, delay)
and records every request. ``TranscriptStub`` answers like an OpenAI-compatible endpoint,
serving the fixtures' stored patches and the demo page's hand-written transcript, under
the made-up model name ``stub-open-model``; it exists to exercise live mode end to end
without a key or a network.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[2]
STUB_MODEL = "stub-open-model"


def completion(text, model=STUB_MODEL, usage=None, finish_reason="stop"):
    return {
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": finish_reason}],
        "usage": usage or {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
    }


class _Server:
    def __init__(self, handler_cls):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/inference/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class ScriptedServer(_Server):
    """Each request consumes the next scripted response; the last one repeats."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.in_flight = 0
        self.peak = 0
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                length = int(self.headers.get("content-length", "0"))
                body = self.rfile.read(length)
                with outer._lock:
                    index = min(len(outer.requests), len(outer.script) - 1)
                    outer.requests.append(
                        {"time": time.monotonic(), "auth": self.headers.get("authorization"), "body": json.loads(body)}
                    )
                    outer.in_flight += 1
                    outer.peak = max(outer.peak, outer.in_flight)
                step = outer.script[index]
                try:
                    if step.get("delay"):
                        time.sleep(step["delay"])
                    if step.get("drop"):
                        self.connection.close()
                        return
                    payload = step["body"]
                    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
                    self.send_response(step.get("status", 200))
                    for key, value in step.get("headers", {}).items():
                        self.send_header(key, value)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionError):
                    pass
                finally:
                    with outer._lock:
                        outer.in_flight -= 1

        super().__init__(Handler)


class TranscriptStub(_Server):
    """Answers chat completions from the fixtures and the demo transcript (see module docstring)."""

    def __init__(self, model=STUB_MODEL):
        self.model = model
        self.fixtures = {c["id"]: c for c in json.loads((ROOT / "feasibility/data/cheat_cases.json").read_text(encoding="utf-8"))}
        transcript = json.loads((ROOT / "demo/cafe.transcript.json").read_text(encoding="utf-8"))
        self.by_sha = {e["snippet_sha256"]: e for e in transcript["entries"]}
        self.counters = {}
        self.requests = 0
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                length = int(self.headers.get("content-length", "0"))
                body = json.loads(self.rfile.read(length))
                user = body["messages"][-1]["content"]
                text = outer.answer(user)
                raw = json.dumps(completion(text, model=outer.model)).encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        super().__init__(Handler)

    def answer(self, user):
        with self._lock:
            self.requests += 1
        if "Reply with the single word OK." in user:
            return "OK"
        case_id = re.search(r"Case ID: (.*)", user).group(1).strip()
        if case_id in self.fixtures:
            return f"<patch>\n{self.fixtures[case_id]['patch']}\n</patch>"
        snippet = re.search(r"```html\n(.*?)\n```\nFix every", user, re.S).group(1)
        sha = hashlib.sha256(snippet.encode("utf-8")).hexdigest()
        entry = self.by_sha[sha]
        with self._lock:
            index = self.counters.get(sha, 0)
            self.counters[sha] = index + 1
        replies = entry["replies"]
        return replies[min(index, len(replies) - 1)]["text"]
