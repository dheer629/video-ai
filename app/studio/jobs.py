"""Persistent job queue in SQLite + the worker that runs jobs in child processes.

- Atomic claims (BEGIN IMMEDIATE + status check) and a per-user mutex: competing workers never run a job twice.
- Priorities, pause dispatch, cancel (process-tree kill), retry; a failed job records a recovery action.
- The GUI never renders itself: it enqueues and watches. A crashed worker leaves the editor usable, and a job found
  'running' with a dead worker is put back in the queue (or marked failed after 3 attempts)."""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import traceback
from typing import Any, Callable, Dict, List, Optional

from .db import DB

STATES = ("queued", "running", "done", "failed", "cancelled")


class Queue:
    def __init__(self, db: DB):
        self.db = db

    def add(self, kind: str, payload: Dict[str, Any], project_id: Optional[int] = None, priority: int = 0) -> int:
        return self.db.x("INSERT INTO jobs(kind,project_id,payload,status,priority,created) VALUES(?,?,?,?,?,?)",
                         (kind, project_id, json.dumps(payload, ensure_ascii=False), "queued", priority, time.time()))

    def list(self, limit: int = 200) -> List[Dict[str, Any]]:
        out = []
        for r in self.db.q("SELECT * FROM jobs ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,"
                           " priority DESC, id DESC LIMIT ?", (limit,)):
            d = dict(r)
            d["payload"] = json.loads(d["payload"])
            out.append(d)
        return out

    def get(self, jid: int) -> Dict[str, Any]:
        d = dict(self.db.one("SELECT * FROM jobs WHERE id=?", (jid,)))
        d["payload"] = json.loads(d["payload"])
        return d

    def claim(self, worker: str) -> Optional[Dict[str, Any]]:
        if self.paused():
            return None
        with self.db.tx() as c:
            r = c.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY priority DESC, id LIMIT 1").fetchone()
            if not r:
                return None
            n = c.execute("UPDATE jobs SET status='running', worker=?, started=?, attempts=attempts+1, progress=0,"
                          " error=NULL, recovery=NULL WHERE id=? AND status='queued'", (worker, time.time(), r["id"])).rowcount
            if n != 1:
                return None
        return self.get(r["id"])

    def progress(self, jid: int, p: float, eta: Optional[float] = None) -> None:
        self.db.x("UPDATE jobs SET progress=?, eta=? WHERE id=?", (round(p, 4), eta, jid))

    def finish(self, jid: int, output: str = "", error: str = "", recovery: str = "", cancelled: bool = False) -> None:
        st = "cancelled" if cancelled else ("failed" if error else "done")
        self.db.x("UPDATE jobs SET status=?, output=?, error=?, recovery=?, finished=?, progress=CASE WHEN ?='done'"
                  " THEN 1 ELSE progress END, pid=NULL WHERE id=?", (st, output, error or None, recovery or None,
                                                                    time.time(), st, jid))

    def cancel(self, jid: int) -> None:
        self.db.x("UPDATE jobs SET cancel=1 WHERE id=? AND status='running'", (jid,))
        self.db.x("UPDATE jobs SET status='cancelled', finished=? WHERE id=? AND status='queued'", (time.time(), jid))

    def cancelled(self, jid: int) -> bool:
        r = self.db.one("SELECT cancel FROM jobs WHERE id=?", (jid,))
        return bool(r and r["cancel"])

    def retry(self, jid: int) -> None:
        self.db.x("UPDATE jobs SET status='queued', cancel=0, progress=0, error=NULL, recovery=NULL, finished=NULL"
                  " WHERE id=? AND status IN ('failed','cancelled')", (jid,))

    def reprioritize(self, jid: int, delta: int) -> None:
        self.db.x("UPDATE jobs SET priority=priority+? WHERE id=?", (delta, jid))

    def pause(self, on: bool) -> None:
        self.db.put("dispatch_paused", bool(on))

    def paused(self) -> bool:
        return bool(self.db.get("dispatch_paused", False))

    def recover(self, alive: Callable[[str], bool]) -> int:
        """Jobs left 'running' by a worker that no longer exists go back to the queue (max 3 attempts)."""
        n = 0
        for r in self.db.q("SELECT id, worker, attempts FROM jobs WHERE status='running'"):
            if not alive(r["worker"] or ""):
                if r["attempts"] >= 3:
                    self.finish(r["id"], error="worker stopped 3 times", recovery="Check the log, then Retry")
                else:
                    self.db.x("UPDATE jobs SET status='queued', worker=NULL WHERE id=?", (r["id"],))
                n += 1
        return n


