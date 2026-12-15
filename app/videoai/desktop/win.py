"""Win32 through ctypes only (no third-party code): DPI awareness, windows, focus, SendInput mouse and keyboard,
Unicode typing, the clipboard and screen capture (GDI BitBlt -> PNG with zlib).

Every call here is fast (microseconds to a few ms); nothing waits on animations. Import only on Windows."""
from __future__ import annotations

import ctypes
import os
import struct
import time
import zlib
from ctypes import wintypes
from typing import Any, Dict, List, Optional, Tuple

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

ULONG_PTR = ctypes.c_size_t


def dpi_aware() -> None:
    """Per-monitor DPI awareness, so UI Automation rectangles and SendInput use the same physical pixels."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:  # noqa: BLE001
            user32.SetProcessDPIAware()


# ---------------------------------------------------------------------------------------------- windows
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindow.restype = wintypes.HWND
user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]


def title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def pid_of(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


_PROC_CACHE: Dict[int, str] = {}


def process_name(pid: int) -> str:
    if pid in _PROC_CACHE:
        return _PROC_CACHE[pid]
    name = ""
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if h:
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = os.path.basename(buf.value)
        finally:
            kernel32.CloseHandle(h)
    if len(_PROC_CACHE) > 2000:
        _PROC_CACHE.clear()
    _PROC_CACHE[pid] = name
    return name


def rect(hwnd) -> Tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _is_app_window(hwnd) -> bool:
    if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):  # GW_OWNER: skip owned popups
        return False
    ex = user32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
    if ex & 0x80:                           # WS_EX_TOOLWINDOW
        return False
    cloaked = wintypes.DWORD()
    try:                                    # hidden UWP frames and windows on other virtual desktops
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
    except Exception:  # noqa: BLE001
        pass
    return not cloaked.value and bool(title(hwnd))


def windows() -> List[Dict[str, Any]]:
    """Top-level application windows in Z order (front first)."""
    out: List[Dict[str, Any]] = []

    def cb(hwnd, _):
        if _is_app_window(hwnd):
            pid = pid_of(hwnd)
            out.append({"hwnd": int(hwnd), "title": title(hwnd), "process": process_name(pid), "pid": pid,
                        "minimized": bool(user32.IsIconic(hwnd)), "rect": rect(hwnd)})
        return True
    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def foreground() -> int:
    h = user32.GetForegroundWindow()
    if not h:
        return 0
    return int(user32.GetAncestor(h, 2) or h)  # GA_ROOT


def focus(hwnd: int) -> bool:
    """Bring a window to the front reliably (Windows blocks SetForegroundWindow from background processes; an ALT
    tap first makes this process the last input source, which lifts that block)."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    if foreground() == hwnd:
        return True
    key(0x12, True)
    key(0x12, False)
    user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)
    for _ in range(20):
        if foreground() == hwnd:
            return True
        time.sleep(0.01)
    return foreground() == hwnd


def screen_size() -> Tuple[int, int, int, int]:
    """Virtual screen (all monitors): left, top, width, height."""
    return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77), user32.GetSystemMetrics(78),
            user32.GetSystemMetrics(79))


# ---------------------------------------------------------------------------------------------- input
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
TAG = 0x56414921  # "VAI!" in dwExtraInfo: lets a hook tell our input from the user's


def _send(items: List[INPUT]) -> None:
    arr = (INPUT * len(items))(*items)
    if user32.SendInput(len(items), arr, ctypes.sizeof(INPUT)) != len(items):
        raise OSError("SendInput was blocked (is an elevated window in front? video-ai cannot control admin windows "
                      "unless it runs as administrator too)")


def _ki(vk=0, scan=0, flags=0) -> INPUT:
    return INPUT(1, _U(ki=KEYBDINPUT(vk, scan, flags, 0, TAG)))


EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x6F, 0x90, 0xA3, 0xA5}


def key(vk: int, down: bool) -> None:
    f = (0 if down else 2) | (1 if vk in EXTENDED else 0)
    _send([_ki(vk, 0, f)])


VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B, "cmd": 0x5B,
      "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "backspace": 0x08,
      "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
      "pgup": 0x21, "pgdn": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "capslock": 0x14,
      "printscreen": 0x2C, "apps": 0x5D, "menu": 0x5D, "plus": 0xBB, "minus": 0xBD, "comma": 0xBC, "period": 0xBE,
      "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD, "playpause": 0xB3}
VK.update({"f%d" % i: 0x6F + i for i in range(1, 25)})


def vk_of(name: str) -> int:
    n = name.strip().lower()
    if n in VK:
        return VK[n]
    if len(n) == 1:
        r = user32.VkKeyScanW(ord(n))
        if r != -1:
            return r & 0xFF
    raise ValueError("unknown key %r" % name)


def hotkey(combo: str) -> None:
    """'ctrl+shift+s', 'alt+f4', 'win+r', 'enter', 'ctrl+a ctrl+c' (space separates successive chords)."""
    for chord in combo.split():
        vks = [vk_of(k) for k in chord.split("+") if k]
        ev = [_ki(v, 0, 1 if v in EXTENDED else 0) for v in vks]
        ev += [_ki(v, 0, 2 | (1 if v in EXTENDED else 0)) for v in reversed(vks)]
        _send(ev)


