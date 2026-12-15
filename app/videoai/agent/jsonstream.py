"""Pulls complete JSON objects out of a token stream the moment their closing brace arrives, so the first action
runs while the model is still writing the next ones. Tolerates code fences, prose and objects glued together."""
from __future__ import annotations

import json
from typing import Any, Dict, List


class JsonStream:
    def __init__(self):
        self.buf = ""
        self.depth = 0
        self.in_str = False
        self.esc = False
        self.start = -1
        self.pos = 0
        self.junk: List[str] = []

    def feed(self, text: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        self.buf += text
        i = self.pos
        b = self.buf
        while i < len(b):
            c = b[i]
            if self.in_str:
                if self.esc:
                    self.esc = False
                elif c == "\\":
                    self.esc = True
                elif c == '"':
                    self.in_str = False
            elif c == '"' and self.depth > 0:
                self.in_str = True
            elif c == "{":
                if self.depth == 0:
                    self.start = i
                self.depth += 1
            elif c == "}" and self.depth > 0:
                self.depth -= 1
                if self.depth == 0:
                    raw = b[self.start:i + 1]
                    try:
                        obj = json.loads(raw)
                        if isinstance(obj, dict):
                            out.append(obj)
                    except ValueError:
                        try:                       # common slip: single quotes / trailing comma
                            obj = json.loads(raw.replace(",}", "}").replace(", }", "}"))
                            if isinstance(obj, dict):
                                out.append(obj)
                        except ValueError:
                            self.junk.append(raw[:200])
                    self.start = -1
            i += 1
        # drop consumed text (keep an unfinished object)
        if self.depth == 0:
            self.buf, self.pos = "", 0
        else:
            self.buf = self.buf[self.start:]
            self.pos = len(self.buf)
            self.start = 0
        return out
