"""Studio facade used by the GUI, the worker and tests: storage locations, database, library, queue, project
versions (every save is a new recoverable version), and starting the background worker process."""
from __future__ import annotations

import logging
import logging.handlers
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

from . import __version__
from .db import DB, app_dir
from .jobs import Queue
from .library import Library
from .timeline import Timeline


class Studio:
    def __init__(self, root: Optional[str] = None):
        self.root = root or app_dir()
        os.makedirs(self.root, exist_ok=True)
        self.version = __version__
        self.db = DB(os.path.join(self.root, "studio.sqlite"))
        self.cache = self.db.get("cache_dir") or os.path.join(self.root, "cache")
        self.lib = Library(self.db, self.cache)
        self.queue = Queue(self.db)
        self._log = logging.getLogger("videostudio")
        if not self._log.handlers:
            os.makedirs(os.path.join(self.root, "logs"), exist_ok=True)
            h = logging.handlers.RotatingFileHandler(os.path.join(self.root, "logs", "studio.log"),
                                                     maxBytes=2_000_000, backupCount=5, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s %(process)d %(levelname)s %(message)s"))
            self._log.addHandler(h)
            self._log.setLevel(logging.INFO)

    def log(self, msg: str) -> None:
        self._log.info(msg)

    # ------------------------------------------------------------------ project versions
    def save(self, pid: int, tl: Timeline, note: str = "") -> int:
        with self.db.tx() as c:
            v = (c.execute("SELECT MAX(version) FROM timeline_versions WHERE project_id=?", (pid,)).fetchone()[0] or 0) + 1
            c.execute("INSERT INTO timeline_versions(project_id,version,schema,data,note,created) VALUES(?,?,?,?,?,?)",
                      (pid, v, tl.schema, tl.to_json(), note, time.time()))
            c.execute("UPDATE projects SET updated=? WHERE id=?", (time.time(), pid))
        return v

    def load(self, pid: int, version: Optional[int] = None) -> Timeline:
        r = self.db.one("SELECT data FROM timeline_versions WHERE project_id=? AND version=?", (pid, version)) if version \
            else self.db.one("SELECT data FROM timeline_versions WHERE project_id=? ORDER BY version DESC LIMIT 1", (pid,))
        if not r:
            raise KeyError("project %s has no saved timeline" % pid)
        return Timeline.from_json(r["data"])

    def versions(self, pid: int) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.db.q("SELECT version, note, created FROM timeline_versions WHERE project_id=? "
                                           "ORDER BY version DESC", (pid,))]

    def latest_version(self, pid: int) -> int:
        return self.db.one("SELECT MAX(version) v FROM timeline_versions WHERE project_id=?", (pid,))["v"] or 0

    # ------------------------------------------------------------------ export
    def export_dir(self) -> str:
        d = self.db.get("export_dir") or os.path.join(os.path.expanduser("~"), "Videos", "Video Studio")
        os.makedirs(d, exist_ok=True)
        return d

    def enqueue_render(self, pid: int, preset: str = "vertical_1080", output: str = "", preview: bool = False,
                       encoder: str = "auto", priority: int = 0) -> int:
        v = self.latest_version(pid)
        name = self.db.one("SELECT name FROM projects WHERE id=?", (pid,))["name"]
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in name).strip() or "project"
        if not output:
            d = os.path.join(self.cache, "previews") if preview else self.export_dir()
            output = os.path.join(d, "%s - v%d - %s%s.mp4" % (safe, v, preset, " preview" if preview else ""))
        jid = self.queue.add("render", {"project_id": pid, "version": v, "preset": preset, "output": output,
                                         "preview": preview, "encoder": encoder}, pid, priority + (5 if preview else 0))
        return jid

    # ------------------------------------------------------------------ worker process
    def start_worker(self) -> Optional[subprocess.Popen]:
        """Starts VideoStudioWorker (or the source equivalent) unless one already runs for this user."""
        if getattr(sys, "frozen", False):
            exe = os.path.join(os.path.dirname(sys.executable), "VideoStudioWorker.exe")
            args = [exe, "--root", self.root]
        else:
            args = [sys.executable, "-I", os.path.join(os.path.dirname(os.path.dirname(__file__)), "studio_worker.py"),
                    "--root", self.root]
        flags = 0x08000000 | 0x00000200 if sys.platform == "win32" else 0     # no window, new process group
        return subprocess.Popen(args, creationflags=flags, close_fds=True,
                                start_new_session=(sys.platform != "win32"))
