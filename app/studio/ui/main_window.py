"""Video Studio main window: media on the left, a large aspect-correct preview in the centre, properties on the
right, the timeline below and the export queue as a dock that never hides the preview. Standard Qt widgets and
dialogs throughout; layout is remembered and can be reset."""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QSettings, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QIcon, QKeySequence, QPalette, QColor, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDockWidget, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QSpinBox, QStyle, QSystemTrayIcon, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from .. import assistant, director, fixtures, render, review, templates
from ..core import Studio
from ..timeline import Crop, Editor, Timeline
from .timeline_widget import KEYS, TimelineWidget

APP_NAME = "Video Studio"


class Preview(QWidget):
    """Aspect-correct player for proxies and conformed previews, with a visible quality state."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = QLabel("No preview yet")
        self.state.setAccessibleName("Preview status")
        self.player = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            from PySide6.QtMultimediaWidgets import QVideoWidget
            self.video = QVideoWidget()
            self.video.setAspectRatioMode(Qt.KeepAspectRatio)
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
            self.player.setVideoOutput(self.video)
        except Exception as exc:  # noqa: BLE001
            self.video = QLabel("Playback unavailable: %s" % exc)
            self.video.setAlignment(Qt.AlignCenter)
        self.video.setMinimumSize(270, 300)
        self.video.setAccessibleName("Preview")
        lay.addWidget(self.video, 1)
        row = QHBoxLayout()
        self.play = QPushButton("Play")
        self.play.setAccessibleName("Play or pause preview")
        self.play.clicked.connect(self.toggle)
        self.render_btn = QPushButton("Update preview")
        self.render_btn.setToolTip("Renders a conformed preview from the same timeline as the export")
        row.addWidget(self.play)
        row.addWidget(self.render_btn)
        row.addWidget(self.state, 1)
        lay.addLayout(row)

    def load(self, path: str, state: str):
        self.state.setText(state)
        if self.player:
            self.player.setSource(QUrl.fromLocalFile(path))

    def seek_frame(self, frame: int, fps: float):
        if self.player:
            self.player.setPosition(int(frame / fps * 1000))

    def toggle(self):
        if not self.player:
            return
        from PySide6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            self.play.setText("Play")
        else:
            self.player.play()
            self.play.setText("Pause")


class Properties(QWidget):
    """Numeric / keyboard entry for everything the mouse can do on the timeline."""

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self.item = None
        self.form = QFormLayout(self)
        self.title = QLabel("Select a clip or text on the timeline")
        self.title.setWordWrap(True)
        self.form.addRow(self.title)
        self.start = QSpinBox(); self.start.setRange(0, 10**7); self.start.setSuffix(" f")
        self.length = QSpinBox(); self.length.setRange(1, 10**7); self.length.setSuffix(" f")
        self.speed = QDoubleSpinBox(); self.speed.setRange(0.25, 4.0); self.speed.setSingleStep(0.05)
        self.volume = QDoubleSpinBox(); self.volume.setRange(0, 4.0); self.volume.setSingleStep(0.05)
        self.fade_in = QSpinBox(); self.fade_in.setRange(0, 600); self.fade_in.setSuffix(" f")
        self.fade_out = QSpinBox(); self.fade_out.setRange(0, 600); self.fade_out.setSuffix(" f")
        self.muted = QCheckBox("Muted")
        self.locked = QCheckBox("Locked (kept on regeneration)")
        self.crop = QComboBox(); self.crop.addItems(["cover", "contain", "manual"])
        self.cx = QDoubleSpinBox(); self.cx.setRange(0, 1); self.cx.setSingleStep(0.02)
        self.cy = QDoubleSpinBox(); self.cy.setRange(0, 1); self.cy.setSingleStep(0.02)
        self.zoom = QDoubleSpinBox(); self.zoom.setRange(1, 4); self.zoom.setSingleStep(0.05)
        self.rotate = QComboBox(); self.rotate.addItems(["0", "90", "180", "270"])
        self.sat = QDoubleSpinBox(); self.sat.setRange(0, 2); self.sat.setSingleStep(0.02)
        self.con = QDoubleSpinBox(); self.con.setRange(0.5, 1.5); self.con.setSingleStep(0.02)
        self.text = QPlainTextEdit(); self.text.setMaximumHeight(80)
        for lab, w in [("Start", self.start), ("Length", self.length), ("Speed", self.speed), ("Volume", self.volume),
                       ("Fade in", self.fade_in), ("Fade out", self.fade_out), ("", self.muted), ("", self.locked),
                       ("Crop", self.crop), ("Crop centre X", self.cx), ("Crop centre Y", self.cy), ("Zoom", self.zoom),
                       ("Rotate", self.rotate), ("Saturation", self.sat), ("Contrast", self.con), ("Text", self.text)]:
            w.setAccessibleName(lab or w.text())
            self.form.addRow(lab, w)
        self.apply = QPushButton("Apply changes")
        self.apply.setDefault(True)
        self.apply.clicked.connect(self.commit)
        self.form.addRow(self.apply)
        self.setEnabled(False)

    def show_item(self, it):
        self.item = it
        self.setEnabled(it is not None)
        if it is None:
            self.title.setText("Select a clip or text on the timeline")
            return
        fps = float(self.win.tl.fps) if self.win.tl else 30
        self.title.setText("%s — %s  (%.2f s at %.2f s)" % (it.kind, it.label or it.text[:30], it.length / fps, it.start / fps))
        self.start.setValue(it.start); self.length.setValue(it.length); self.speed.setValue(it.speed)
        self.volume.setValue(it.volume); self.fade_in.setValue(it.fade_in); self.fade_out.setValue(it.fade_out)
        self.muted.setChecked(it.muted); self.locked.setChecked(it.locked)
        self.crop.setCurrentText(it.crop.mode if it.crop.mode in ("cover", "contain", "manual") else "cover")
        self.cx.setValue(it.crop.x); self.cy.setValue(it.crop.y); self.zoom.setValue(it.crop.zoom)
        self.rotate.setCurrentText(str(it.rotate)); self.sat.setValue((it.color or {}).get("saturation", 1))
        self.con.setValue((it.color or {}).get("contrast", 1)); self.text.setPlainText(it.text)
        self.text.setEnabled(it.kind == "text")

    def commit(self):
        it = self.item
        if not it:
            return
        ed = self.win.ed
        try:
            if self.locked.isChecked() != it.locked and not self.locked.isChecked():
                ed.set(it.id, locked=False)
            ed.set(it.id, start=self.start.value(), length=self.length.value(), speed=self.speed.value(),
                   volume=self.volume.value(), fade_in=self.fade_in.value(), fade_out=self.fade_out.value(),
                   muted=self.muted.isChecked(), rotate=int(self.rotate.currentText()),
                   crop=Crop(self.crop.currentText(), self.cx.value(), self.cy.value(), self.zoom.value()),
                   color=dict(it.color or {}, saturation=self.sat.value(), contrast=self.con.value()),
                   text=self.text.toPlainText() if it.kind == "text" else it.text)
            if self.locked.isChecked() and not it.locked:
                ed.set(it.id, locked=True)
            if it.kind == "text":
                facts = self.win.studio.lib.facts(self.win.pid)
                probs = templates.guard([self.text.toPlainText()], facts)
                if probs:
                    QMessageBox.warning(self, APP_NAME, "Check this text before publishing:\n\n" + "\n".join(probs))
        except (PermissionError, ValueError) as exc:
            QMessageBox.information(self, APP_NAME, str(exc))
        self.win.edited()


class QueueView(QWidget):
    COLS = ["Job", "Source", "Preset", "Status", "Progress", "Elapsed", "ETA", "Output", "Recovery"]

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setAccessibleName("Export queue")
        self.table.doubleClicked.connect(self.open_output)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        self.buttons = {}
        for name, fn in [("Up", lambda: self.act("up")), ("Down", lambda: self.act("down")), ("Cancel", lambda: self.act("cancel")),
                         ("Retry", lambda: self.act("retry")), ("Open output", self.open_output),
                         ("Show in folder", self.show_folder)]:
            b = QPushButton(name)
            b.clicked.connect(fn)
            row.addWidget(b)
            self.buttons[name] = b
        self.pause = QCheckBox("Pause dispatch")
        self.pause.toggled.connect(lambda on: self.win.studio.queue.pause(on))
        row.addWidget(self.pause)
        row.addStretch(1)
        lay.addLayout(row)
        self.jobs: List[Dict[str, Any]] = []
        self.known_done: set = set()

    def current(self) -> Optional[Dict[str, Any]]:
        r = self.table.currentRow()
        return self.jobs[r] if 0 <= r < len(self.jobs) else None

    def act(self, what: str):
        j = self.current()
        if not j:
            return
        q = self.win.studio.queue
        {"up": lambda: q.reprioritize(j["id"], 1), "down": lambda: q.reprioritize(j["id"], -1),
         "cancel": lambda: q.cancel(j["id"]), "retry": lambda: q.retry(j["id"])}[what]()
        self.refresh()

    def open_output(self):
        j = self.current()
        if j and j.get("output") and os.path.exists(j["output"]):
            _open(j["output"])

    def show_folder(self):
        j = self.current()
        if j and j.get("output"):
            if sys.platform == "win32" and os.path.exists(j["output"]):
                import subprocess
                subprocess.Popen(["explorer", "/select,", os.path.normpath(j["output"])])
            else:
                _open(os.path.dirname(j["output"]))

    def refresh(self):
        self.pause.blockSignals(True)
        self.pause.setChecked(self.win.studio.queue.paused())
        self.pause.blockSignals(False)
        jobs = self.win.studio.queue.list(100)
        sel = self.current()["id"] if self.current() else None
        self.jobs = jobs
        self.table.setRowCount(len(jobs))
        names = {p["id"]: p["name"] for p in self.win.studio.lib.projects()}
        now = time.time()
        for r, j in enumerate(jobs):
            p = j["payload"]
            el = (j["finished"] or now) - j["started"] if j["started"] else 0
            vals = ["#%d %s%s" % (j["id"], j["kind"], " (preview)" if p.get("preview") else ""),
                    "%s v%s" % (names.get(j["project_id"], "?"), p.get("version", "")), p.get("preset", ""), j["status"],
                    "%d%%" % round(j["progress"] * 100), "%d:%02d" % (el // 60, el % 60) if el else "",
                    ("%d s" % j["eta"]) if j["eta"] and j["status"] == "running" else "", j.get("output") or p.get("output", ""),
                    (j["recovery"] or "") + ((" — " + j["error"]) if j["error"] else "")]
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(str(v)))
            if sel == j["id"]:
                self.table.selectRow(r)
            if j["status"] == "done" and j["id"] not in self.known_done:
                if self.known_done is not None and self.win.ready:
                    self.win.job_finished(j)
                self.known_done.add(j["id"])
        return jobs


def _open(path: str):
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl.fromLocalFile(path))


class AssistantDock(QWidget):
    """Chat with the editing assistant + the director's review with one-click fixes."""

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.score = QLabel("Director review: open a project")
        self.score.setAccessibleName("Director review score")
        f = self.score.font()
        f.setBold(True)
        self.score.setFont(f)
        lay.addWidget(self.score)
        self.issues = QListWidget()
        self.issues.setAccessibleName("Review issues")
        self.issues.setWordWrap(True)
        self.issues.setMaximumHeight(130)
        lay.addWidget(self.issues)
        fix = QPushButton("Fix all")
        fix.setToolTip("Apply every fix the review suggests (one undo step)")
        fix.clicked.connect(lambda: self.send("fix everything"))
        lay.addWidget(fix)
        self.chat = QListWidget()
        self.chat.setWordWrap(True)
        self.chat.setAccessibleName("Assistant conversation")
        lay.addWidget(self.chat, 1)
        chips = QWidget()
        cl = QVBoxLayout(chips)
        cl.setContentsMargins(0, 0, 0, 0)
        row = None
        for n, sug in enumerate(assistant.SUGGESTIONS):
            if n % 2 == 0:
                row = QHBoxLayout()
                cl.addLayout(row)
            b = QPushButton(sug)
            b.clicked.connect(lambda checked=False, t=sug: self.send(t))
            row.addWidget(b)
        lay.addWidget(chips)
        from PySide6.QtWidgets import QLineEdit
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask for a change… e.g. 'start with the kitchen and make it 15 seconds'")
        self.input.setAccessibleName("Ask the assistant")
        self.input.returnPressed.connect(lambda: self.send(self.input.text()))
        lay.addWidget(self.input)
        mrow = QHBoxLayout()
        self.model_lbl = QLabel()
        mb = QPushButton("Local model…")
        mb.clicked.connect(self.configure_model)
        mrow.addWidget(self.model_lbl, 1)
        mrow.addWidget(mb)
        lay.addLayout(mrow)
        self.update_model_label()

    def model_cfg(self) -> Dict[str, Any]:
        s = QSettings("VideoStudio", "VideoStudio")
        return {"url": s.value("assistant_url", ""), "model": s.value("assistant_model", "")}

    def update_model_label(self):
        c = self.model_cfg()
        self.model_lbl.setText("Model: %s" % (c["model"] + " (local)" if c["url"] else "built-in commands only"))

    def configure_model(self):
        from PySide6.QtWidgets import QInputDialog
        c = self.model_cfg()
        url, ok = QInputDialog.getText(self, "Local model", "OpenAI-compatible address on THIS PC\n(Ollama: "
                                       "http://127.0.0.1:11434/v1, LM Studio: http://127.0.0.1:1234/v1). Empty = off:",
                                       text=c["url"] or "http://127.0.0.1:11434/v1")
        if not ok:
            return
        if url and not assistant.local_endpoint_ok(url):
            QMessageBox.warning(self, APP_NAME, "Only a model running on this PC (127.0.0.1 / localhost) can be used.")
            return
        model, ok = QInputDialog.getText(self, "Local model", "Model name (e.g. qwen2.5:7b-instruct):",
                                         text=c["model"] or "qwen2.5:7b-instruct")
        if ok:
            s = QSettings("VideoStudio", "VideoStudio")
            s.setValue("assistant_url", url.strip())
            s.setValue("assistant_model", model.strip())
            self.update_model_label()

    def say(self, who: str, text: str):
        it = QListWidgetItem(("You: " if who == "you" else "Assistant: ") + text)
        if who != "you":
            it.setForeground(self.palette().highlight().color() if False else it.foreground())
        self.chat.addItem(it)
        self.chat.scrollToBottom()

    def send(self, text: str):
        text = (text or "").strip()
        if not text or not self.win.ed:
            return
        self.input.clear()
        self.say("you", text)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ses = assistant.Session(self.win.studio, self.win.pid, self.win.ed)
            r = assistant.handle(ses, text, self.model_cfg())
        finally:
            QApplication.restoreOverrideCursor()
        self.say("assistant", "\n".join(r["messages"]) + ("" if r["used"] in ("rules", "none") else "  [%s]" % r["used"]))
        self.win.tl = self.win.ed.tl
        self.win.refresh_timeline()
        self.win.edited()
        self.refresh_review()

    def refresh_review(self):
        self.issues.clear()
        if not (self.win.pid and self.win.tl):
            return
        assets = {a["id"]: a for a in self.win.studio.lib.assets(self.win.pid)}
        r = review.review(self.win.tl, assets, self.win.studio.lib.facts(self.win.pid))
        self.score.setText("Director review: %d / 100  ·  %d shots, avg %.1f s" % (r["score"], r["shots"], r["avg_shot_s"]))
        for x in r["issues"]:
            self.issues.addItem("%s  %s" % ({"blocker": "⛔", "major": "▲", "minor": "•", "info": "ℹ"}[x["severity"]],
                                            x["message"]))
        if not r["issues"]:
            self.issues.addItem("✓ Nothing to fix")


