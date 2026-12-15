"""A simulated desktop with small working apps (Notepad, Calculator, Mail, Files). It runs anywhere, so the agent
loop, the safety gate, the skill cache and the benchmark harness are tested without Windows or a real model."""
from __future__ import annotations

import base64
import time
from typing import Any, Dict, List, Optional

from .base import Desktop, DesktopError
from .model import Elem, Snapshot, render
from .win_png import blank_png


class App:
    proc = ""

    def __init__(self, hwnd: int):
        self.hwnd = hwnd
        self.focus_id = ""

    @property
    def title(self) -> str: return ""
    def tree(self) -> Elem: raise NotImplementedError
    def act(self, key: str, what: str, arg: Any = None) -> str: raise NotImplementedError
    def typed(self, text: str) -> None: pass
    def keys(self, combo: str) -> Optional[str]: return None


def E(role, name="", key="", **kw) -> Elem:
    e = Elem(0, role, name=name, **kw)
    e.ref = key
    return e


class Notepad(App):
    proc = "notepad.exe"

    def __init__(self, hwnd, fs):
        super().__init__(hwnd)
        self.text, self.path, self.fs, self.saveas = "", "", fs, False
        self.fname = ""

    @property
    def title(self):
        return ("%s - Notepad" % (self.path.rsplit("\\", 1)[-1] if self.path else "Untitled"))

    def tree(self):
        kids = [E("MenuBar", "Application", "", children=[E("MenuItem", "File", "file", patterns={"expand"}),
                                                          E("MenuItem", "Edit", "edit", patterns={"expand"})]),
                E("Document", "Text editor", "doc", value=self.text, patterns={"value"}, focused=self.focus_id == "doc",
                  rect=(10, 60, 800, 600))]
        if self.saveas:
            kids.append(E("Window", "Save as", "", children=[
                E("Edit", "File name:", "fname", value=self.fname, patterns={"value"}, focused=self.focus_id == "fname"),
                E("Button", "Save", "save", patterns={"invoke"}), E("Button", "Cancel", "cancel", patterns={"invoke"})]))
        return E("Window", self.title, "", children=kids, rect=(0, 0, 820, 640))

    def act(self, key, what, arg=None):
        if key == "doc" and what == "set_value":
            self.text = arg
        elif key == "doc" and what == "focus":
            self.focus_id = "doc"
        elif key == "fname" and what == "set_value":
            self.fname = arg
        elif key == "fname" and what == "focus":
            self.focus_id = "fname"
        elif key == "save" and what == "invoke":
            self._save(self.fname)
        elif key == "cancel":
            self.saveas = False
        elif key == "file":
            return "File menu: New, Open, Save, Save as (use ctrl+s)"
        else:
            raise DesktopError("nothing happens")
        return "ok"

    def _save(self, name):
        if not name:
            raise DesktopError("file name is empty")
        self.path = name
        self.fs[name.lower()] = self.text
        self.saveas = False
        self.focus_id = "doc"

    def typed(self, text):
        if self.focus_id == "fname":
            self.fname += text
        else:
            self.text += text

    def keys(self, combo):
        c = combo.lower()
        if c == "ctrl+s":
            if self.path:
                self._save(self.path)
            else:
                self.saveas, self.focus_id = True, "fname"
            return "save"
        if c == "ctrl+a":
            if self.focus_id == "fname":
                self.fname = ""
            else:
                self.text = ""
            return "select-all (simulated as clear before typing)"
        if c == "enter" and self.saveas:
            self._save(self.fname)
            return "saved"
        return None


class Calculator(App):
    proc = "CalculatorApp.exe"

    def __init__(self, hwnd, clip):
        super().__init__(hwnd)
        self.expr, self.display, self.clip = "", "0", clip

    @property
    def title(self):
        return "Calculator"

    def tree(self):
        btns = [E("Button", n, "b" + c, patterns={"invoke"}) for n, c in
                [("Zero", "0"), ("One", "1"), ("Two", "2"), ("Three", "3"), ("Four", "4"), ("Five", "5"), ("Six", "6"),
                 ("Seven", "7"), ("Eight", "8"), ("Nine", "9"), ("Plus", "+"), ("Minus", "-"), ("Multiply by", "*"),
                 ("Divide by", "/"), ("Equals", "="), ("Clear", "C")]]
        return E("Window", "Calculator", "", children=[E("Text", "Display is %s" % self.display, "disp")] + btns)

    def _press(self, c):
        if c == "C":
            self.expr, self.display = "", "0"
        elif c == "=":
            try:
                v = eval(self.expr or "0", {"__builtins__": {}})  # noqa: S307 - digits and operators only
                self.display = str(int(v)) if float(v).is_integer() else str(v)
            except Exception:  # noqa: BLE001
                self.display = "Error"
            self.expr = self.display
        else:
            self.expr += c
            self.display = c if c.isdigit() and self.display in ("0",) else (self.display + c if c.isdigit() else self.display)

    def act(self, key, what, arg=None):
        if key.startswith("b"):
            self._press(key[1:])
            return "pressed"
        raise DesktopError("nothing happens")

    def typed(self, text):
        for ch in text:
            if ch in "0123456789+-*/=":
                self._press(ch)

    def keys(self, combo):
        if combo.lower() == "ctrl+c":
            self.clip[0] = self.display
            return "copied"
        if combo.lower() == "enter":
            self._press("=")
            return "equals"
        if combo.lower() in ("esc", "escape"):
            self._press("C")
            return "cleared"
        return None


