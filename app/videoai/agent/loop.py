"""The agent loop.

  observe (UI Automation text, ~50-300 ms)  ->  model streams JSON actions  ->  each action runs the moment its line
  is complete (while the model is still writing)  ->  observe again  ->  ...  ->  done

Speed comes from: text instead of screenshots, batching several actions per model call, executing during the stream,
UIA patterns instead of mouse hunting, and the skill cache (no model call at all for a task it has done before)."""
from __future__ import annotations

import queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from ..desktop.base import Desktop, DesktopError
from ..desktop.model import Elem, Snapshot, find, match
from . import prompts, safety
from .jsonstream import JsonStream
from .skills import Skills

BARRIER = {"observe", "look", "ask", "done", "fail", "find", "launch", "open", "window"}
ID_ACTIONS = {"invoke", "set_value", "toggle", "expand", "collapse", "select", "focus", "click", "scroll", "type"}


class Stop(Exception):
    pass


class Agent:
    def __init__(self, desktop: Desktop, llm: Callable[..., Dict[str, Any]], settings: Optional[Dict[str, Any]] = None,
                 skills: Optional[Skills] = None, emit: Callable[[Dict[str, Any]], None] = lambda e: None,
                 confirm: Callable[[str], bool] = lambda q: False, ask_user: Callable[[str], str] = lambda q: "",
                 vision_llm: Optional[Callable[..., Dict[str, Any]]] = None):
        self.d = desktop
        self.llm = llm
        self.vision_llm = vision_llm
        self.s = dict(settings or {})
        self.skills = skills
        self.emit = emit
        self.confirm = confirm
        self.ask_user = ask_user

    # ------------------------------------------------------------------------------------------- public
    def run(self, task: str, stop: Optional[threading.Event] = None) -> Dict[str, Any]:
        stop = stop or threading.Event()
        t0 = time.perf_counter()
        st: Dict[str, Any] = {"task": task, "steps": [], "turns": 0, "llm_ms": 0.0, "act_ms": 0.0, "obs_ms": 0.0,
                              "usage": {}, "first_action_ms": None, "t0": t0, "replayed": False}
        self._st = st
        try:
            snap = self._observe(st)
            proc = snap.process
            res = None
            if self.skills and self.s.get("skills", True):
                sk = self.skills.get(task, proc)
                if sk:
                    res = self._replay(sk, st, stop)
                    self.skills.used(task, proc, res is not None)
            if res is None:
                res = self._model_loop(task, snap, st, stop)
                if res["status"] == "done" and self.skills and self.s.get("skills", True) and st.get("record"):
                    self.skills.put(task, proc, st["record"], res.get("answer", ""), (time.perf_counter() - t0) * 1000)
        except Stop:
            res = {"status": "stopped", "answer": "Stopped."}
        except Exception as exc:  # noqa: BLE001
            res = {"status": "error", "answer": "%s: %s" % (type(exc).__name__, exc)}
        res.update({"ms": round((time.perf_counter() - t0) * 1000), "turns": st["turns"], "steps": st["steps"],
                    "llm_ms": round(st["llm_ms"]), "act_ms": round(st["act_ms"]), "obs_ms": round(st["obs_ms"]),
                    "first_action_ms": st["first_action_ms"], "usage": st["usage"], "replayed": st["replayed"]})
        self.emit({"type": "end", **{k: v for k, v in res.items() if k != "steps"}})
        return res

    # ------------------------------------------------------------------------------------------- model loop
    def _model_loop(self, task: str, snap: Snapshot, st: Dict[str, Any], stop: threading.Event) -> Dict[str, Any]:
        max_turns = int(self.s.get("max_turns", 40))
        max_s = float(self.s.get("max_seconds", 600))
        st["record"] = []
        history: List[Dict[str, Any]] = []
        pending_note = ""
        image = None
        while True:
            if stop.is_set():
                raise Stop()
            if st["turns"] >= max_turns:
                return {"status": "fail", "answer": "Gave up after %d model turns." % max_turns}
            if time.perf_counter() - st["t0"] > max_s:
                return {"status": "fail", "answer": "Gave up after %d s." % max_s}
            st["turns"] += 1
            user = ("Task: %s\n\n" % task if not history else "") + (pending_note + "\n\n" if pending_note else "") \
                + "Current screen (snapshot %d):\n%s" % (snap.gen, snap.text)
            msg: Dict[str, Any] = {"role": "user", "content": user}
            if image:
                msg["parts"] = [{"type": "text", "text": prompts.LOOK_NOTE % (image["scale"], image["origin"])},
                                {"type": "image", "mime": image["mime"], "data": image["data"]}]
            msgs = self._compact(history) + [msg]
            outcome = self._turn(msgs, snap, st, stop, use_vision=bool(image))
            history += [{"role": "user", "content": user}, {"role": "assistant", "content": outcome["said"] or "(nothing)"}]
            image = None
            if outcome.get("final"):
                return outcome["final"]
            if outcome.get("look"):
                try:
                    image = self.d.screenshot(snap.hwnd)
                except Exception as exc:  # noqa: BLE001
                    outcome["results"].append("look: screenshot failed (%s)" % exc)
            pending_note = "Results:\n" + "\n".join(outcome["results"]) if outcome["results"] else \
                "You wrote no valid action. Reply with JSON action lines only."
            snap = self._observe(st)
            if outcome.get("found"):
                snap = self._add_found(snap, outcome["found"])

    def _compact(self, history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Keeps every action and result but only the newest snapshot text, so the prompt stays small and cacheable."""
        out = []
        for m in history:
            c = m["content"]
            if m["role"] == "user" and "Current screen (snapshot" in c:
                c = c.split("Current screen (snapshot", 1)[0] + "(older screen omitted)"
            out.append({"role": m["role"], "content": c})
        return out

    def _turn(self, msgs, snap: Snapshot, st, stop: threading.Event, use_vision: bool) -> Dict[str, Any]:
        parser = JsonStream()
        q: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        cut = threading.Event()                   # stop streaming: a barrier or error was reached
        both = _AnyEvent(stop, cut)
        out: Dict[str, Any] = {"results": [], "said": "", "final": None, "look": False, "found": None}
        said: List[str] = []

        def worker():
            while True:
                a = q.get()
                if a is None:
                    return
                if cut.is_set() or stop.is_set():
                    continue
                ok, barrier = self._exec(a, snap, st, out)
                if not ok or barrier:
                    cut.set()

        th = threading.Thread(target=worker, daemon=True)
        th.start()

        def on_delta(t: str):
            said.append(t)
            for a in parser.feed(t):
                if not cut.is_set():
                    q.put(a)

        def on_reason(t: str):
            self.emit({"type": "think", "text": t})

        t1 = time.perf_counter()
        llm = self.vision_llm if (use_vision and self.vision_llm) else self.llm
        try:
            r = llm(prompts.SYSTEM, msgs, on_delta, both, on_reason=on_reason)
            for k, v in (r.get("usage") or {}).items():
                st["usage"][k] = st["usage"].get(k, 0) + v
        except Exception as exc:  # noqa: BLE001
            if stop.is_set():
                raise Stop()
            if not cut.is_set():
                q.put(None)
                th.join()
                raise
        finally:
            st["llm_ms"] += (time.perf_counter() - t1) * 1000
        q.put(None)
        th.join()
        if stop.is_set():
            raise Stop()
        out["said"] = "".join(said)[:4000]
        if parser.junk:
            out["results"].append("ignored unparseable output: %s" % parser.junk[0])
        return out

    # ------------------------------------------------------------------------------------------- actions
    def _exec(self, a: Dict[str, Any], snap: Snapshot, st, out) -> "tuple[bool, bool]":
        """Runs one action. Returns (ok, barrier)."""
        kind = str(a.get("a") or a.get("action") or "").lower()
        a["a"] = kind
        elem: Optional[Elem] = None
        t = time.perf_counter()
        step = {"a": kind, "args": {k: v for k, v in a.items() if k != "a"}, "status": "run"}
        if "id" in a:
            try:
                elem = snap.by_id.get(int(a["id"]))
            except (TypeError, ValueError):
                elem = None
            if elem is None and kind in ID_ACTIONS and not (kind in ("click", "scroll", "type") and "x" in a or kind == "type"):
                return self._result(step, st, out, False, "no control [%s] in snapshot %d" % (a.get("id"), snap.gen), t)
            if elem is not None:
                step["target"] = "%s \"%s\"" % (elem.role, elem.name)
        q = safety.check(a, elem, dict(self.s, _app=snap.process))
        if q:
            step["status"] = "ask"
            self.emit({"type": "step", **step, "question": q})
            if not self.confirm(q):
                out["final"] = {"status": "declined", "answer": "You declined: %s" % q.split("\n")[0]}
                return self._result(step, st, out, False, "declined by user", t, barrier=True)
        try:
            msg, barrier = self._do(kind, a, elem, snap, out)
        except (DesktopError, OSError, ValueError, KeyError) as exc:
            return self._result(step, st, out, False, str(exc), t)
        except Exception as exc:  # noqa: BLE001
            return self._result(step, st, out, False, "%s: %s" % (type(exc).__name__, exc), t)
        if kind not in ("observe", "look", "find", "read", "wait", "done", "fail", "ask"):
            rec = dict(a)
            if elem is not None:
                rec.pop("id", None)
                rec["el"] = elem.descriptor()
            st.setdefault("record", []).append(rec)
        return self._result(step, st, out, True, msg, t, barrier=barrier)

    def _result(self, step, st, out, ok, msg, t, barrier=False):
        ms = (time.perf_counter() - t) * 1000
        st["act_ms"] += ms
        if st["first_action_ms"] is None and step["a"] not in ("observe", "done", "fail"):
            st["first_action_ms"] = round((time.perf_counter() - st["t0"]) * 1000)
        step.update({"status": "ok" if ok else "error", "result": str(msg)[:2000], "ms": round(ms, 1)})
        st["steps"].append(step)
        self.emit({"type": "step", **step})
        if step["a"] not in ("done",):
            out["results"].append("%s %s: %s" % ("✓" if ok else "✗", safety.describe(
                {"a": step["a"], **step["args"]}), msg))
        return ok, barrier

    def _do(self, kind: str, a: Dict[str, Any], e: Optional[Elem], snap: Snapshot, out) -> "tuple[str, bool]":
        d = self.d
        if kind == "invoke":
            return d.invoke(e), False
        if kind == "set_value":
            return d.set_value(e, str(a.get("text", ""))), False
        if kind == "type":
            if e is not None:
                d.focus_elem(e)
            return d.type_text(str(a.get("text", ""))), False
        if kind == "key":
            return d.key(str(a.get("keys") or a.get("key") or "")), False
        if kind == "toggle":
            return d.toggle(e), False
        if kind in ("expand", "collapse"):
            return d.expand(e, kind == "expand"), False
        if kind == "select":
            return d.select(e), False
        if kind == "focus":
            return d.focus_elem(e), False
        if kind == "click":
            if e is not None:
                return d.click_elem(e, a.get("button", "left"), bool(a.get("double"))), False  # type: ignore[attr-defined]
            return d.click(int(a["x"]), int(a["y"]), a.get("button", "left"), bool(a.get("double"))), False
        if kind == "scroll":
            x, y = (e.center if e is not None else (a.get("x"), a.get("y")))
            return d.scroll(x, y, int(a.get("dy", -3))), False
        if kind == "launch":
            return d.launch(str(a.get("app", ""))), True
        if kind == "open":
            return d.open_path(str(a.get("path", ""))), True
        if kind == "window":
            w = d.focus_window(str(a.get("title", "")))
            return 'now in front: "%s"' % w.get("title"), True
        if kind == "shell":
            return d.shell(str(a.get("cmd", "")), float(self.s.get("shell_timeout", 60))), False
        if kind == "find":
            hits = find(snap, str(a.get("query", "")), str(a.get("role", "")))
            out["found"] = hits[:30]
            return "%d match(es); listed in the next snapshot" % len(hits), True
        if kind == "read":
            return "clipboard: %r" % d.clipboard()[:2000], False
        if kind == "wait":
            time.sleep(min(5.0, max(0.0, float(a.get("ms", 300)) / 1000)))
            return "waited", False
        if kind == "look":
            out["look"] = True
            return "screenshot will be attached", True
        if kind == "observe":
            return "observing", True
        if kind == "ask":
            ans = self.ask_user(str(a.get("question", "")))
            return "user answered: %s" % (ans or "(no answer)"), True
        if kind == "done":
            out["final"] = {"status": "done", "answer": str(a.get("answer", "Done."))}
            return "done", True
        if kind == "fail":
            out["final"] = {"status": "fail", "answer": str(a.get("reason", "Could not do it."))}
            return "failed", True
        raise ValueError("unknown action %r" % kind)

    # ------------------------------------------------------------------------------------------- helpers
    def _observe(self, st) -> Snapshot:
        snap = self.d.snapshot(max_nodes=int(self.s.get("max_nodes", 400)))
        st["obs_ms"] += snap.ms
        self.emit({"type": "observe", "gen": snap.gen, "title": snap.title, "process": snap.process,
                   "ms": round(snap.ms, 1), "nodes": len(snap.by_id)})
        return snap

    def _add_found(self, snap: Snapshot, hits: List[Elem]) -> Snapshot:
        n = max(snap.by_id or {0: None}) + 1
        extra = []
        for h in hits:
            m = match(snap, h.descriptor()) or h
            if m.id and m.id in snap.by_id and snap.by_id[m.id] is m:
                extra.append("[%d] %s \"%s\" (already listed)" % (m.id, m.role, m.name))
                continue
            m.id = n
            snap.by_id[n] = m
            extra.append("[%d] %s \"%s\"%s" % (n, m.role, m.name, " =%r" % m.value if m.value else ""))
            n += 1
        if extra:
            snap.text += "\nFind results:\n" + "\n".join(extra)
        return snap

    def _replay(self, sk: Dict[str, Any], st, stop: threading.Event) -> Optional[Dict[str, Any]]:
        """Runs a cached skill; None if it stops matching the screen (then the model takes over)."""
        st["replayed"] = True
        self.emit({"type": "status", "text": "replaying a learned skill (%d actions, no model call)" % len(sk["actions"])})
        out: Dict[str, Any] = {"results": [], "final": None, "look": False, "found": None}
        snap = None
        for a in sk["actions"]:
            if stop.is_set():
                raise Stop()
            a = dict(a)
            if "el" in a:
                snap = self._observe(st)
                desc = a.pop("el")
                e = match(snap, desc)
                tries = 0
                while e is None and tries < 15:            # the window may still be opening
                    time.sleep(0.1)
                    tries += 1
                    snap = self._observe(st)
                    e = match(snap, desc)
                if e is None:
                    self.emit({"type": "status", "text": "skill no longer matches the screen - asking the model"})
                    st["replayed"] = False
                    return None
                a["id"] = e.id
            ok, _ = self._exec(a, snap or self._observe(st), st, out)
            if out.get("final"):
                return out["final"]
            if not ok:
                st["replayed"] = False
                return None
        return {"status": "done", "answer": sk.get("answer") or "Done (learned skill)."}


class _AnyEvent:
    """Looks like threading.Event to the AI client; set when either event is."""

    def __init__(self, *evs):
        self.evs = evs

    def is_set(self) -> bool:
        return any(e.is_set() for e in self.evs)

    def wait(self, t: Optional[float] = None) -> bool:
        end = time.time() + (t or 0)
        while not self.is_set():
            if t is not None and time.time() >= end:
                return False
            time.sleep(0.02)
        return True

    def set(self):
        self.evs[-1].set()