class NewProjectDialog(QDialog):
    def __init__(self, parent, studio: Studio):
        super().__init__(parent)
        self.setWindowTitle("New promotional short")
        f = QFormLayout(self)
        self.name = QComboBox(); self.name.setEditable(True); self.name.setCurrentText("New project")
        self.plan = QComboBox(); self.plan.addItems(list(templates.PLANS))
        self.fmt = QComboBox(); self.fmt.addItems(["vertical", "square", "landscape"])
        self.brand = QComboBox(); self.brand.addItems([r["name"] for r in studio.db.q("SELECT name FROM brands")] or ["My brand"])
        self.brand.setEditable(True)
        self.facts = QPlainTextEdit()
        self.facts.setPlaceholderText('Confirmed facts as JSON, e.g. {"bedrooms": 2, "city": "Pune", "features": ["Balcony"],'
                                      ' "contact": {"cta": "Book a viewing", "route": "+91 ..."}}')
        for lab, w in [("Name", self.name), ("Template", self.plan), ("Format", self.fmt), ("Brand", self.brand),
                       ("Confirmed facts", self.facts)]:
            w.setAccessibleName(lab)
            f.addRow(lab, w)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)


class MainWindow(QMainWindow):
    def __init__(self, studio: Studio):
        super().__init__()
        self.studio = studio
        self.pid: Optional[int] = None
        self.tl: Optional[Timeline] = None
        self.ed: Optional[Editor] = None
        self.ready = False
        self.preview_job: Optional[int] = None
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.resize(1366, 768)
        self.setDockOptions(QMainWindow.AnimatedDocks | QMainWindow.AllowTabbedDocks)

        self.preview = Preview()
        self.preview.render_btn.clicked.connect(self.make_preview)
        self.setCentralWidget(self.preview)

        self.media = QListWidget()
        self.media.setViewMode(QListWidget.IconMode)
        self.media.setIconSize(QSize(120, 68))
        self.media.setResizeMode(QListWidget.Adjust)
        self.media.setAccessibleName("Project media")
        self.media.itemDoubleClicked.connect(self.preview_asset)
        mw = QWidget()
        ml = QVBoxLayout(mw)
        ml.setContentsMargins(4, 4, 4, 4)
        self.project_box = QComboBox()
        self.project_box.setAccessibleName("Project")
        self.project_box.activated.connect(lambda i: self.open_project(self.project_box.itemData(i)))
        imp = QPushButton("Import media…")
        imp.clicked.connect(self.import_dialog)
        ml.addWidget(self.project_box)
        ml.addWidget(imp)
        ml.addWidget(self.media, 1)
        self.d_media = self._dock("Media", mw, Qt.LeftDockWidgetArea)

        self.props = Properties(self)
        self.d_props = self._dock("Properties", self.props, Qt.RightDockWidgetArea)

        self.timeline = TimelineWidget()
        self.timeline.selectionChanged.connect(self.props.show_item)
        self.timeline.edited.connect(self.edited)
        self.timeline.playheadMoved.connect(lambda f: self.preview.seek_frame(f, float(self.tl.fps) if self.tl else 30))
        self.d_tl = self._dock("Timeline", self.timeline, Qt.BottomDockWidgetArea)

        self.queue = QueueView(self)
        self.d_queue = self._dock("Export queue", self.queue, Qt.BottomDockWidgetArea)
        self.assistant = AssistantDock(self)
        self.d_assist = self._dock("Assistant", self.assistant, Qt.RightDockWidgetArea)
        self.tabifyDockWidget(self.d_props, self.d_assist)
        self.d_assist.raise_()
        self.splitDockWidget(self.d_tl, self.d_queue, Qt.Horizontal)
        self.resizeDocks([self.d_tl, self.d_queue], [900, 460], Qt.Horizontal)
        self.resizeDocks([self.d_media, self.d_props], [280, 300], Qt.Horizontal)

        self._menus()
        self.default_state = self.saveState()
        s = QSettings("VideoStudio", "VideoStudio")
        if s.value("geometry"):
            self.restoreGeometry(s.value("geometry"))
        if s.value("state"):
            self.restoreState(s.value("state"))

        self.tray = QSystemTrayIcon(self.style().standardIcon(QStyle.SP_MediaPlay), self)
        self.tray.setToolTip(APP_NAME)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.autosave = QTimer(self)
        self.autosave.timeout.connect(lambda: self.save("autosave") if self.ed and self.ed.dirty else None)
        self.autosave.start(60_000)
        self.statusBar().showMessage("Ready")
        self.reload_projects()
        self.queue.refresh()
        self.ready = True

    # ------------------------------------------------------------------ layout
    def _dock(self, title: str, w: QWidget, area) -> QDockWidget:
        d = QDockWidget(title, self)
        d.setObjectName(title.replace(" ", "_"))
        d.setWidget(w)
        self.addDockWidget(area, d)
        return d

    def _menus(self):
        def act(menu, text, fn, key=None, tip=""):
            a = QAction(text, self)
            if key:
                a.setShortcut(QKeySequence(key))
            if tip:
                a.setStatusTip(tip)
            a.triggered.connect(fn)
            menu.addAction(a)
            return a
        m = self.menuBar().addMenu("&File")
        act(m, "&New promotional short…", self.new_project, "Ctrl+N")
        act(m, "&Import media…", self.import_dialog, "Ctrl+I")
        act(m, "&Save version", lambda: self.save("saved"), "Ctrl+S")
        act(m, "Project &versions…", self.versions)
        m.addSeparator()
        ex = m.addMenu("&Export")
        for key, p in render.PRESETS.items():
            act(ex, p["label"], lambda checked=False, k=key: self.export(k))
        act(m, "Export &all variants (batch)", self.export_all, "Ctrl+Shift+E")
        m.addSeparator()
        act(m, "E&xit", self.close, "Alt+F4")
        e = self.menuBar().addMenu("&Edit")
        act(e, "&Undo", lambda: self.ed and self.ed.undo() and self.refresh_timeline(), QKeySequence.Undo)
        act(e, "&Redo", lambda: self.ed and self.ed.redo() and self.refresh_timeline(), QKeySequence.Redo)
        v = self.menuBar().addMenu("&View")
        act(v, "&Reset layout", lambda: self.restoreState(self.default_state))
        th = v.addMenu("&Theme")
        for name in ("System", "Light", "Dark"):
            act(th, name, lambda checked=False, n=name: apply_theme(QApplication.instance(), n))
        for d in (self.d_media, self.d_props, self.d_assist, self.d_tl, self.d_queue):
            v.addAction(d.toggleViewAction())
        demo = self.menuBar().addMenu("&Demo")
        act(demo, "Property tour — Pune (8 clips)", lambda: self.load_demo("property"))
        act(demo, "Retail promotion — ceramic mug", lambda: self.load_demo("retail"))
        h = self.menuBar().addMenu("&Help")
        act(h, "Keyboard shortcuts", lambda: QMessageBox.information(self, "Timeline keys", KEYS), "F1")
        act(h, "About", lambda: QMessageBox.about(self, APP_NAME, "%s %s\nLocal video studio. Data folder:\n%s" % (
            APP_NAME, self.studio.version, self.studio.root)))

    def closeEvent(self, e):
        s = QSettings("VideoStudio", "VideoStudio")
        s.setValue("geometry", self.saveGeometry())
        s.setValue("state", self.saveState())
        if self.ed and self.ed.dirty:
            self.save("autosave on close")
        super().closeEvent(e)

    # ------------------------------------------------------------------ projects
    def reload_projects(self):
        self.project_box.clear()
        for p in self.studio.lib.projects():
            self.project_box.addItem("%s (%s)" % (p["name"], p["kind"]), p["id"])

    def open_project(self, pid: int):
        self.pid = pid
        try:
            self.tl = self.studio.load(pid)
        except KeyError:
            self.tl = Timeline()
        self.ed = Editor(self.tl)
        self.refresh_media()
        self.refresh_timeline()
        self.setWindowTitle("%s — %s" % (APP_NAME, self.project_box.currentText()))
        i = self.project_box.findData(pid)
        if i >= 0:
            self.project_box.setCurrentIndex(i)

    def refresh_media(self):
        self.media.clear()
        if not self.pid:
            return
        for a in self.studio.lib.assets(self.pid):
            it = QListWidgetItem(a["label"] + ("" if a["status"] == "ok" else "  ⚠ " + (a["error"] or "")))
            if a.get("thumb") and os.path.exists(a["thumb"]):
                it.setIcon(QIcon(a["thumb"]))
            pr = a["probe"]
            it.setToolTip("%s\n%sx%s %s fps%s%s%s" % (a["path"], pr.get("display_w"), pr.get("display_h"), pr.get("fps"),
                                                    " VFR" if pr.get("vfr") else "", " HDR→SDR on export" if pr.get("hdr") else "",
                                                    "" if pr.get("has_audio") else " no audio"))
            it.setData(Qt.UserRole, a["id"])
            self.media.addItem(it)

    def refresh_timeline(self):
        assets = {a["id"]: a for a in self.studio.lib.assets(self.pid)} if self.pid else {}
        if self.ed:
            self.timeline.set_timeline(self.ed, assets)
        self.props.show_item(None)
        if hasattr(self, "assistant"):
            self.assistant.refresh_review()

    def edited(self):
        self.timeline.update()
        if hasattr(self, "assistant") and self.tl is not None and self.ed is not None:
            self.tl = self.ed.tl
        self.preview.state.setText("Preview out of date — press Update preview")

    def save(self, note: str = "saved") -> Optional[int]:
        if not (self.pid and self.tl):
            return None
        v = self.studio.save(self.pid, self.tl, note)
        self.ed.dirty = False
        self.statusBar().showMessage("Saved version %d" % v, 4000)
        return v

    def versions(self):
        if not self.pid:
            return
        vs = self.studio.versions(self.pid)
        items = ["v%d — %s — %s" % (v["version"], v["note"] or "", time.strftime("%d %b %H:%M", time.localtime(v["created"])))
                 for v in vs]
        from PySide6.QtWidgets import QInputDialog
        s, ok = QInputDialog.getItem(self, "Restore a version", "Versions (newest first):", items, 0, False)
        if ok and s:
            ver = vs[items.index(s)]["version"]
            self.tl = self.studio.load(self.pid, ver)
            self.ed = Editor(self.tl)
            self.save("restored v%d" % ver)
            self.refresh_timeline()

    def new_project(self):
        d = NewProjectDialog(self, self.studio)
        if d.exec() != QDialog.Accepted:
            return
        try:
            facts = json.loads(d.facts.toPlainText() or "{}")
        except ValueError as exc:
            QMessageBox.warning(self, APP_NAME, "Facts must be JSON: %s" % exc)
            return
        bid = self.studio.lib.brand(d.brand.currentText())
        pid = self.studio.lib.project(d.name.currentText(), d.plan.currentText().split("_")[0], bid, facts)
        self.studio.db.put("plan:%d" % pid, {"plan": d.plan.currentText(), "format": d.fmt.currentText()})
        self.studio.save(pid, Timeline(), "empty")
        self.reload_projects()
        self.open_project(pid)
        self.import_dialog()

    def import_dialog(self):
        if not self.pid:
            self.new_project()
            return
        files, _ = QFileDialog.getOpenFileNames(self, "Import media", "", "Media (*.mp4 *.mov *.webm *.m4v *.jpg *.jpeg *.png "
                                                                        "*.wav *.mp3 *.aac *.m4a);;All files (*)")
        self.import_files(files)

    def import_files(self, files: List[str]):
        if not files or not self.pid:
            return
        bad = []
        for f in files:
            a = self.studio.lib.import_file(self.pid, f)
            if a["status"] == "ok":
                self.studio.queue.add("cache", {"asset_id": a["id"]}, self.pid, priority=3)
            else:
                bad.append("%s: %s" % (os.path.basename(f), a["error"]))
        self.refresh_media()
        if bad:
            QMessageBox.warning(self, APP_NAME, "Some files could not be imported:\n\n" + "\n".join(bad))
        plan = self.studio.db.get("plan:%d" % self.pid)
        if plan and not any(t.items for t in self.tl.tracks):
            self.generate_draft(plan["plan"], plan["format"])

    def generate_draft(self, plan: str, fmt: str):
        """Director draft: analysed footage, best moments, motion, beat-cut, grade, animated text, sound design."""
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            new = director.build(self.studio, self.pid, plan, fmt)
        finally:
            QApplication.restoreOverrideCursor()
        from ..timeline import regenerate
        self.tl = regenerate(self.tl, new) if self.tl else new
        self.ed = Editor(self.tl)
        self.save("director draft")
        self.refresh_timeline()
        if new.meta.get("guard"):
            QMessageBox.warning(self, APP_NAME, "Text needing review:\n\n" + "\n".join(new.meta["guard"]))
        if new.meta.get("omitted"):
            self.statusBar().showMessage("Not shown (not confirmed): " + ", ".join(new.meta["omitted"]), 8000)

    def load_demo(self, kind: str):
        self.statusBar().showMessage("Creating the %s demo clips locally…" % kind)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            root = os.path.join(self.studio.root, "demo_media")
            fx = fixtures.make_property(root) if kind == "property" else fixtures.make_retail(root)
            L = fixtures.load_into(self.studio.lib, fx, kind)
            for a in L["assets"] + ([L["music"]] if L.get("music") else []):
                self.studio.lib.build_cache(a["id"], proxies=False)
            plan = "property_tour_30" if kind == "property" else "product_promo_15"
            self.reload_projects()
            self.pid = L["project"]
            self.tl = Timeline()
            self.generate_draft(plan, "vertical")
            self.open_project(L["project"])
        finally:
            QApplication.restoreOverrideCursor()
        self.statusBar().showMessage("Demo ready: edit the draft, then File > Export", 8000)

    def preview_asset(self, it: QListWidgetItem):
        a = self.studio.lib.asset(it.data(Qt.UserRole))
        self.preview.load(a.get("proxy") or a["path"], "Source: %s (%s)" % (a["label"], "proxy" if a.get("proxy") else "original"))

    # ------------------------------------------------------------------ export / preview
    def export(self, preset: str):
        if not self.pid:
            return
        self.save("export %s" % preset)
        jid = self.studio.enqueue_render(self.pid, preset)
        self.statusBar().showMessage("Queued export #%d (%s)" % (jid, preset), 5000)
        self.queue.refresh()

    def export_all(self):
        for k in ("vertical_1080", "square_1080", "landscape_1080"):
            self.export(k)

    def make_preview(self):
        if not self.pid:
            return
        self.save("preview")
        self.preview_job = self.studio.enqueue_render(self.pid, "vertical_1080" if self.tl.height > self.tl.width else
                                                      "square_1080" if self.tl.height == self.tl.width else "landscape_1080",
                                                      preview=True)
        self.preview.state.setText("Rendering conformed preview…")

    def job_finished(self, j: Dict[str, Any]):
        if j["id"] == self.preview_job:
            self.preview.load(j["output"], "Conformed preview (half resolution, same timeline as export)")
            self.preview_job = None
            return
        if j["kind"] == "render":
            self.tray.showMessage(APP_NAME, "Export finished: %s" % os.path.basename(j["output"] or ""),
                                  QSystemTrayIcon.Information, 6000)
        if j["kind"] == "cache":
            self.refresh_media()

    def tick(self):
        jobs = self.queue.refresh()
        running = [j for j in jobs if j["status"] == "running"]
        self.tray.setToolTip("%s — %d job(s) running" % (APP_NAME, len(running)) if running else APP_NAME)

    # ------------------------------------------------------------------ drag and drop from Explorer
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.import_files([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])


def apply_theme(app: QApplication, name: str):
    """System follows Windows (including high contrast). Light/Dark use Fusion palettes with >= 7:1 body text."""
    QSettings("VideoStudio", "VideoStudio").setValue("theme", name)
    if name == "System":
        app.setPalette(app.style().standardPalette())
        return
    app.setStyle("Fusion")
    p = QPalette()
    if name == "Dark":
        bg, base, text, alt, hl = "#1E1F22", "#16171A", "#F2F2F2", "#26282C", "#2F6FDE"
    else:
        bg, base, text, alt, hl = "#F3F3F3", "#FFFFFF", "#111111", "#EAEAEA", "#1F5FC4"
    for role, c in [(QPalette.Window, bg), (QPalette.Base, base), (QPalette.AlternateBase, alt), (QPalette.Text, text),
                    (QPalette.WindowText, text), (QPalette.Button, alt), (QPalette.ButtonText, text),
                    (QPalette.Highlight, hl), (QPalette.HighlightedText, "#FFFFFF"), (QPalette.ToolTipBase, base),
                    (QPalette.ToolTipText, text), (QPalette.Mid, "#888888")]:
        p.setColor(role, QColor(c))
    app.setPalette(p)
