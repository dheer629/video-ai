"""VideoStudio: the desktop editor. Rendering and other heavy work run in VideoStudioWorker."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="VideoStudio")
    p.add_argument("--root", default="", help="data folder (default: %%LOCALAPPDATA%%\\VideoStudio)")
    p.add_argument("--demo", choices=["property", "retail"], help="open with a demo project")
    p.add_argument("--screenshot", default="", help="save a window screenshot and exit (tests, docs)")
    p.add_argument("--no-worker", action="store_true")
    a = p.parse_args(argv)
    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtWidgets import QApplication
    from studio.core import Studio
    from studio.ui.main_window import MainWindow, apply_theme
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Video Studio")
    app.setOrganizationName("VideoStudio")
    apply_theme(app, QSettings("VideoStudio", "VideoStudio").value("theme", "System"))
    st = Studio(a.root or None)
    w = MainWindow(st)
    if not a.no_worker:
        st.start_worker()
        orig = st.queue.add

        def add_and_wake(*args, **kw):            # a worker that idled out is started again on demand
            jid = orig(*args, **kw)
            st.start_worker()
            return jid
        st.queue.add = add_and_wake
    w.show()
    if a.demo:
        w.load_demo(a.demo)
    if a.screenshot:
        def shot():
            w.grab().save(a.screenshot)
            app.quit()
        QTimer.singleShot(1500, shot)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
