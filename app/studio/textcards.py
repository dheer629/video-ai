"""On-screen text, end cards and labels drawn with Qt (proper shaping for Devanagari and other scripts, font
fallback, wrapping) into transparent PNGs that FFmpeg overlays. The same PNGs are used for preview and export, so
text can never differ between them. Also detects clipped text and low contrast."""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Dict, List, Optional, Tuple

_APP = None
FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
# bundled Noto (SIL OFL) first, so text renders the same on every PC; Windows fonts as fallback
FAMILIES = ["Noto Sans", "Noto Sans Devanagari", "Segoe UI", "Nirmala UI", "Mangal", "Arial"]


def _qt():
    global _APP
    from PySide6.QtWidgets import QApplication        # a full QApplication, so widgets can share the process
    if QApplication.instance() is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        if os.environ["QT_QPA_PLATFORM"] == "offscreen":
            # the offscreen platform has no system font list (notably on Windows): give it the bundled fonts
            os.environ.setdefault("QT_QPA_FONTDIR", FONT_DIR)
        _APP = QApplication([])
    app = QApplication.instance()
    if not getattr(app, "_vs_fonts", False):
        from PySide6.QtGui import QFontDatabase
        for f in sorted(os.listdir(FONT_DIR)) if os.path.isdir(FONT_DIR) else []:
            if f.lower().endswith((".ttf", ".otf")):
                QFontDatabase.addApplicationFont(os.path.join(FONT_DIR, f))
        app._vs_fonts = True
    return app


def missing_glyphs(text: str) -> List[str]:
    """Characters that no available font can draw (they would show as empty boxes)."""
    _qt()
    from PySide6.QtGui import QFont, QFontDatabase, QFontMetricsF
    fams = [f for f in FAMILIES if f in set(QFontDatabase.families())]
    mets = [QFontMetricsF(QFont(f)) for f in fams]
    out = []
    for ch in set(text):
        if ch.isspace() or ord(ch) in (0x200C, 0x200D):
            continue
        if not any(m.inFontUcs4(ord(ch)) for m in mets):
            out.append(ch)
    return sorted(out)


def _color(s: str):
    from PySide6.QtGui import QColor
    s = s.lstrip("#")
    if len(s) == 8:
        return QColor(int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16))
    return QColor("#" + s)


def contrast(fg: str, bg: str) -> float:
    """WCAG contrast ratio (alpha of the background ignored: worst case is assumed by the caller)."""
    def lum(h):
        h = h.lstrip("#")[:6]
        c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    a, b = sorted([lum(fg), lum(bg)], reverse=True)
    return (a + 0.05) / (b + 0.05)


def safe_area(w: int, h: int, guide: str = "reels") -> Tuple[int, int, int, int]:
    """(left, top, right, bottom) margins. Configurable per destination; defaults keep text clear of platform UI."""
    g = {"reels": (0.06, 0.12, 0.06, 0.20), "square": (0.06, 0.06, 0.06, 0.08), "landscape": (0.05, 0.08, 0.05, 0.10),
         "none": (0.03, 0.03, 0.03, 0.03)}[guide]
    return int(w * g[0]), int(h * g[1]), int(w * g[2]), int(h * g[3])


def render_text(text: str, style: Dict[str, Any], w: int, h: int, out: str, guide: str = "") -> List[str]:
    """Draws one text layer as a full-frame transparent PNG. Returns warnings (clipped, low contrast)."""
    _qt()
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QFont, QImage, QPainter, QFontMetricsF, QTextOption
    guide = guide or ("reels" if h > w else "square" if h == w else "landscape")
    l, t, r, b = safe_area(w, h, guide)
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    base_size = int(style.get("size", 64) * (w / 1080.0))
    box_w = w - l - r
    flags = int(Qt.AlignHCenter | Qt.TextWordWrap)
    warnings = []
    miss = missing_glyphs(text)
    if miss:
        warnings.append("no font can draw %s in \"%s\"" % (" ".join(miss), text[:40]))
    # shrink to fit: long words (URLs, numbers) or many lines reduce the size, down to 55 %
    size = base_size
    while True:
        font = QFont()
        font.setFamilies(FAMILIES)
        font.setPixelSize(max(12, size))
        font.setWeight(QFont.Weight(int(style.get("weight", 600))))
        fm = QFontMetricsF(font)
        pad = size * 0.45
        inner = box_w - 2 * pad
        br = fm.boundingRect(QRectF(0, 0, inner, 10 * h), flags, text)
        fits = br.width() <= inner + 0.5 and br.height() + 2 * pad <= h - t - b
        if fits or size <= base_size * 0.55:
            break
        size = int(size * 0.94)
    if not fits:
        warnings.append("text does not fit the safe area: \"%s\"" % text[:40])
    elif size < base_size:
        warnings.append("text reduced to %d%% to fit: \"%s\"" % (round(100 * size / base_size), text[:40]))
    p.setFont(font)
    bw, bh = min(box_w, br.width() + 2 * pad), br.height() + 2 * pad
    pos = style.get("pos", "lower")
    y = {"top": t, "center": (h - bh) / 2, "lower": h - b - bh}.get(pos, h - b - bh)
    x = (w - bw) / 2
    bg = style.get("bg", "#000000AA")
    if bg:
        p.setPen(Qt.NoPen)
        p.setBrush(_color(bg))
        p.drawRoundedRect(QRectF(x, y, bw, bh), size * 0.25, size * 0.25)
    fg = style.get("fg", "#FFFFFF")
    p.setPen(_color(fg))
    # draw with the SAME wrap width it was measured with (centred), so lines can never re-wrap or clip
    p.drawText(QRectF((w - inner) / 2, y + pad, inner, bh - 2 * pad + size), flags | int(Qt.TextDontClip), text)
    p.end()
    # contrast against the box (box alpha >= 0xAA is treated as opaque enough; otherwise assume worst case)
    if bg and len(bg.lstrip("#")) in (6, 8):
        alpha = int(bg.lstrip("#")[6:8] or "FF", 16)
        ratio = contrast(fg, bg[:7]) if alpha >= 0xAA else min(contrast(fg, "#FFFFFF"), contrast(fg, bg[:7]))
        if ratio < 4.5:
            warnings.append("low contrast %.1f:1 for \"%s\"" % (ratio, text[:40]))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    img.save(out, "PNG")
    return warnings


def render_card(style: Dict[str, Any], w: int, h: int, out: str, logo: str = "") -> None:
    """Solid brand-colour end card (text is a separate overlay layer so it stays editable)."""
    _qt()
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(_color(style.get("bg", "#1F2A44")))
    if logo and os.path.exists(logo):
        p = QPainter(img)
        lg = QImage(logo)
        if not lg.isNull():
            s = min(w * 0.4 / lg.width(), h * 0.15 / lg.height())
            lw, lh = lg.width() * s, lg.height() * s
            p.drawImage(QRectF((w - lw) / 2, h * 0.18, lw, lh), lg)
        p.end()
    os.makedirs(os.path.dirname(out), exist_ok=True)
    img.save(out, "PNG")


def key(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
