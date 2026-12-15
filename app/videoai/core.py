"""Application core: settings, keys, the desktop backend, the skill cache and running tasks. The HTTP API and the
command line both call into this."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from . import __version__
from .agent.loop import Agent
from .agent.skills import Skills
from .llm import ai, sso
from .llm.secretstore import SecretStore

DEFAULTS: Dict[str, Any] = {
    "provider": "openrouter", "model": "", "url": "", "vision_model": "", "max_tokens": 8192, "temperature": 0,
    "confirm": "risky", "shell_auto_readonly": True, "skills": True, "max_turns": 40, "max_seconds": 600,
    "max_nodes": 400, "hotkey_show": "ctrl+alt+space", "hotkey_stop": "ctrl+alt+esc",
    "net": {"proxy": "system", "ca_file": "", "timeout": 120},
}
# fast, capable, cheap defaults per provider for driving the desktop (the user can pick any model)
FAST_MODEL = {"openrouter": "google/gemini-2.5-flash", "openai": "gpt-4.1-mini", "anthropic": "claude-haiku-4-5",
              "gemini": "gemini-2.5-flash", "groq": "llama-3.3-70b-versatile", "cerebras": "llama-3.3-70b",
              "mistral": "mistral-small-latest", "deepseek": "deepseek-chat", "xai": "grok-3-mini"}


def user_dir_default() -> str:
    base = os.environ.get("APPDATA") if sys.platform == "win32" else os.path.expanduser("~/.config")
    return os.path.join(base or os.path.expanduser("~"), "video-ai")


class Core:
    def __init__(self, user_dir: Optional[str] = None, desktop=None):
        self.user_dir = user_dir or user_dir_default()
        os.makedirs(self.user_dir, exist_ok=True)
        self.settings = self._load()
        self.secrets = SecretStore(self.user_dir)
        self.skills = Skills(os.path.join(self.user_dir, "skills.json"))
        self.sso = sso.SsoSession()
        self._desktop = desktop
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.history: List[Dict[str, Any]] = []

    # ---------------------------------------------------------------------------------------------- settings
    def _path(self) -> str:
        return os.path.join(self.user_dir, "settings.json")

    def _load(self) -> Dict[str, Any]:
        s = json.loads(json.dumps(DEFAULTS))
        try:
            with open(self._path(), encoding="utf-8") as f:
                s.update(json.load(f))
        except (OSError, ValueError):
            pass
        return s

    def save_settings(self, upd: Dict[str, Any]) -> Dict[str, Any]:
        key = upd.pop("key", None)
        for k, v in upd.items():
            if k in DEFAULTS:
                self.settings[k] = v
        if key is not None:
            self.secrets.set("key:" + self.settings["provider"], key.strip() or None)
        with open(self._path(), "w", encoding="utf-8") as f:
            json.dump(self.settings, f, indent=1)
        return self.public_settings()

    def public_settings(self) -> Dict[str, Any]:
        pid = self.settings["provider"]
        return {**self.settings, "has_key": bool(self.secrets.get("key:" + pid)) or pid in ("ollama", "lmstudio"),
                "providers": [{"id": p["id"], "label": p["label"], "sso": p.get("sso", ""), "keyurl": p.get("keyurl", "")}
                              for p in ai.presets()],
                "default_model": FAST_MODEL.get(pid, ai.PROVIDERS.get(pid, {}).get("model", "")),
                "version": __version__, "desktop": self.desktop.name, "skills_count": len(self.skills.data)}

    def provider(self, model: str = "") -> Dict[str, Any]:
        s = self.settings
        pid = s["provider"]
        p = {"id": pid, "model": model or s.get("model") or FAST_MODEL.get(pid) or ai.PROVIDERS.get(pid, {}).get("model", ""),
             "token": self.secrets.get("key:" + pid) or "", "max_tokens": int(s.get("max_tokens") or 8192),
             "temperature": s.get("temperature", 0)}
        if s.get("url"):
            p["url"] = s["url"]
        return p

    def llm(self, model: str = ""):
        p = self.provider(model)
        net = ai.Net(self.settings.get("net"))
        limiter = ai.Limiter(2) if hasattr(ai, "Limiter") else None

        def call(system, messages, on_delta, stop, on_reason=None):
            if not p["token"] and p["id"] not in ("ollama", "lmstudio", "custom"):
                raise RuntimeError("No API key for %s - open Settings and add one (or sign in)." % p["id"])
            return ai.chat(p, net, system, messages, on_delta, stop, on_reason=on_reason, limiter=limiter, tries=4,
                           max_wait=30, reasoning_fallback=False)
        return call

    def models(self) -> List[Dict[str, Any]]:
        return ai.list_models(self.provider(), ai.Net(self.settings.get("net")))

    def sign_in(self) -> Dict[str, Any]:
        pid = self.settings["provider"]
        if pid != "openrouter":
            raise RuntimeError("Browser sign-in is available for OpenRouter; for %s paste an API key." % pid)
        net = ai.Net(self.settings.get("net"))

        def work(sess):
            r = sso.openrouter_sign_in(sess, net)
            self.secrets.set("key:openrouter", r["key"])
            return {"ok": True}
        return self.sso.start("openrouter", work)

    # ---------------------------------------------------------------------------------------------- desktop
    @property
    def desktop(self):
        if self._desktop is None:
            if sys.platform == "win32":
                from .desktop.windows import WindowsDesktop
                self._desktop = WindowsDesktop()
            else:
                from .desktop.sim import SimDesktop
                self._desktop = SimDesktop()
        return self._desktop

    # ---------------------------------------------------------------------------------------------- jobs
    def run(self, task: str, llm=None) -> str:
        jid = uuid.uuid4().hex[:10]
        job = {"id": jid, "task": task, "status": "running", "events": [], "ver": 0, "stop": threading.Event(),
               "ask": None, "result": None, "started": time.time()}
        with self.lock:
            for j in self.jobs.values():                # one task drives the PC at a time
                if j["status"] == "running":
                    j["stop"].set()
            self.jobs[jid] = job

        def emit(ev):
            with self.cond:
                ev["t"] = round((time.time() - job["started"]) * 1000)
                job["events"].append(ev)
                job["ver"] += 1
                self.cond.notify_all()

        def confirm(q: str) -> bool:
            return self._ask(job, emit, q, "confirm") == "yes"

        def ask_user(q: str) -> str:
            return self._ask(job, emit, q, "text")

        vis = self.settings.get("vision_model") or ""

        def go():
            agent = Agent(self.desktop, llm or self.llm(), self.settings, self.skills, emit, confirm, ask_user,
                          vision_llm=self.llm(vis) if vis and llm is None else None)
            res = agent.run(task, job["stop"])
            with self.cond:
                job["status"] = res["status"]
                job["result"] = {k: v for k, v in res.items() if k != "steps"}
                job["ver"] += 1
                self.cond.notify_all()
            self.history.insert(0, {"task": task, **job["result"]})
            del self.history[50:]
        threading.Thread(target=go, daemon=True, name="task-" + jid).start()
        return jid

    def _ask(self, job, emit, q: str, kind: str) -> str:
        aid = uuid.uuid4().hex[:8]
        ev = threading.Event()
        job["ask"] = {"id": aid, "q": q, "kind": kind, "ev": ev, "answer": ""}
        emit({"type": "ask", "id": aid, "q": q, "kind": kind})
        while not ev.wait(0.2):
            if job["stop"].is_set():
                break
        a = job["ask"]["answer"] if job.get("ask") else ""
        job["ask"] = None
        emit({"type": "answered", "id": aid, "answer": a if kind == "text" else ("allowed" if a == "yes" else "declined")})
        return a

    def answer(self, jid: str, aid: str, answer: str) -> bool:
        job = self.jobs.get(jid)
        if not job or not job.get("ask") or job["ask"]["id"] != aid:
            return False
        job["ask"]["answer"] = answer
        job["ask"]["ev"].set()
        return True

    def stop(self, jid: str = "") -> int:
        n = 0
        for j in self.jobs.values():
            if (not jid or j["id"] == jid) and j["status"] == "running":
                j["stop"].set()
                n += 1
        return n

    def poll(self, jid: str, n: int, timeout: float = 20.0) -> Dict[str, Any]:
        """Long poll: returns as soon as there are events after the first n (or the task ends)."""
        with self.cond:
            job = self.jobs.get(jid)
            if not job:
                return {"error": "no such task"}
            end = time.time() + timeout
            while len(job["events"]) <= n and job["status"] == "running" and time.time() < end:
                self.cond.wait(min(1.0, max(0.01, end - time.time())))
            return {"id": jid, "status": job["status"], "events": job["events"][n:], "n": len(job["events"]),
                    "result": job["result"]}

    def wait(self, jid: str, timeout: float = 900) -> Dict[str, Any]:
        end = time.time() + timeout
        while time.time() < end:
            j = self.jobs[jid]
            if j["status"] != "running":
                return j["result"]
            time.sleep(0.05)
        self.stop(jid)
        return {"status": "timeout"}
