"""video-ai - local Windows AI desktop agent.

  video-ai.exe                         command bar (always on top; Ctrl+Alt+Space shows it, Ctrl+Alt+Esc stops a task)
  video-ai.exe --task "open notepad"   run one task from the command line and print the result as JSON
  video-ai.exe --bench [--only 1,4]    run the benchmark (results in bench_results\\)
  video-ai.exe --selftest              agent self-test on a simulated desktop (no network)
  video-ai.exe --smoke [--report f]    check this Windows installation
  options: --user-dir DIR  --browser (Edge/Chrome app window instead of the native one)  --sim (simulated desktop)
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from videoai import __version__  # noqa: E402
from videoai.core import Core, user_dir_default  # noqa: E402

TITLE = "video-ai"


def _log(user_dir: str):
    logging.basicConfig(filename=os.path.join(user_dir, "video-ai.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    def hook(et, ev, tb):
        logging.error("unhandled: %s", "".join(traceback.format_exception(et, ev, tb)))
        sys.__excepthook__(et, ev, tb)
    sys.excepthook = hook


def run_ui(core: Core, browser: bool) -> int:
    from videoai.server import Server
    srv = Server(core).start()
    if sys.platform == "win32":
        from videoai import hotkeys
        from videoai.desktop import win
        hotkeys.watch_foreground(core.desktop)
    state = {"win": None}

    def show():
        w = state["win"]
        if w is None:
            return
        try:
            w.show()
            w.restore()
            if sys.platform == "win32":
                for x in win.windows():
                    if x["pid"] == os.getpid():
                        win.focus(x["hwnd"])
            w.evaluate_js("window.vaiFocus && vaiFocus()")
        except Exception:  # noqa: BLE001
            logging.exception("show")

    if sys.platform == "win32":
        failed = hotkeys.start({core.settings.get("hotkey_show", "ctrl+alt+space"): show,
                                core.settings.get("hotkey_stop", "ctrl+alt+esc"): lambda: core.stop()})
        if failed:
            logging.warning("hotkeys already taken by another app: %s", failed)
    if not browser:
        try:
            import webview  # type: ignore
            x = y = None
            if sys.platform == "win32":
                l, t, sw, sh = win.screen_size()
                x, y = max(0, sw - 480 - 24), 60
            w = webview.create_window(TITLE, srv.url, width=480, height=720, x=x, y=y, on_top=True, min_size=(380, 360),
                                      background_color="#0d0f14")
            state["win"] = w
            webview.start(private_mode=False, storage_path=os.path.join(core.user_dir, "webview"))
            return 0
        except Exception:  # noqa: BLE001
            logging.exception("native window failed; using the browser")
    import webbrowser
    print("video-ai is running at", srv.url, "(Ctrl+C to quit)")
    for exe in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
        if os.path.exists(exe):
            import subprocess
            subprocess.Popen([exe, "--app=" + srv.url, "--window-size=480,720"])
            break
    else:
        webbrowser.open(srv.url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="video-ai", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--task")
    p.add_argument("--bench", action="store_true")
    p.add_argument("--only", default="")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--record", default="", help="folder for screen recordings of each benchmark task")
    p.add_argument("--budget", type=float, default=0.0, help="max US$ per task")
    p.add_argument("--max-turns", type=int, default=0)
    p.add_argument("--selftest", action="store_true")
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--report", default="")
    p.add_argument("--user-dir", default="")
    p.add_argument("--browser", action="store_true")
    p.add_argument("--sim", action="store_true", help="simulated desktop (demo / tests)")
    p.add_argument("--version", action="version", version="video-ai " + __version__)
    a = p.parse_args(argv)
    if sys.platform == "win32" and getattr(sys, "frozen", False) and (argv or sys.argv[1:]):
        try:                                  # the exe has no console window: print into the calling terminal
            import ctypes
            if ctypes.windll.kernel32.AttachConsole(-1):
                sys.stdout = open("CONOUT$", "w", encoding="utf-8")
                sys.stderr = sys.stdout
        except Exception:  # noqa: BLE001
            pass
    user_dir = a.user_dir or user_dir_default()
    os.makedirs(user_dir, exist_ok=True)
    _log(user_dir)
    if a.selftest:
        from videoai.checks import selftest
        return selftest(user_dir, a.report)
    if a.smoke:
        from videoai.checks import smoke
        return smoke(user_dir, a.report)
    desk = None
    if a.sim:
        from videoai.desktop.sim import SimDesktop
        desk = SimDesktop()
    core = Core(user_dir, desktop=desk)
    if a.bench:
        from videoai import bench
        return bench.run(core, a.only, repeat=a.repeat, record=a.record, budget=a.budget, max_turns=a.max_turns)
    if a.task:
        res = core.wait(core.run(a.task), 900)
        print(json.dumps({k: v for k, v in res.items() if k != "steps"}, indent=1, default=str))
        return 0 if res.get("status") == "done" else 1
    return run_ui(core, a.browser)


if __name__ == "__main__":
    sys.exit(main())
