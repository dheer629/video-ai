"""What needs the user's OK before it happens. Checked on every action, including replayed skills."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from ..desktop.model import Elem

RISKY_WORDS = re.compile(r"\b(send|delete|remove|erase|discard|pay|purchase|buy|order|checkout|transfer|install|uninstall|"
                         r"format|submit|post|publish|share|sign out|log ?out|empty (the )?recycle|reset|wipe|"
                         r"permanently|overwrite|replace all|shut ?down|restart|merge|deploy|approve)\b", re.I)
RISKY_KEYS = {"shift+delete", "ctrl+enter", "alt+s", "ctrl+shift+delete", "win+l"}
# shell commands that only read
READONLY_SHELL = re.compile(r"^\s*(get-[a-z]+|dir|ls|type|cat|echo|whoami|hostname|ipconfig|systeminfo|tasklist|"
                            r"where|test-path|select-string|measure-object|resolve-path|\$env:\w+)\b[^;&|>]*$", re.I)


def check(action: Dict[str, Any], elem: Optional[Elem], settings: Dict[str, Any]) -> Optional[str]:
    """Returns a question for the user, or None when the action may run now."""
    a = action.get("a")
    mode = settings.get("confirm", "risky")          # risky (default) | all | never
    if mode == "never":
        return None
    if mode == "all" and a not in ("observe", "look", "find", "wait", "done", "fail", "ask", "read"):
        return "Allow: %s?" % describe(action, elem)
    if a == "shell":
        cmd = str(action.get("cmd", ""))
        if settings.get("shell_auto_readonly", True) and READONLY_SHELL.match(cmd):
            return None
        return "Run this PowerShell command?\n%s" % cmd
    if a in ("invoke", "click", "toggle", "select") and elem is not None:
        label = " ".join(x for x in (elem.name, elem.aid) if x)
        if RISKY_WORDS.search(label):
            return 'Press "%s" (%s) in %s?' % (elem.name or elem.aid, elem.role, settings.get("_app", "the app"))
    if a == "key" and str(action.get("keys", "")).lower().replace(" ", "") in RISKY_KEYS:
        return "Press %s?" % action.get("keys")
    if a == "key" and str(action.get("keys", "")).lower() == "enter" and settings.get("_send_context"):
        return "Press Enter (this may send the message)?"
    return None


def describe(action: Dict[str, Any], elem: Optional[Elem] = None) -> str:
    a = action.get("a", "?")
    tgt = ' [%s] %s "%s"' % (elem.id, elem.role, elem.name) if elem is not None else ""
    extra = ""
    for k in ("text", "keys", "app", "path", "title", "cmd", "query"):
        if action.get(k):
            v = str(action[k])
            extra = " %s=%r" % (k, v if len(v) < 60 else v[:57] + "...")
            break
    return a + tgt + extra
