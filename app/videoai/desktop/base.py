"""The desktop the agent drives. WindowsDesktop (real) and SimDesktop (simulated apps, for tests and the self-test)
implement the same small interface."""
from __future__ import annotations

import os
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from .model import Elem, Snapshot


class DesktopError(RuntimeError):
    pass


class Desktop:
    name = "base"
    own_hwnds: set = set()           # our own windows: never a target

    # observation
    def snapshot(self, hwnd: Optional[int] = None, max_nodes: int = 400) -> Snapshot: raise NotImplementedError
    def windows(self) -> List[Dict[str, Any]]: raise NotImplementedError
    def target(self) -> int: raise NotImplementedError
    def screenshot(self, hwnd: Optional[int] = None) -> Dict[str, Any]: raise NotImplementedError
    def clipboard(self) -> str: raise NotImplementedError

    # windows and programs
    def focus_window(self, query: str) -> Dict[str, Any]: raise NotImplementedError
    def launch(self, app: str) -> str: raise NotImplementedError
    def open_path(self, path: str) -> str: raise NotImplementedError

    # elements
    def invoke(self, e: Elem) -> str: raise NotImplementedError
    def set_value(self, e: Elem, text: str) -> str: raise NotImplementedError
    def toggle(self, e: Elem) -> str: raise NotImplementedError
    def expand(self, e: Elem, open_: bool = True) -> str: raise NotImplementedError
    def select(self, e: Elem) -> str: raise NotImplementedError
    def focus_elem(self, e: Elem) -> str: raise NotImplementedError

    # raw input
    def click(self, x: int, y: int, button: str = "left", double: bool = False) -> str: raise NotImplementedError
    def type_text(self, text: str) -> str: raise NotImplementedError
    def key(self, combo: str) -> str: raise NotImplementedError
    def scroll(self, x: Optional[int], y: Optional[int], dy: int) -> str: raise NotImplementedError
    def drag(self, x1: int, y1: int, x2: int, y2: int) -> str: raise NotImplementedError

    # shell (always behind the safety gate)
    def shell(self, cmd: str, timeout: float = 60.0) -> str:
        if sys.platform == "win32":
            args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", cmd]
            flags = 0x08000000  # CREATE_NO_WINDOW
        else:
            args, flags = ["/bin/sh", "-c", cmd], 0
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=flags,
                               encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            raise DesktopError("command timed out after %d s" % timeout)
        out = (r.stdout or "") + (("\n[stderr] " + r.stderr) if r.stderr.strip() else "")
        out = out.strip()
        if len(out) > 6000:
            out = out[:3000] + "\n… (%d characters cut) …\n" % (len(out) - 6000) + out[-3000:]
        return "exit %d%s" % (r.returncode, ("\n" + out) if out else "")


def expand_path(p: str) -> str:
    p = os.path.expandvars(os.path.expanduser((p or "").strip().strip('"')))
    if p.lower().startswith("file:///"):
        p = p[8:]
    home = os.path.expanduser("~")
    for k in ("Desktop", "Downloads", "Documents", "Pictures", "Music", "Videos"):
        if p.lower() == k.lower() or p.lower().startswith(k.lower() + "\\") or p.lower().startswith(k.lower() + "/"):
            base = os.path.join(home, k)
            od = os.path.join(home, "OneDrive", k)          # Windows often keeps these in OneDrive
            if not os.path.isdir(base) and os.path.isdir(od):
                base = od
            return base + p[len(k):]
    return p