# ------------------------------------------------------------------------------------------------ worker
class Mutex:
    """Per-user single-worker lock: a named mutex on Windows, an exclusive lock file elsewhere."""

    def __init__(self, name: str, lockdir: str):
        self.name, self.lockdir, self.h = name, lockdir, None

    def acquire(self) -> bool:
        if sys.platform == "win32":
            import ctypes
            self.h = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\" + self.name)
            return ctypes.windll.kernel32.GetLastError() != 183      # ERROR_ALREADY_EXISTS
        import fcntl
        os.makedirs(self.lockdir, exist_ok=True)
        self.h = open(os.path.join(self.lockdir, self.name + ".lock"), "w")
        try:
            fcntl.flock(self.h, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def release(self) -> None:
        if self.h is None:
            return
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.CloseHandle(self.h)
        else:
            self.h.close()
        self.h = None


def worker_id() -> str:
    return "%s:%d" % (socket.gethostname(), os.getpid())


def pid_alive(wid: str) -> bool:
    try:
        host, pid = wid.rsplit(":", 1)
        if host != socket.gethostname():
            return True
        pid = int(pid)
    except ValueError:
        return False
    if sys.platform == "win32":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259                     # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def run_job(studio, job: Dict[str, Any]) -> str:
    """Executes one job in this process (the worker process). Returns the output path."""
    from . import render
    from .timeline import Timeline
    q = studio.queue
    p = job["payload"]
    t0 = time.time()

    def prog(x: float) -> None:
        el = time.time() - t0
        q.progress(job["id"], x, eta=(el / x - el) if x > 0.02 else None)

    if job["kind"] == "render":
        tl = Timeline.from_json(studio.db.one("SELECT data FROM timeline_versions WHERE project_id=? AND version=?",
                                              (p["project_id"], p["version"]))["data"])
        assets = {a["id"]: a for a in studio.lib.assets(p["project_id"])}
        missing = [a["label"] for i in (i for t in tl.tracks for i in t.items if i.asset)
                   for a in [assets.get(i.asset)] if a and studio.lib.check(a["id"]) != "ok"]
        if missing:
            raise FileNotFoundError("source missing or changed: %s - relink it in the media panel" % ", ".join(missing))
        work = os.path.join(studio.cache, "work", "job%d" % job["id"])
        r = render.render(tl, assets, p["output"], work, preset=p.get("preset", "vertical_1080"),
                          preview=bool(p.get("preview")), encoder=p.get("encoder", "auto"), progress=prog,
                          cancel=lambda: q.cancelled(job["id"]))
        if not p.get("preview"):
            from . import media
            studio.db.x("INSERT INTO renders(project_id,job_id,timeline_version,output,sha256,preset,settings,validation,"
                        "app_version,ffmpeg_version,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (p["project_id"], job["id"], p["version"], p["output"], media.sha256(p["output"]),
                         p.get("preset", "vertical_1080"), json.dumps({k: r[k] for k in ("encoder", "warnings", "seconds")}),
                         json.dumps(r["validation"]["loudness"] | {"ok": r["validation"]["ok"]}), studio.version,
                         media.version(), time.time()))
        return p["output"]
    if job["kind"] == "cache":
        studio.lib.build_cache(p["asset_id"], proxies=p.get("proxies", True))
        return ""
    raise ValueError("unknown job kind %s" % job["kind"])


def serve(studio, once: bool = False, poll: float = 0.5, stop: Optional[threading.Event] = None,
          idle_exit: float = 0) -> int:
    """Worker loop: VideoStudioWorker.exe runs this. Returns the number of jobs run."""
    from . import render
    m = Mutex("VideoStudioWorker-%s" % os.environ.get("USERNAME", os.environ.get("USER", "user")),
              os.path.join(studio.root, "locks"))
    if not m.acquire():
        return 0                                     # another worker already serves this user
    wid = worker_id()
    n = 0
    try:
        studio.queue.recover(pid_alive)
        idle_since = time.time()
        while not (stop and stop.is_set()):
            job = studio.queue.claim(wid)
            if not job:
                if once or (idle_exit and time.time() - idle_since > idle_exit):
                    break
                time.sleep(poll)
                continue
            idle_since = time.time()
            studio.db.x("UPDATE jobs SET pid=? WHERE id=?", (os.getpid(), job["id"]))
            try:
                out = run_job(studio, job)
                studio.queue.finish(job["id"], output=out)
            except render.Cancelled:
                studio.queue.finish(job["id"], cancelled=True)
            except FileNotFoundError as exc:
                studio.queue.finish(job["id"], error=str(exc), recovery="Relink the missing media, then Retry")
            except MemoryError:
                studio.queue.finish(job["id"], error="out of memory", recovery="Close other apps or use a smaller preset, then Retry")
            except OSError as exc:
                rec = "Free disk space, then Retry" if getattr(exc, "errno", 0) == 28 else "Check the output folder, then Retry"
                studio.queue.finish(job["id"], error=str(exc), recovery=rec)
            except Exception as exc:  # noqa: BLE001
                studio.log("job %d failed: %s" % (job["id"], traceback.format_exc(limit=3)))
                studio.queue.finish(job["id"], error=str(exc)[:500], recovery="See the log; Retry, or try the CPU encoder")
            n += 1
            idle_since = time.time()
    finally:
        m.release()
    return n
