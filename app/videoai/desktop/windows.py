"""Real Windows desktop: UI Automation read in ONE cross-process call per snapshot (CacheRequest over the whole
subtree), actions through UIA patterns first (no mouse needed, cannot miss) and SendInput second.

Why this is fast: screenshot-based agents send ~1-2 MB images and wait for a vision model to find pixels. Here the
model gets a few KB of text with exact control ids, and 'invoke [12]' presses the button directly."""
from __future__ import annotations

import base64
import os
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional

from . import win
from .base import Desktop, DesktopError, expand_path
from .model import Elem, Snapshot, render

P = {"rect": 30001, "type": 30003, "focus": 30008, "enabled": 30010, "aid": 30011, "cls": 30012, "offscreen": 30022,
     "name": 30005, "has_expand": 30028, "has_invoke": 30031, "has_scroll": 30034, "has_selitem": 30036,
     "has_toggle": 30041, "has_value": 30043, "value": 30045, "readonly": 30046, "expstate": 30070,
     "selected": 30079, "togstate": 30086, "has_legacy": 30090}
TYPES = {50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Hyperlink",
         50006: "Image", 50007: "ListItem", 50008: "List", 50009: "Menu", 50010: "MenuBar", 50011: "MenuItem",
         50012: "ProgressBar", 50013: "RadioButton", 50014: "ScrollBar", 50015: "Slider", 50016: "Spinner",
         50017: "StatusBar", 50018: "Tab", 50019: "TabItem", 50020: "Text", 50021: "ToolBar", 50022: "ToolTip",
         50023: "Tree", 50024: "TreeItem", 50025: "Custom", 50026: "Group", 50027: "Thumb", 50028: "DataGrid",
         50029: "DataItem", 50030: "Document", 50031: "SplitButton", 50032: "Window", 50033: "Pane",
         50034: "Header", 50035: "HeaderItem", 50036: "Table", 50037: "TitleBar", 50038: "Separator",
         50039: "SemanticZoom", 50040: "AppBar"}
PAT = {"invoke": 10000, "value": 10002, "scroll": 10004, "expand": 10005, "selitem": 10010, "toggle": 10015,
       "scrollitem": 10017, "legacy": 10018}


class _Uia:
    """One IUIAutomation per thread (COM apartment rules)."""
    _tl = threading.local()

    @classmethod
    def get(cls):
        u = getattr(cls._tl, "u", None)
        if u is None:
            import comtypes
            import comtypes.client
            try:
                comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            except OSError:
                pass
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as UIA  # type: ignore
            obj = comtypes.client.CreateObject(UIA.CUIAutomation8 if hasattr(UIA, "CUIAutomation8")
                                               else UIA.CUIAutomation, interface=UIA.IUIAutomation)
            cr = obj.CreateCacheRequest()
            for pid in P.values():
                cr.AddProperty(pid)
            for pat in PAT.values():
                try:
                    cr.AddPattern(pat)
                except Exception:  # noqa: BLE001
                    pass
            cr.TreeScope = 7                       # element + children + descendants
            cr.TreeFilter = obj.ControlViewCondition
            cr.AutomationElementMode = 1           # full: live references for actions
            u = cls._tl.u = (obj, cr, UIA)
        return u


def _cached(el, pid, default=None):
    try:
        v = el.GetCachedPropertyValue(pid)
        return default if v is None else v
    except Exception:  # noqa: BLE001
        return default