def type_text(text: str) -> None:
    """Types any Unicode text in one SendInput call per 200 characters (no per-key delays, no keyboard layout
    issues). Newlines become Enter so editors and forms react as to real typing."""
    ev: List[INPUT] = []
    for ch in text.replace("\r\n", "\n"):
        if ch == "\n":
            ev += [_ki(0x0D), _ki(0x0D, 0, 2)]
            continue
        for unit in struct.unpack("<%dH" % (len(ch.encode("utf-16-le")) // 2), ch.encode("utf-16-le")):
            ev += [_ki(0, unit, 4), _ki(0, unit, 4 | 2)]  # KEYEVENTF_UNICODE
    for i in range(0, len(ev), 400):
        _send(ev[i:i + 400])


def _abs(x: int, y: int) -> Tuple[int, int]:
    l, t, w, h = screen_size()
    return int((x - l) * 65535 / max(1, w - 1)), int((y - t) * 65535 / max(1, h - 1))


def mouse_move(x: int, y: int) -> None:
    ax, ay = _abs(x, y)
    _send([INPUT(0, _U(mi=MOUSEINPUT(ax, ay, 0, 0x8001 | 0x4000, 0, TAG)))])  # MOVE|ABSOLUTE|VIRTUALDESK


def click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    ax, ay = _abs(x, y)
    down, up = {"left": (2, 4), "right": (8, 16), "middle": (32, 64)}[button]
    ev = [INPUT(0, _U(mi=MOUSEINPUT(ax, ay, 0, 0x8001 | 0x4000, 0, TAG)))]
    for _ in range(2 if double else 1):
        ev += [INPUT(0, _U(mi=MOUSEINPUT(ax, ay, 0, down | 0x8000 | 0x4000, 0, TAG))),
               INPUT(0, _U(mi=MOUSEINPUT(ax, ay, 0, up | 0x8000 | 0x4000, 0, TAG)))]
    _send(ev)


def drag(x1: int, y1: int, x2: int, y2: int) -> None:
    a1, a2 = _abs(x1, y1), _abs(x2, y2)
    f = 0x8000 | 0x4000
    _send([INPUT(0, _U(mi=MOUSEINPUT(a1[0], a1[1], 0, 1 | f, 0, TAG))),
           INPUT(0, _U(mi=MOUSEINPUT(a1[0], a1[1], 0, 2 | f, 0, TAG)))])
    for i in range(1, 11):
        x = a1[0] + (a2[0] - a1[0]) * i // 10
        y = a1[1] + (a2[1] - a1[1]) * i // 10
        _send([INPUT(0, _U(mi=MOUSEINPUT(x, y, 0, 1 | f, 0, TAG)))])
        time.sleep(0.008)
    _send([INPUT(0, _U(mi=MOUSEINPUT(a2[0], a2[1], 0, 4 | f, 0, TAG)))])


def scroll(x: Optional[int], y: Optional[int], dy: int) -> None:
    """dy in notches: negative scrolls down."""
    if x is not None and y is not None:
        mouse_move(x, y)
    _send([INPUT(0, _U(mi=MOUSEINPUT(0, 0, ctypes.c_uint32(dy * 120).value, 0x0800, 0, TAG)))])


# ---------------------------------------------------------------------------------------------- clipboard
def clipboard_text() -> str:
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    for _ in range(10):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return ""
    try:
        h = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return ""
        p = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else ""
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


# ---------------------------------------------------------------------------------------------- capture
class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.StretchBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC,
                             ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                            ctypes.c_void_p, wintypes.UINT]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]


def grab(x: int, y: int, w: int, h: int, max_w: int = 1280) -> Tuple[bytes, int, int, float]:
    """Screen region -> (PNG bytes, width, height, scale). Scaled down in GDI (HALFTONE), so a 4K screen costs the
    same as a 1280-wide one to capture, encode and send. scale converts image pixels back to screen pixels."""
    scale = max(1.0, w / float(max_w))
    ow, oh = int(w / scale), int(h / scale)
    sdc = user32.GetDC(None)
    mdc = gdi32.CreateCompatibleDC(sdc)
    bmp = gdi32.CreateCompatibleBitmap(sdc, ow, oh)
    old = gdi32.SelectObject(mdc, bmp)
    try:
        gdi32.SetStretchBltMode(mdc, 4)  # HALFTONE
        gdi32.StretchBlt(mdc, 0, 0, ow, oh, sdc, x, y, w, h, 0x00CC0020 | 0x40000000)  # SRCCOPY|CAPTUREBLT
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), ow, -oh, 1, 24, 0, 0, 0, 0, 0, 0)
        stride = (ow * 3 + 3) & ~3
        buf = ctypes.create_string_buffer(stride * oh)
        gdi32.GetDIBits(mdc, bmp, 0, oh, buf, ctypes.byref(bi), 0)
    finally:
        gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(None, sdc)
    return png_from_bgr(buf.raw, ow, oh, stride), ow, oh, scale


def png_from_bgr(raw: bytes, w: int, h: int, stride: int) -> bytes:
    rows = bytearray()
    for r in range(h):
        line = bytearray(raw[r * stride:r * stride + w * 3])
        line[0::3], line[2::3] = line[2::3], line[0::3]      # BGR -> RGB
        rows += b"\x00" + line
    return png_bytes(bytes(rows), w, h)


def png_bytes(filtered_rows: bytes, w: int, h: int) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(filtered_rows, 3)) + chunk(b"IEND", b""))
