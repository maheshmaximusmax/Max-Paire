# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Max Paire v2.0.

Supports two modes via environment variable ``MAXPAIRE_MODE``:
  - ``onedir``  (default): instant-start folder bundle for MaxPaire-Setup.exe
  - ``onefile``          : single portable executable MaxPaire-Portable.exe
"""

import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve().parent
MODE = os.environ.get("MAXPAIRE_MODE", "onedir").strip().lower()
ICON_ICO = str(ROOT / "assets" / "app_icon.ico")
VERSION_FILE = str(ROOT / "packaging" / "version_info.txt")
MANIFEST_FILE = str(ROOT / "packaging" / "app.manifest")

ctk_datas, ctk_bins, ctk_hidden = collect_all("customtkinter")

datas = [
    (str(ROOT / "assets" / "app_icon.png"), "assets"),
    (str(ROOT / "assets" / "app_icon.ico"), "assets"),
    *ctk_datas,
]

binaries = [
    *ctk_bins,
]

hiddenimports = [
    "pyaudiowpatch",
    "pystray",
    "pystray._win32",
    "PIL._tkinter_finder",
    "PIL.ImageTk",
    "audioop",
    *ctk_hidden,
]

excludes = [
    "numpy",
    "scipy",
    "pandas",
    "matplotlib",
    "pytest",
    "unittest",
    "tkinter.test",
    "pydoc",
]

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=1,
)

pyz = PYZ(a.pure, a.zipped_data)

if MODE == "onefile":
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="MaxPaire-Portable",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,  # UPX triggers false-positive AV flags on other laptops
        console=False,
        disable_windowed_traceback=False,
        icon=ICON_ICO,
        version=VERSION_FILE,
        manifest=MANIFEST_FILE,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="MaxPaire",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,  # Avoid AV false positives
        console=False,
        disable_windowed_traceback=False,
        icon=ICON_ICO,
        version=VERSION_FILE,
        manifest=MANIFEST_FILE,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="MaxPaire",
    )