class Mail(App):
    proc = "olk.exe"

    def __init__(self, hwnd, outbox):
        super().__init__(hwnd)
        self.to = self.subject = self.body = ""
        self.outbox = outbox

    @property
    def title(self):
        return "New message - Mail"

    def tree(self):
        return E("Window", self.title, "", children=[
            E("Edit", "To", "to", value=self.to, patterns={"value"}),
            E("Edit", "Subject", "subject", value=self.subject, patterns={"value"}),
            E("Document", "Message body", "body", value=self.body, patterns={"value"}),
            E("Button", "Send", "send", patterns={"invoke"}), E("Button", "Discard", "discard", patterns={"invoke"})])

    def act(self, key, what, arg=None):
        if what == "set_value" and key in ("to", "subject", "body"):
            setattr(self, key, arg)
        elif key == "send" and what == "invoke":
            self.outbox.append({"to": self.to, "subject": self.subject, "body": self.body})
            self.to = self.subject = self.body = ""
        elif key == "discard":
            self.to = self.subject = self.body = ""
        elif what == "focus":
            self.focus_id = key
        else:
            raise DesktopError("nothing happens")
        return "ok"

    def typed(self, text):
        if self.focus_id in ("to", "subject", "body"):
            setattr(self, self.focus_id, getattr(self, self.focus_id) + text)


APPS = {"notepad": "Notepad", "calc": "Calculator", "calculator": "Calculator", "mail": "Mail", "outlook": "Mail"}


class SimDesktop(Desktop):
    name = "sim"

    def __init__(self, latency_ms: float = 0.0):
        self.apps: List[App] = []
        self.fg: Optional[App] = None
        self.fs: Dict[str, str] = {}
        self.clip = [""]
        self.outbox: List[Dict[str, str]] = []
        self.gen = 0
        self.log: List[str] = []
        self.latency = latency_ms / 1000.0
        self._snap: Optional[Snapshot] = None
        self.own_hwnds = set()

    def _app(self, e: Elem) -> App:
        for a in self.apps:
            if e is not None and self._snap and self._snap.hwnd == a.hwnd:
                return a
        if not self.fg:
            raise DesktopError("no window in front")
        return self.fg

    def windows(self):
        order = ([self.fg] if self.fg else []) + [a for a in self.apps if a is not self.fg]
        return [{"hwnd": a.hwnd, "title": a.title, "process": a.proc, "pid": a.hwnd, "minimized": False,
                 "rect": (0, 0, 800, 600)} for a in order]

    def target(self):
        return self.fg.hwnd if self.fg else 0

    def snapshot(self, hwnd=None, max_nodes=400):
        t0 = time.perf_counter()
        time.sleep(self.latency)
        self.gen += 1
        a = self.fg
        snap = render(self.gen, a.hwnd if a else 0, a.title if a else "Desktop", a.proc if a else "explorer.exe",
                      self.windows(), a.tree() if a else None, max_nodes=max_nodes)
        snap.ms = (time.perf_counter() - t0) * 1000
        self._snap = snap
        return snap

    def screenshot(self, hwnd=None):
        return {"mime": "image/png", "data": base64.b64encode(blank_png(8, 8)).decode(), "w": 8, "h": 8, "scale": 1.0,
                "origin": (0, 0)}

    def clipboard(self):
        return self.clip[0]

    def focus_window(self, query):
        q = query.lower()
        for a in self.apps:
            if q in a.title.lower() or q in a.proc.lower():
                self.fg = a
                return {"hwnd": a.hwnd, "title": a.title, "process": a.proc}
        raise DesktopError("no open window matches %r" % query)

    def launch(self, app):
        k = APPS.get(app.lower().strip())
        if not k:
            raise DesktopError("'%s' is not installed in the simulated desktop" % app)
        h = 100 + len(self.apps)
        a = {"Notepad": lambda: Notepad(h, self.fs), "Calculator": lambda: Calculator(h, self.clip),
             "Mail": lambda: Mail(h, self.outbox)}[k]()
        a.focus_id = "doc" if k == "Notepad" else ""
        self.apps.append(a)
        self.fg = a
        self.log.append("launch " + k)
        return 'opened "%s"' % a.title

    def open_path(self, path):
        if path.lower() in self.fs:
            self.launch("notepad")
            self.fg.text, self.fg.path = self.fs[path.lower()], path  # type: ignore[attr-defined]
            return "opened " + path
        raise DesktopError("path not found: %s" % path)

    def _do(self, e, what, arg=None):
        time.sleep(self.latency)
        r = self._app(e).act(e.ref, what, arg)
        self.log.append("%s %s" % (what, e.name or e.ref))
        return r

    def invoke(self, e): return self._do(e, "invoke")
    def set_value(self, e, text): return self._do(e, "set_value", text)
    def toggle(self, e): return self._do(e, "invoke")
    def expand(self, e, open_=True): return self._do(e, "invoke")
    def select(self, e): return self._do(e, "invoke")
    def focus_elem(self, e): return self._do(e, "focus")
    def click_elem(self, e, button="left", double=False): return self._do(e, "invoke")

    def click(self, x, y, button="left", double=False):
        return "clicked %d,%d (nothing there in the simulation)" % (x, y)

    def type_text(self, text):
        if not self.fg:
            raise DesktopError("no window in front")
        self.fg.typed(text)
        self.log.append("type %r" % text)
        return "typed %d chars" % len(text)

    def key(self, combo):
        if not self.fg:
            raise DesktopError("no window in front")
        r = self.fg.keys(combo)
        self.log.append("key " + combo)
        return "pressed %s%s" % (combo, (" (" + r + ")") if r else "")

    def scroll(self, x, y, dy): return "scrolled"
    def drag(self, x1, y1, x2, y2): return "dragged"

    def shell(self, cmd, timeout=60.0):
        self.log.append("shell " + cmd)
        return "exit 0\n(simulated) " + cmd
