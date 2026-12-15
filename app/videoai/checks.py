"""--selftest: the agent on the simulated desktop with a scripted model (any OS, no network).
--smoke: checks of the real Windows installation: UI Automation, input, capture, DPAPI, local server, hotkeys."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import traceback
from typing import Any, Callable, Dict, List, Tuple


def _scripted(replies):
    rs = list(replies)

    def llm(system, messages, on_delta, stop, on_reason=None):
        r = rs.pop(0) if rs else '{"a":"fail","reason":"script ended"}'
        r = r(messages) if callable(r) else r
        for i in range(0, len(r), 8):
            on_delta(r[i:i + 8])
        return {"usage": {}}
    return llm


def selftest(user_dir: str, report: str = "") -> int:
    from .agent.loop import Agent
    from .agent.skills import Skills
    from .desktop.sim import SimDesktop

    def idof(d, role, name):
        s = d.snapshot()
        return next(i for i, e in s.by_id.items() if e.role == role and e.name == name)

    results: List[Tuple[str, bool, str]] = []

    def case(name: str, fn: Callable[[], Tuple[bool, str]]):
        t = time.perf_counter()
        try:
            ok, info = fn()
        except Exception as exc:  # noqa: BLE001
            ok, info = False, "%s: %s" % (type(exc).__name__, exc)
        results.append((name, ok, "%s (%.0f ms)" % (info, (time.perf_counter() - t) * 1000)))

    def notepad():
        d = SimDesktop()
        llm = _scripted(['{"a":"launch","app":"notepad"}',
                         lambda m: '{"a":"set_value","id":%d,"text":"hi"}\n{"a":"key","keys":"ctrl+s"}\n{"a":"observe"}'
                         % idof(d, "Document", "Text editor"),
                         lambda m: '{"a":"set_value","id":%d,"text":"a.txt"}\n{"a":"key","keys":"enter"}\n{"a":"done","answer":"ok"}'
                         % idof(d, "Edit", "File name:")])
        r = Agent(d, llm, {"skills": False}).run("notepad")
        return d.fs.get("a.txt") == "hi" and r["status"] == "done", "%d turns" % r["turns"]

    def calc():
        d = SimDesktop()
        llm = _scripted(['{"a":"launch","app":"calc"}', '{"a":"type","text":"12*12="}\n{"a":"key","keys":"ctrl+c"}\n{"a":"done","answer":"ok"}'])
        Agent(d, llm, {"skills": False}).run("calc")
        return d.clip[0] == "144", "clipboard=%s" % d.clip[0]

    def guard():
        d = SimDesktop()
        d.launch("mail")
        llm = _scripted(['{"a":"invoke","id":%d}' % idof(d, "Button", "Send")])
        r = Agent(d, llm, {"skills": False}, confirm=lambda q: False).run("send")
        return r["status"] == "declined" and not d.outbox, r["status"]

    def skill():
        sk = Skills(os.path.join(user_dir, "selftest_skills.json"))
        sk.data = {}
        for i in range(2):
            d = SimDesktop()
            calls = []
            def llm(s, m, on, st, on_reason=None, d=d):
                calls.append(1)
                r = '{"a":"launch","app":"notepad"}' if len(calls) == 1 else \
                    '{"a":"set_value","id":%d,"text":"x"}\n{"a":"done","answer":"ok"}' % idof(d, "Document", "Text editor")
                on(r)
                return {}
            r = Agent(d, llm, {}, skills=sk).run("skill test")
        return r["replayed"] and not calls and d.fg.text == "x", "replayed in %d ms" % r["ms"]

    for n, f in (("notepad save (batched, streamed)", notepad), ("calculator + clipboard", calc),
                 ("risky action blocked without OK", guard), ("learned skill replay without model", skill)):
        case(n, f)
    return _report("SELFTEST", results, report)


def smoke(user_dir: str, report: str = "") -> int:
    """Windows installation checks. Moves no mouse and types nothing into the user's apps."""
    results: List[Tuple[str, bool, str]] = []

    def case(name, fn):
        t = time.perf_counter()
        try:
            ok, info = fn()
        except Exception as exc:  # noqa: BLE001
            ok, info = False, "%s: %s" % (type(exc).__name__, traceback.format_exc(limit=2).strip().splitlines()[-1])
        results.append((name, ok, "%s (%.0f ms)" % (info, (time.perf_counter() - t) * 1000)))

    if sys.platform != "win32":
        results.append(("platform", False, "the smoke test checks a Windows installation"))
        return _report("SMOKE", results, report)
    from .desktop import win
    from .desktop.windows import WindowsDesktop
    from .llm.secretstore import SecretStore
    d = WindowsDesktop()
    case("enumerate windows", lambda: (True, "%d app windows" % len(d.windows())))

    def uia():
        import ctypes
        h = ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None)   # the taskbar: always there
        s = d.snapshot(h)
        return len(s.by_id) > 0, "taskbar: %d controls in %.0f ms" % (len(s.by_id), s.ms)
    case("UI Automation snapshot (cached subtree)", uia)

    def uia_fg():
        s = d.snapshot()
        return True, '"%s": %d controls in %.0f ms' % (s.title[:40], len(s.by_id), s.ms)
    case("UI Automation snapshot of the front window", uia_fg)

    def cap():
        l, t, w, h = win.screen_size()
        png, ow, oh, sc = win.grab(l, t, w, h)
        return png[:8] == b"\x89PNG\r\n\x1a\n" and ow > 0, "%dx%d -> %dx%d PNG %d KB" % (w, h, ow, oh, len(png) // 1024)
    case("screen capture", cap)
    case("SendInput available (no input sent)", lambda: (bool(win.user32.SendInput), "ok"))
    case("key names", lambda: (win.vk_of("ctrl") == 0x11 and win.vk_of("f5") == 0x74 and win.vk_of("a") == 0x41, "ok"))

    def dp():
        s = SecretStore(tempfile.mkdtemp())
        s.set("x", "secret")
        return s.get("x") == "secret" and s.encrypted, "DPAPI round trip"
    case("encrypted key store", dp)

    def srv():
        import urllib.request
        from .core import Core
        from .server import Server
        sv = Server(Core(tempfile.mkdtemp(), desktop=d)).start()
        try:
            with urllib.request.urlopen(sv.url, timeout=5) as r:
                ok = b"video-ai" in r.read()
        finally:
            sv.close()
        return ok, "loopback UI server"
    case("local server", srv)

    def wv():
        import webview  # noqa: F401
        return True, "pywebview %s" % getattr(webview, "__version__", "")
    case("desktop window (pywebview / WebView2)", wv)
    return _report("SMOKE", results, report)


def _report(kind: str, results, path) -> int:
    from . import __version__
    ok = all(r[1] for r in results)
    lines = ["video-ai %s %s - %s" % (__version__, kind.lower(), time.strftime("%Y-%m-%d %H:%M:%S"))]
    lines += ["  %s %s - %s" % ("PASS" if r[1] else "FAIL", r[0], r[2]) for r in results]
    lines.append("RESULT: %s (%d/%d)" % ("PASS" if ok else "FAIL", sum(r[1] for r in results), len(results)))
    text = "\n".join(lines)
    print(text)
    if path:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0 if ok else 1
