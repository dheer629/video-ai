import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))


class Scripted:
    """A fake model: returns the scripted replies in order, streamed in small chunks like a real API."""

    def __init__(self, replies, chunk=7, delay=0.0):
        self.replies = list(replies)
        self.calls = []
        self.chunk = chunk
        self.delay = delay

    def __call__(self, system, messages, on_delta, stop, on_reason=None):
        self.calls.append(messages)
        r = self.replies.pop(0) if self.replies else '{"a":"fail","reason":"script ended"}'
        if callable(r):
            r = r(messages)
        for i in range(0, len(r), self.chunk):
            if stop.is_set():
                break
            on_delta(r[i:i + self.chunk])
            if self.delay:
                time.sleep(self.delay)
        return {"usage": {"prompt_tokens": 100, "completion_tokens": len(r) // 4}}


@pytest.fixture
def scripted():
    return Scripted


class MockOpenAI:
    """Local OpenAI-compatible server speaking SSE, so the real AI client (ai.chat) is exercised end to end."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        mock = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body = json.dumps({"data": [{"id": "mock/fast"}, {"id": "mock/vision"}]}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                n = int(self.headers.get("content-length") or 0)
                mock.requests.append(json.loads(self.rfile.read(n) or b"{}"))
                text = mock.replies.pop(0) if mock.replies else '{"a":"fail","reason":"no more"}'
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                for i in range(0, len(text), 9):
                    d = {"choices": [{"index": 0, "delta": {"content": text[i:i + 9]}}]}
                    self.wfile.write(("data: " + json.dumps(d) + "\n\n").encode())
                    self.wfile.flush()
                d = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": 50, "completion_tokens": 20}}
                self.wfile.write(("data: " + json.dumps(d) + "\n\ndata: [DONE]\n\n").encode())
                self.wfile.flush()

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d/v1" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def mock_openai():
    servers = []

    def make(replies):
        m = MockOpenAI(replies)
        servers.append(m)
        return m
    yield make
    for s in servers:
        s.close()


# studio tests import the package from app/
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
