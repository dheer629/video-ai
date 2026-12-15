"""System-wide hotkeys (RegisterHotKey + its own message loop) and a foreground watcher that remembers the user's
last app, so the agent acts on that app and never on the command bar."""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from typing import Callable, Dict, List

MOD = {"alt": 1, "ctrl": 2, "control": 2, "shift": 4, "win": 8}


def parse(combo: str):
    from .desktop import win
    mods, vk = 0x4000, 0  # MOD_NOREPEAT
    for k in combo.lower().split("+"):
        if k in MOD:
            mods |= MOD[k]
        else:
            vk = win.vk_of(k)
    return mods, vk


def start(bindings: Dict[str, Callable[[], None]]) -> List[str]:
    """bindings: {'ctrl+alt+space': fn}. Returns the combos that could NOT be registered (taken by another app)."""
    failed: List[str] = []
    ready = threading.Event()

    def loop():
        user32 = ctypes.windll.user32
        ids = {}
        for i, (combo, fn) in enumerate(bindings.items(), 1):
            m, vk = parse(combo)
            if user32.RegisterHotKey(None, i, m, vk):
                ids[i] = fn
            else:
                failed.append(combo)
        ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == 0x0312 and msg.wParam in ids:  # WM_HOTKEY
                try:
                    ids[msg.wParam]()
                except Exception:  # noqa: BLE001
                    pass
    threading.Thread(target=loop, daemon=True, name="hotkeys").start()
    ready.wait(2)
    return failed


def watch_foreground(desktop, every: float = 0.15) -> None:
    def loop():
        while True:
            try:
                desktop.note_foreground()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(every)
    threading.Thread(target=loop, daemon=True, name="fg-watch").start()
