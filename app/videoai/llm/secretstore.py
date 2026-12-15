"""Local secret storage for API keys / refresh tokens.

Windows: encrypted with DPAPI (CryptProtectData, bound to the Windows user account) - same protection the
other utility used through Electron safeStorage. Elsewhere: file with 0600 permissions (base64, not encrypted).
Secrets are never written to settings.json and never sent to the UI in full.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
from typing import Dict, Optional

_LOCK = threading.Lock()


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(inp), None, None, None, None, 0x01, ctypes.byref(out))  # CRYPTPROTECT_UI_FORBIDDEN
    if not ok:
        raise OSError("DPAPI %s failed" % ("protect" if protect else "unprotect"))
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


class SecretStore:
    def __init__(self, user_dir: str):
        self.path = os.path.join(user_dir, "secrets.bin")
        self.win = sys.platform == "win32"

    def _load(self) -> Dict[str, str]:
        try:
            with open(self.path, "rb") as fh:
                raw = fh.read()
            if raw.startswith(b"DPAPI1"):
                raw = _dpapi(raw[6:], False)
            elif raw.startswith(b"B64:"):
                raw = base64.b64decode(raw[4:])
            return json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return {}

    def _save(self, d: Dict[str, str]):
        raw = json.dumps(d).encode("utf-8")
        if self.win:
            try:
                blob = b"DPAPI1" + _dpapi(raw, True)
            except Exception:  # noqa: BLE001
                blob = b"B64:" + base64.b64encode(raw)
        else:
            blob = b"B64:" + base64.b64encode(raw)
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(tmp, "wb") as fh:
            fh.write(blob)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def get(self, name: str) -> Optional[str]:
        with _LOCK:
            return self._load().get(name)

    def set(self, name: str, value: Optional[str]):
        with _LOCK:
            d = self._load()
            if value:
                d[name] = value
            else:
                d.pop(name, None)
            self._save(d)

    def has(self, name: str) -> bool:
        return bool(self.get(name))

    @property
    def encrypted(self) -> bool:
        try:
            with open(self.path, "rb") as fh:
                return fh.read(6) == b"DPAPI1"
        except OSError:
            return self.win
