"""Custom-painted timeline: ruler, video/audio/overlay/caption lanes, clip thumbnails, waveforms, playhead, zoom and
snapping. Every mouse operation has a keyboard equivalent (see KEYS) and the properties panel gives numeric entry."""
from __future__ import annotations

import json
import os
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..timeline import Editor, Item, Timeline

LANES = [("overlay", "Text / overlays"), ("caption", "Captions"), ("video", "Video"), ("audio", "Audio")]
KEYS = """Left/Right: 1 frame   Shift+Left/Right: 1 second   Home/End: start/end
Alt+Left/Right: move selected clip 1 frame (Shift: 1 s)   [ / ]: trim start/end to playhead
S: split at playhead   Delete: delete   Ctrl+D: duplicate   L: lock   M: mute   Ctrl +/-: zoom   Tab: next clip"""
COLORS = {"clip": "#3B6EA5", "image": "#5B7F3A", "card": "#7A4E8C", "text": "#B5651D", "audio": "#2E7D6B",
          "gap": "#444444"}


class TimelineWidget(QWidget):
    selectionChanged = Signal(object)      # Item or None
    edited = Signal()
    playheadMoved = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tl: Optional[Timeline] = None
        self.ed: Optional[Editor] = None
        self.sel: Optional[str] = None
        self.playhead = 0
        self.ppf = 3.0                       # pixels per frame
        self.head_w = 120
        self.lane_h = 54
        self.ruler_h = 24
        self.scroll_x = 0
        self.thumbs: Dict[int, QPixmap] = {}
        self.waves: Dict[int, List[float]] = {}
        self._drag: Optional[Tuple[str, str, int, int, int]] = None    # (mode, item, x0, start0, len0)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(self.ruler_h + self.lane_h * len(LANES) + 8)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setAccessibleName("Timeline")
        self.setAccessibleDescription(KEYS)
        self.setToolTip(KEYS)

    # ------------------------------------------------------------------ data
    def set_timeline(self, ed: Editor, assets: Dict[int, dict]):
        self.ed, self.tl = ed, ed.tl
        self.thumbs.clear()
        self.waves.clear()
        for aid, a in assets.items():
            if a.get("thumb") and os.path.exists(a["thumb"]):
                self.thumbs[aid] = QPixmap(a["thumb"])
            if a.get("waveform") and os.path.exists(a["waveform"]):
                try:
                    self.waves[aid] = json.load(open(a["waveform"]))
                except ValueError:
                    pass
        self.sel = None
        self.update()

    def selected(self) -> Optional[Item]:
        if not (self.tl and self.sel):
            return None
        try:
            return self.tl.find(self.sel)[1]
        except KeyError:
            return None

    # ------------------------------------------------------------------ geometry
    def x_of(self, frame: int) -> float:
        return self.head_w + frame * self.ppf - self.scroll_x

    def frame_at(self, x: float) -> int:
        return max(0, int(round((x - self.head_w + self.scroll_x) / self.ppf)))

    def lane_rect(self, n: int) -> QRectF:
        return QRectF(0, self.ruler_h + n * self.lane_h, self.width(), self.lane_h)

    def item_rects(self):
        if not self.tl:
            return
        for n, (kind, _) in enumerate(LANES):
            lr = self.lane_rect(n)
            for t in self.tl.tracks:
                if t.kind != kind:
                    continue
                for it in t.items:
                    yield it, QRectF(self.x_of(it.start), lr.top() + 4, max(3.0, it.length * self.ppf), lr.height() - 8)

    # ------------------------------------------------------------------ paint
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        base, text, mid = pal.base().color(), pal.text().color(), pal.mid().color()
        p.fillRect(self.rect(), base)
        if not self.tl:
            p.setPen(text)
            p.drawText(self.rect(), Qt.AlignCenter, "Open or create a project to edit its timeline")
            return
        fps = float(self.tl.fps)
        # ruler
        p.fillRect(QRectF(0, 0, self.width(), self.ruler_h), pal.alternateBase())
        step_s = max(1, int(60 / (self.ppf * fps)) or 1)
        for s_ in range(0, int(self.tl.length / fps) + 60, step_s):
            x = self.x_of(int(s_ * fps))
            if x < self.head_w or x > self.width():
                continue
            p.setPen(QPen(mid))
            p.drawLine(QPointF(x, self.ruler_h - 8), QPointF(x, self.ruler_h))
            p.setPen(text)
            p.drawText(QPointF(x + 3, 15), "%d:%02d" % (s_ // 60, s_ % 60))
        # lanes
        f = QFont(self.font())
        for n, (kind, name) in enumerate(LANES):
            lr = self.lane_rect(n)
            p.fillRect(lr, base if n % 2 else pal.alternateBase().color())
            p.setPen(text)
            p.drawText(QRectF(8, lr.top(), self.head_w - 10, lr.height()), Qt.AlignVCenter, name)
        p.setClipRect(QRectF(self.head_w, 0, self.width() - self.head_w, self.height()))
        for it, r in self.item_rects():
            col = QColor(COLORS.get(it.kind, "#666"))
            if it.muted:
                col = col.darker(160)
            p.setPen(QPen(QColor("#FFD54F"), 2) if it.id == self.sel else QPen(col.darker(140), 1))
            p.setBrush(col)
            p.drawRoundedRect(r, 4, 4)
            if it.asset in self.thumbs and it.kind in ("clip", "image") and r.width() > 40:
                pm = self.thumbs[it.asset]
                th = r.height() - 4
                tw = th * pm.width() / max(1, pm.height())
                x = r.left() + 2
                while x < r.right() - 2:
                    p.drawPixmap(QRectF(x, r.top() + 2, min(tw, r.right() - 2 - x), th), pm,
                                 QRectF(0, 0, pm.width() * min(1, (r.right() - 2 - x) / tw), pm.height()))
                    x += tw * 3
            if it.kind == "audio" and it.asset in self.waves:
                w = self.waves[it.asset]
                p.setPen(QPen(QColor(255, 255, 255, 150), 1))
                mid_y = r.center().y()
                for i in range(int(r.width())):
                    v = w[min(len(w) - 1, int(i / max(1, r.width()) * len(w)))] if w else 0
                    p.drawLine(QPointF(r.left() + i, mid_y - v * r.height() / 2), QPointF(r.left() + i, mid_y + v * r.height() / 2))
            p.setPen(QColor("#FFFFFF"))
            label = (("🔒 " if it.locked else "") + ("🔇 " if it.muted else "") + (it.text.replace("\n", " ") if it.text else it.label))
            p.drawText(r.adjusted(6, 2, -4, -2), Qt.AlignLeft | Qt.AlignTop, label)
            ov = it.style.get("transition", 0) if isinstance(it.style, dict) else 0
            if ov:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 60))
                p.drawRect(QRectF(r.left(), r.top(), ov * self.ppf, r.height()))
        # playhead
        x = self.x_of(self.playhead)
        p.setPen(QPen(QColor("#E53935"), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        p.end()

    # ------------------------------------------------------------------ mouse
    def hit(self, pos) -> Tuple[Optional[Item], str]:
        for it, r in reversed(list(self.item_rects())):
            if r.contains(pos):
                if pos.x() - r.left() < 6:
                    return it, "trim_head"
                if r.right() - pos.x() < 6:
                    return it, "trim_tail"
                return it, "move"
        return None, ""

    def mousePressEvent(self, e):
        self.setFocus()
        pos = e.position()
        if pos.y() < self.ruler_h:
            self.set_playhead(self.frame_at(pos.x()))
            return
        it, mode = self.hit(pos)
        self.sel = it.id if it else None
        self.selectionChanged.emit(it)
        if it and not it.locked:
            self._drag = (mode, it.id, pos.x(), it.start, it.length)
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if not self._drag:
            it, mode = self.hit(pos)
            self.setCursor(Qt.SizeHorCursor if mode.startswith("trim") else Qt.ArrowCursor)
            if e.buttons() & Qt.LeftButton and pos.y() < self.ruler_h:
                self.set_playhead(self.frame_at(pos.x()))
            return
        mode, iid, x0, s0, l0 = self._drag
        d = int(round((pos.x() - x0) / self.ppf))
        _, it = self.tl.find(iid)
        if mode == "move":
            it.start = self.ed.snap_to(max(0, s0 + d), tolerance=int(6 / self.ppf) + 1)
        elif mode == "trim_head":
            d = min(d, l0 - 1)
            it.start, it.length = s0 + d, l0 - d
        else:
            it.length = max(1, l0 + d)
        self.update()

    def mouseReleaseEvent(self, e):
        if not self._drag:
            return
        mode, iid, x0, s0, l0 = self._drag
        self._drag = None
        _, it = self.tl.find(iid)
        ns, nl = it.start, it.length
        it.start, it.length = s0, l0                      # replay through the editor so it is one undo step
        if (ns, nl) != (s0, l0):
            if mode == "move":
                self.ed.move(iid, ns)
            elif mode == "trim_head":
                self.ed.trim(iid, head=ns - s0)
            else:
                self.ed.trim(iid, tail=l0 - nl)
            self.edited.emit()
        self.update()

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.zoom(1.25 if e.angleDelta().y() > 0 else 0.8)
        else:
            self.scroll_x = max(0, self.scroll_x - e.angleDelta().y())
            self.update()

    # ------------------------------------------------------------------ keyboard (every drag has an equivalent)
    def zoom(self, k: float):
        self.ppf = min(40.0, max(0.2, self.ppf * k))
        self.update()

    def set_playhead(self, f: int):
        self.playhead = max(0, min(f, max(0, (self.tl.length if self.tl else 0))))
        self.playheadMoved.emit(self.playhead)
        self.update()

    def keyPressEvent(self, e):
        if not self.tl:
            return
        fps = int(round(float(self.tl.fps)))
        k, m = e.key(), e.modifiers()
        step = fps if m & Qt.ShiftModifier else 1
        it = self.selected()
        try:
            if k in (Qt.Key_Left, Qt.Key_Right) and m & Qt.AltModifier and it:
                self.ed.move(it.id, it.start + (step if k == Qt.Key_Right else -step))
                self.edited.emit()
            elif k == Qt.Key_Left:
                self.set_playhead(self.playhead - step)
            elif k == Qt.Key_Right:
                self.set_playhead(self.playhead + step)
            elif k == Qt.Key_Home:
                self.set_playhead(0)
            elif k == Qt.Key_End:
                self.set_playhead(self.tl.length)
            elif k == Qt.Key_S and it:
                self.ed.split(it.id, self.playhead)
                self.edited.emit()
            elif k == Qt.Key_BracketLeft and it and it.start < self.playhead < it.start + it.length:
                self.ed.trim(it.id, head=self.playhead - it.start)
                self.edited.emit()
            elif k == Qt.Key_BracketRight and it and it.start < self.playhead < it.start + it.length:
                self.ed.trim(it.id, tail=it.start + it.length - self.playhead)
                self.edited.emit()
            elif k == Qt.Key_Delete and it:
                self.ed.delete(it.id)
                self.sel = None
                self.selectionChanged.emit(None)
                self.edited.emit()
            elif k == Qt.Key_D and m & Qt.ControlModifier and it:
                d = self.ed.duplicate(it.id)
                self.sel = d.id
                self.edited.emit()
            elif k == Qt.Key_L and it:
                self.ed.set(it.id, locked=not it.locked)
                self.edited.emit()
            elif k == Qt.Key_M and it:
                self.ed.set(it.id, muted=not it.muted)
                self.edited.emit()
            elif k in (Qt.Key_Plus, Qt.Key_Equal) and m & Qt.ControlModifier:
                self.zoom(1.25)
            elif k == Qt.Key_Minus and m & Qt.ControlModifier:
                self.zoom(0.8)
            elif k == Qt.Key_Tab:
                items = sorted((x for x, _ in self.item_rects()), key=lambda x: (x.start, x.id))
                if items:
                    ids = [x.id for x in items]
                    nxt = items[(ids.index(self.sel) + 1) % len(items)] if self.sel in ids else items[0]
                    self.sel = nxt.id
                    self.set_playhead(nxt.start)
                    self.selectionChanged.emit(nxt)
            else:
                return super().keyPressEvent(e)
        except (PermissionError, ValueError) as exc:
            self.window().statusBar().showMessage(str(exc), 5000)
        self.update()

    def focusNextPrevChild(self, nxt: bool) -> bool:          # Tab cycles clips inside the timeline
        return False if self.tl and self.hasFocus() else super().focusNextPrevChild(nxt)
