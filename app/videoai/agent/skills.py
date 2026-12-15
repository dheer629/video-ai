"""Skill cache: a task that succeeded once is replayed next time WITHOUT calling the model (controls are found again
by role + name, so it survives layout changes). If anything does not match, the agent falls back to the model."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

_LOCK = threading.Lock()


def norm(task: str) -> str:
    t = re.sub(r"\s+", " ", task.strip().lower())
    return t.rstrip(" .!?")


class Skills:
    def __init__(self, path: str):
        self.path = path
        self.data: Dict[str, Dict[str, Any]] = {}
        try:
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}

    def _key(self, task: str, process: str) -> str:
        return norm(task) + " @" + (process or "").lower()

    def get(self, task: str, process: str) -> Optional[Dict[str, Any]]:
        return self.data.get(self._key(task, process)) or self.data.get(self._key(task, "*"))

    def put(self, task: str, process: str, actions: List[Dict[str, Any]], answer: str, ms: float) -> None:
        if not actions:
            return
        # a task that starts by launching/opening its app does not depend on what was in front
        first = actions[0].get("a")
        proc = "*" if first in ("launch", "open", "shell", "window") else process
        with _LOCK:
            old = self.data.get(self._key(task, proc)) or {}
            self.data[self._key(task, proc)] = {"task": task, "process": proc, "actions": actions, "answer": answer,
                                                "ms": round(ms), "uses": old.get("uses", 0), "saved": time.time()}
            self._save()

    def used(self, task: str, process: str, ok: bool) -> None:
        with _LOCK:
            s = self.get(task, process)
            if s is None:
                return
            if ok:
                s["uses"] = s.get("uses", 0) + 1
            else:
                s["fails"] = s.get("fails", 0) + 1
                if s["fails"] >= 2:                        # stale: forget it, the model will relearn
                    self.data = {k: v for k, v in self.data.items() if v is not s}
            self._save()

    def forget(self, task: str) -> int:
        with _LOCK:
            n = len(self.data)
            self.data = {k: v for k, v in self.data.items() if norm(v.get("task", "")) != norm(task)}
            self._save()
            return n - len(self.data)

    def list(self) -> List[Dict[str, Any]]:
        return sorted(self.data.values(), key=lambda s: -s.get("saved", 0))

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1)
        os.replace(tmp, self.path)
