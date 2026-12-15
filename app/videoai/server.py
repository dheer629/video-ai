"""Local HTTP API for the command bar (loopback only, random port, per-launch token)."""
from __future__ import annotations

import json
import mimetypes
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict
from urllib.parse import parse_qs, urlparse

from .core import Core


def web_dir() -> str:
    import sys
    base = getattr(sys, "_MEIPASS", os.path.join(os.path.dirname(__file__), ".."))
    return os.path.join(base, "web")


class Server:
    def __init__(self, core: Core, port: int = 0):
        self.core = core
        self.token = secrets.token_urlsafe(16)
        api = self
        routes: Dict[str, Callable[[Dict[str, Any]], Any]] = {
            "state": lambda b: core.public_settings(),
            "settings": lambda b: core.save_settings(b),
            "models": lambda b: core.models(),
            "signin": lambda b: core.sign_in(),
            "signin_status": lambda b: core.sso.status(),
            "run": lambda b: {"id": core.run(str(b.get("task", "")).strip())},
            "poll": lambda b: core.poll(b["id"], int(b.get("n", 0)), float(b.get("timeout", 20))),
            "stop": lambda b: {"stopped": core.stop(b.get("id", ""))},
            "answer": lambda b: {"ok": core.answer(b["id"], b["aid"], str(b.get("answer", "")))},
            "skills": lambda b: core.skills.list(),
            "forget_skill": lambda b: {"removed": core.skills.forget(b.get("task", ""))},
            "history": lambda b: core.history,
            "snapshot": lambda b: {"text": core.desktop.snapshot().text},
        }

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, code: int, body: bytes, ctype: str):
                self.send_response(code)
                self.send_header("content-type", ctype)
                self.send_header("content-length", str(len(body)))
                self.send_header("cache-control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                u = urlparse(self.path)
                path = u.path.lstrip("/") or "index.html"
                if path == "index.html" and parse_qs(u.query).get("t", [""])[0] != api.token:
                    return self._send(403, b"forbidden", "text/plain")
                f = os.path.normpath(os.path.join(web_dir(), path))
                if not f.startswith(os.path.normpath(web_dir())) or not os.path.isfile(f):
                    return self._send(404, b"not found", "text/plain")
                with open(f, "rb") as fh:
                    self._send(200, fh.read(), mimetypes.guess_type(f)[0] or "application/octet-stream")

            def do_POST(self):  # noqa: N802
                u = urlparse(self.path)
                if self.headers.get("x-token") != api.token:
                    return self._send(403, b'{"error":"forbidden"}', "application/json")
                name = u.path.rsplit("/", 1)[-1]
                n = int(self.headers.get("content-length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                    out = {"ok": True, "data": routes[name](body)}
                except KeyError as exc:
                    out = {"ok": False, "error": "unknown call or missing field %s" % exc}
                except Exception as exc:  # noqa: BLE001
                    out = {"ok": False, "error": str(exc)}
                self._send(200, json.dumps(out, default=str).encode(), "application/json")

        self.srv = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.srv.daemon_threads = True
        self.url = "http://127.0.0.1:%d/index.html?t=%s" % (self.srv.server_address[1], self.token)

    def start(self):
        threading.Thread(target=self.srv.serve_forever, daemon=True, name="http").start()
        return self

    def close(self):
        self.srv.shutdown()
