# PyInstaller spec - ONE self-contained file: dist\video-ai.exe   (build: Build_EXE.bat)
# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(".")
APP = os.path.join(ROOT, "app")
hidden = ["videoai." + m for m in ("core", "server", "bench", "checks", "hotkeys")]
hidden += ["videoai.desktop." + m for m in ("win", "windows", "sim", "model", "base", "win_png")]
hidden += ["videoai.agent." + m for m in ("loop", "safety", "skills", "prompts", "jsonstream")]
hidden += ["videoai.llm." + m for m in ("ai", "sso", "secretstore")]
hidden += collect_submodules("comtypes")
hidden += ["webview", "webview.platforms.winforms", "webview.platforms.edgechromium", "clr_loader", "pythonnet",
           "http.server", "webbrowser", "ctypes.wintypes", "urllib.request", "ssl", "secrets", "queue"]

a = Analysis(
    [os.path.join(APP, "main.py")],
    pathex=[APP],
    datas=[(os.path.join(APP, "web"), "web")],
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "numpy", "PIL", "pytest", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="video-ai",
    icon=os.path.join(ROOT, "assets", "video-ai.ico"),
    console=False,
    upx=False,
    runtime_tmpdir=None,
)
