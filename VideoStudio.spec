# PyInstaller spec: dist\VideoStudio\ with VideoStudio.exe (editor) + VideoStudioWorker.exe (jobs), sharing one runtime.
# Development/portable build. The release installer (pyside6-deploy + Inno Setup) is phase S6 in docs/MASTER_PLAN.md.
# -*- mode: python ; coding: utf-8 -*-
import os
ROOT = os.path.abspath(".")
APP = os.path.join(ROOT, "app")
datas = [(os.path.join(APP, "studio", "migrations"), os.path.join("studio", "migrations")),
         (os.path.join(APP, "studio", "fonts"), os.path.join("studio", "fonts"))]
hidden = ["PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "studio_demo", "cv2", "numpy", "studio.sources.commons",
          "videoai.llm.ai", "videoai.agent.jsonstream"]
ex = ["tkinter", "numpy", "IPython", "pytest", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
      "PySide6.QtQuick3D", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtPdf"]
a1 = Analysis([os.path.join(APP, "studio_main.py")], pathex=[APP], datas=datas, hiddenimports=hidden, excludes=ex)
a2 = Analysis([os.path.join(APP, "studio_worker.py")], pathex=[APP], datas=datas, hiddenimports=hidden, excludes=ex)
e1 = EXE(PYZ(a1.pure), a1.scripts, [], exclude_binaries=True, name="VideoStudio", console=False,
         icon=os.path.join(ROOT, "assets", "video-ai.ico"))
e2 = EXE(PYZ(a2.pure), a2.scripts, [], exclude_binaries=True, name="VideoStudioWorker", console=True,
         icon=os.path.join(ROOT, "assets", "video-ai.ico"))
COLLECT(e1, a1.binaries, a1.datas, e2, a2.binaries, a2.datas, name="VideoStudio", upx=False)
