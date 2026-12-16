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


def _doc(text: str, font, inner: float, fg: str, visible: Optional[int] = None):
    """Rich-text layout (Qt shapes Devanagari correctly). Characters after `visible` are laid out but transparent,
    so a word-by-word reveal never re-wraps or shifts."""
    from PySide6.QtGui import QTextDocument, QTextOption
    import html
    doc = QTextDocument()
    doc.setDocumentMargin(0)
    doc.setDefaultFont(font)
    o = QTextOption()
    o.setAlignment(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AlignHCenter)
    o.setWrapMode(QTextOption.WordWrap)
    doc.setDefaultTextOption(o)
    a, b = (text, "") if visible is None else (text[:visible], text[visible:])
    esc = lambda x: html.escape(x).replace("\n", "<br>")
    doc.setHtml('<div align="center" style="color:%s;font-weight:%d">%s<span style="color:rgba(0,0,0,0)">%s</span></div>'
                % (fg[:7], font.weight(), esc(a), esc(b)))
    doc.setTextWidth(inner)
    return doc


def render_text(text: str, style: Dict[str, Any], w: int, h: int, out: str, guide: str = "",
                layout_text: str = "") -> List[str]:
    """Draws one text layer as a full-frame transparent PNG. Returns warnings (clipped, low contrast, glyphs).
    layout_text: lay out this (longer) text but show only `text` (its prefix) - for word-by-word reveals."""
    _qt()
    from PySide6.QtCore import QRectF, QPointF, Qt
    from PySide6.QtGui import QFont, QImage, QPainter
    full = layout_text or text
    guide = guide or ("reels" if h > w else "square" if h == w else "landscape")
    l, t, r, b = safe_area(w, h, guide)
    base_size = int(style.get("size", 64) * (w / 1080.0))
    box_w = w - l - r
    warnings = []
    miss = missing_glyphs(full)
    if miss:
        warnings.append("no font can draw %s in \"%s\"" % (" ".join(miss), full[:40]))
    bar = style.get("bar") or ""
    size = base_size
    while True:
        font = QFont()
        font.setFamilies(FAMILIES)
        font.setPixelSize(max(12, size))
        font.setWeight(QFont.Weight(int(style.get("weight", 600))))
        pad = size * 0.45
        barw = int(size * 0.16) if bar else 0
        inner = box_w - 2 * pad - barw
        doc = _doc(full, font, inner, style.get("fg", "#FFFFFF"))
        tw, th = doc.idealWidth(), doc.size().height()
        fits = tw <= inner + 0.5 and th + 2 * pad <= h - t - b
        if fits or size <= base_size * 0.55:
            break
        size = int(size * 0.94)
    if not fits:
        warnings.append("text does not fit the safe area: \"%s\"" % full[:40])
    elif size < base_size:
        warnings.append("text reduced to %d%% to fit: \"%s\"" % (round(100 * size / base_size), full[:40]))
    bw, bh = min(box_w, tw + 2 * pad + barw), th + 2 * pad
    pos = style.get("pos", "lower")
    y = {"top": t, "center": (h - bh) / 2, "lower": h - b - bh}.get(pos, h - b - bh)
    x = (w - bw) / 2
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    bg = style.get("bg", "#000000AA")
    if bg:
        p.setPen(Qt.NoPen)
        p.setBrush(_color(bg))
        p.drawRoundedRect(QRectF(x, y, bw, bh), size * 0.22, size * 0.22)
    if bar:
        p.setPen(Qt.NoPen)
        p.setBrush(_color(bar))
        p.drawRoundedRect(QRectF(x, y, barw, bh), barw / 2, barw / 2)
    vis = len(text) if layout_text else None
    d2 = _doc(full, font, tw + 1, style.get("fg", "#FFFFFF"), vis)
    p.translate(QPointF(x + barw + pad + (bw - barw - 2 * pad - (tw + 1)) / 2, y + pad))
    d2.drawContents(p)
    p.end()
    fg = style.get("fg", "#FFFFFF")
    if bg and len(bg.lstrip("#")) in (6, 8):
        alpha = int(bg.lstrip("#")[6:8] or "FF", 16)
        ratio = contrast(fg, bg[:7]) if alpha >= 0xAA else min(contrast(fg, "#FFFFFF"), contrast(fg, bg[:7]))
        if ratio < 4.5:
            warnings.append("low contrast %.1f:1 for \"%s\"" % (ratio, full[:40]))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    img.save(out, "PNG")
    return warnings


def render_logo(logo: str, w: int, h: int, out: str, width_frac: float = 0.5, pos: str = "upper") -> None:
    """Logo on a transparent full frame: 'upper' (end card, centred) or 'corner' (watermark in the safe area)."""
    _qt()
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage, QPainter
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    lg = QImage(logo)
    if not lg.isNull():
        lg = _trim(lg)
        lw = w * width_frac
        lh = lw * lg.height() / max(1, lg.width())
        l, t, r, b = safe_area(w, h, "reels" if h > w else "square" if h == w else "landscape")
        if pos == "corner":
            rect = QRectF(l, t * 0.55, lw, lh)
        else:
            rect = QRectF((w - lw) / 2, h * 0.30 - lh / 2, lw, lh)
        p = QPainter(img)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(rect, lg)
        p.end()
    os.makedirs(os.path.dirname(out), exist_ok=True)
    img.save(out, "PNG")


def _trim(img):
    """Crops transparent margins so logo sizing refers to the visible mark."""
    from PySide6.QtGui import QImage
    a = img.convertToFormat(QImage.Format_ARGB32)
    w, h = a.width(), a.height()
    xs, ys = [], []
    step = max(1, min(w, h) // 200)
    for y in range(0, h, step):
        for x in range(0, w, step):
            if (a.pixel(x, y) >> 24) & 0xFF > 10:
                xs.append(x)
                ys.append(y)
    if not xs:
        return img
    return a.copy(min(xs), min(ys), max(xs) - min(xs) + step, max(ys) - min(ys) + step)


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
