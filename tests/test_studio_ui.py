"""The desktop window, driven like a keyboard-only user (pytest-qt, offscreen)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import Qt  # noqa: E402

from studio import jobs  # noqa: E402
from studio.core import Studio  # noqa: E402
from studio.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture
def win(qtbot, tmp_path):
    st = Studio(str(tmp_path / "st"))
    st.db.put("export_dir", str(tmp_path / "exports"))
    w = MainWindow(st)
    qtbot.addWidget(w)
    w.show()
    return w


def test_demo_edit_by_keyboard_and_export(win, qtbot):
    win.load_demo("retail")
    tl = win.timeline
    assert win.tl.length == 450 and win.media.count() >= 5
    tl.setFocus()
    qtbot.keyClick(tl, Qt.Key_Tab)                              # select first clip
    first = tl.selected()
    assert first is not None
    tl.set_playhead(first.start + 20)
    n = sum(len(t.items) for t in win.tl.tracks)
    qtbot.keyClick(tl, Qt.Key_S)                                # split at playhead
    assert sum(len(t.items) for t in win.tl.tracks) == n + 1
    win.ed.undo()                                               # Edit > Undo (Ctrl+Z)
    assert sum(len(t.items) for t in win.tl.tracks) == n
    start = first.start
    tl.sel = first.id
    qtbot.keyClick(tl, Qt.Key_Right, Qt.AltModifier)            # keyboard alternative to dragging
    assert win.tl.find(first.id)[1].start == start + 1
    qtbot.keyClick(tl, Qt.Key_L)                                # lock
    assert win.tl.find(first.id)[1].locked
    qtbot.keyClick(tl, Qt.Key_Right, Qt.AltModifier)            # locked: does not move
    assert win.tl.find(first.id)[1].start == start + 1
    # numeric entry in the properties panel
    tl.selectionChanged.emit(win.tl.find(first.id)[1])
    win.props.locked.setChecked(False)
    win.props.length.setValue(40)
    win.props.commit()
    assert win.tl.find(first.id)[1].length == 40
    win.export("square_1080")
    assert jobs.serve(win.studio, once=True) >= 1
    done = [j for j in win.queue.refresh() if j["kind"] == "render"]
    assert done and done[0]["status"] == "done" and os.path.exists(done[0]["output"])
    assert win.queue.table.rowCount() >= 1


def test_layout_reset_accessibility_and_versions(win):
    names = [w.accessibleName() for w in (win.timeline, win.preview.video, win.queue.table, win.media, win.project_box)]
    assert all(names), names
    win.load_demo("retail")
    v1 = win.save("one")
    win.ed.set(win.tl.track("video").items[0].id, volume=0.5)
    v2 = win.save("two")
    assert v2 == v1 + 1 and len(win.studio.versions(win.pid)) >= 2
    win.d_queue.hide()
    win.restoreState(win.default_state)
    assert win.d_queue.isVisible() or not win.isVisible()


def test_assistant_dock_edits_and_reviews(win):
    win.load_demo("retail")
    size0 = [i.style["size"] for i in win.tl.track("overlay").items if i.kind == "text"][0]
    win.assistant.send("bigger text")
    size1 = [i.style["size"] for i in win.tl.track("overlay").items if i.kind == "text"][0]
    assert size1 > size0
    assert "Director review:" in win.assistant.score.text()
    assert win.assistant.chat.count() == 2
    win.assistant.send("undo")
    assert [i.style["size"] for i in win.tl.track("overlay").items if i.kind == "text"][0] == size0