class WindowsDesktop(Desktop):
    name = "windows"

    def __init__(self):
        win.dpi_aware()
        self.gen = 0
        self.own_hwnds = set()
        self._last_target = 0
        self._last_snap: Optional[Snapshot] = None
        self.pid = os.getpid()

    # ----------------------------------------------------------------------------------- observation
    def windows(self) -> List[Dict[str, Any]]:
        return [w for w in win.windows() if not self._own(w["hwnd"], w["pid"])]

    def _own(self, hwnd: int, pid: Optional[int] = None) -> bool:
        """Our command bar (same process) is never the target."""
        return hwnd in self.own_hwnds or (pid if pid is not None else win.pid_of(hwnd)) == self.pid

    def target(self) -> int:
        fg = win.foreground()
        if fg and not self._own(fg) and win.title(fg) not in ("", "Program Manager"):
            self._last_target = fg
            return fg
        if self._last_target and win.user32.IsWindow(self._last_target):
            return self._last_target
        ws = self.windows()
        return ws[0]["hwnd"] if ws else 0

    def note_foreground(self) -> None:
        """Called by a watcher thread so the target stays the user's last app, not our command bar."""
        self.target()

    def snapshot(self, hwnd: Optional[int] = None, max_nodes: int = 400) -> Snapshot:
        t0 = time.perf_counter()
        hwnd = hwnd or self.target()
        ws = self.windows()
        root = None
        if hwnd:
            uia, cr, _ = _Uia.get()
            try:
                el = uia.ElementFromHandleBuildCache(hwnd, cr)
                root = self._build(el, 0)
            except Exception as exc:  # noqa: BLE001
                root = Elem(0, "Window", name=win.title(hwnd) + "  (controls unavailable: %s)" % exc)
        self.gen += 1
        t = win.title(hwnd) if hwnd else ""
        pr = win.process_name(win.pid_of(hwnd)) if hwnd else ""
        snap = render(self.gen, hwnd, t, pr, ws, root, max_nodes=max_nodes)
        snap.ms = (time.perf_counter() - t0) * 1000
        self._last_snap = snap
        return snap

    def _build(self, el, depth: int) -> Elem:
        r = _cached(el, P["rect"], (0, 0, 0, 0)) or (0, 0, 0, 0)
        try:
            rect = (int(r[0]), int(r[1]), int(r[0] + r[2]), int(r[1] + r[3]))
        except Exception:  # noqa: BLE001
            rect = (0, 0, 0, 0)
        pats = set()
        for k, p in (("invoke", "has_invoke"), ("value", "has_value"), ("toggle", "has_toggle"),
                     ("expand", "has_expand"), ("select", "has_selitem"), ("scroll", "has_scroll")):
            if _cached(el, P[p], False):
                pats.add(k)
        e = Elem(0, TYPES.get(_cached(el, P["type"], 0), "Custom"), name=str(_cached(el, P["name"], "") or ""),
                 aid=str(_cached(el, P["aid"], "") or ""), cls=str(_cached(el, P["cls"], "") or ""),
                 value=_cached(el, P["value"], None) if "value" in pats else None, rect=rect,
                 enabled=bool(_cached(el, P["enabled"], True)), focused=bool(_cached(el, P["focus"], False)),
                 offscreen=bool(_cached(el, P["offscreen"], False)), patterns=pats,
                 readonly=bool(_cached(el, P["readonly"], False)), ref=el, depth=depth)
        if "toggle" in pats:
            e.toggled = _cached(el, P["togstate"], 0) == 1
        if "expand" in pats:
            st = _cached(el, P["expstate"], 3)
            e.expanded = None if st == 3 else st in (1, 2)
        if "select" in pats:
            e.selected = bool(_cached(el, P["selected"], False))
        try:
            kids = el.GetCachedChildren()
            for i in range(kids.Length if kids else 0):
                e.children.append(self._build(kids.GetElement(i), depth + 1))
        except Exception:  # noqa: BLE001
            pass
        return e

    def screenshot(self, hwnd: Optional[int] = None) -> Dict[str, Any]:
        hwnd = hwnd if hwnd is not None else self.target()
        if hwnd:
            l, t, r, b = win.rect(hwnd)
        else:
            l, t, w_, h_ = win.screen_size()
            r, b = l + w_, t + h_
        png, w, h, scale = win.grab(l, t, max(1, r - l), max(1, b - t))
        return {"mime": "image/png", "data": base64.b64encode(png).decode(), "w": w, "h": h, "scale": scale,
                "origin": (l, t)}

    def clipboard(self) -> str:
        return win.clipboard_text()

    # ----------------------------------------------------------------------------------- windows / programs
    def focus_window(self, query: str) -> Dict[str, Any]:
        q = query.lower().strip()
        ws = self.windows()
        hit = None
        for w in ws:
            if q.isdigit() and 0 < int(q) <= len(ws) and w is ws[int(q) - 1]:
                hit = w
            elif q in w["title"].lower() or q == w["process"].lower() or q + ".exe" == w["process"].lower():
                hit = hit or w
        if not hit:
            raise DesktopError("no open window matches %r" % query)
        if not win.focus(hit["hwnd"]):
            raise DesktopError("Windows refused to bring %r to the front" % hit["title"])
        self._last_target = hit["hwnd"]
        return hit

    def launch(self, app: str) -> str:
        before = {w["hwnd"] for w in self.windows()}
        a = app.strip()
        aliases = {"calculator": "calc", "paint": "mspaint", "file explorer": "explorer", "explorer": "explorer",
                   "edge": "msedge", "chrome": "chrome", "word": "winword", "excel": "excel", "powerpoint": "powerpnt",
                   "outlook": "outlook", "settings": "ms-settings:", "terminal": "wt", "cmd": "cmd",
                   "task manager": "taskmgr", "notepad": "notepad", "teams": "ms-teams:", "snipping tool": "snippingtool"}
        a = aliases.get(a.lower(), a)
        subprocess.Popen(["cmd", "/c", "start", "", a], creationflags=0x08000000, close_fds=True)
        return self._wait_new_window(before, a)

    def open_path(self, path: str) -> str:
        p = expand_path(path)
        if not (os.path.exists(p) or "://" in p):
            raise DesktopError("path not found: %s" % p)
        before = {w["hwnd"] for w in self.windows()}
        os.startfile(p)  # type: ignore[attr-defined]
        return self._wait_new_window(before, os.path.basename(p))

    def _wait_new_window(self, before: set, what: str, timeout: float = 8.0) -> str:
        """Returns as soon as a new window appears and is in front (no fixed sleeps)."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            new = [w for w in self.windows() if w["hwnd"] not in before]
            if new:
                win.focus(new[0]["hwnd"])
                self._last_target = new[0]["hwnd"]
                return 'opened "%s" (%s) in %.1f s' % (new[0]["title"], new[0]["process"], time.time() - t0)
            fg = win.foreground()
            if fg and not self._own(fg) and fg not in before:
                self._last_target = fg
                return 'opened "%s"' % win.title(fg)
            time.sleep(0.05)
        return "started %s (no new window yet - it may have reused an open one)" % what

    # ----------------------------------------------------------------------------------- elements
    def _pattern(self, e: Elem, name: str):
        _, _, UIA = _Uia.get()
        iface = {"invoke": UIA.IUIAutomationInvokePattern, "value": UIA.IUIAutomationValuePattern,
                 "toggle": UIA.IUIAutomationTogglePattern, "expand": UIA.IUIAutomationExpandCollapsePattern,
                 "selitem": UIA.IUIAutomationSelectionItemPattern, "scrollitem": UIA.IUIAutomationScrollItemPattern,
                 "legacy": UIA.IUIAutomationLegacyIAccessiblePattern}[name]
        try:
            unk = e.ref.GetCurrentPattern(PAT[name])
            return unk.QueryInterface(iface) if unk else None
        except Exception:  # noqa: BLE001
            return None

    def _front(self, e: Elem) -> None:
        if self._last_target and win.foreground() != self._last_target:
            win.focus(self._last_target)

    def invoke(self, e: Elem) -> str:
        self._front(e)
        p = self._pattern(e, "invoke")
        if p is not None:
            try:
                p.Invoke()
                return "invoked"
            except Exception:  # noqa: BLE001
                pass
        p = self._pattern(e, "toggle")
        if p is not None:
            p.Toggle()
            return "toggled"
        p = self._pattern(e, "selitem")
        if p is not None:
            p.Select()
            return "selected"
        p = self._pattern(e, "legacy")
        if p is not None:
            try:
                p.DoDefaultAction()
                return "default action"
            except Exception:  # noqa: BLE001
                pass
        return self.click_elem(e)

    def click_elem(self, e: Elem, button: str = "left", double: bool = False) -> str:
        self._front(e)
        if not e.has_area():
            p = self._pattern(e, "scrollitem")
            if p is not None:
                p.ScrollIntoView()
            raise DesktopError("element [%d] has no visible area to click (scrolled it into view; observe again)" % e.id)
        x, y = e.center
        win.click(x, y, button, double)
        return "clicked at %d,%d" % (x, y)

    def set_value(self, e: Elem, text: str) -> str:
        self._front(e)
        p = self._pattern(e, "value")
        if p is not None and not e.readonly:
            try:
                p.SetValue(text)
                return "value set (%d chars)" % len(text)
            except Exception:  # noqa: BLE001
                pass
        # rich editors (Word, browsers, Notepad 11) often have no writable ValuePattern: select all and type
        self.focus_elem(e)
        win.hotkey("ctrl+a")
        win.type_text(text)
        return "typed %d chars (replaced content)" % len(text)

    def toggle(self, e: Elem) -> str:
        self._front(e)
        p = self._pattern(e, "toggle")
        if p is None:
            return self.invoke(e)
        p.Toggle()
        return "toggled"

    def expand(self, e: Elem, open_: bool = True) -> str:
        self._front(e)
        p = self._pattern(e, "expand")
        if p is None:
            return self.invoke(e)
        (p.Expand if open_ else p.Collapse)()
        return "expanded" if open_ else "collapsed"

    def select(self, e: Elem) -> str:
        self._front(e)
        p = self._pattern(e, "selitem")
        if p is None:
            return self.invoke(e)
        p.Select()
        return "selected"

    def focus_elem(self, e: Elem) -> str:
        self._front(e)
        try:
            e.ref.SetFocus()
            return "focused"
        except Exception:  # noqa: BLE001
            if e.has_area():
                x, y = e.center
                win.click(x, y)
                return "focused by click"
            raise DesktopError("cannot focus [%d]" % e.id)

    # ----------------------------------------------------------------------------------- raw input
    def click(self, x: int, y: int, button: str = "left", double: bool = False) -> str:
        win.click(x, y, button, double)
        return "clicked %d,%d" % (x, y)

    def type_text(self, text: str) -> str:
        self._front(None)
        win.type_text(text)
        return "typed %d chars" % len(text)

    def key(self, combo: str) -> str:
        self._front(None)
        win.hotkey(combo)
        return "pressed " + combo

    def scroll(self, x: Optional[int], y: Optional[int], dy: int) -> str:
        win.scroll(x, y, dy)
        return "scrolled %d" % dy

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> str:
        win.drag(x1, y1, x2, y2)
        return "dragged"
