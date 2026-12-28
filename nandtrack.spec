# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for a single windowed NANDTrack.exe.

Build with:  pyinstaller nandtrack.spec --noconfirm --clean
"""

import os
from pathlib import Path

block_cipher = None

# PySide6 ships a lot of Qt. Leaving these out takes the one-file build from
# roughly 180 MB down to about 60 MB without losing anything the app uses.
EXCLUDES = [
    "PySide6.Qt3DAnimation", "PySide6.Qt3DCore", "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput", "PySide6.Qt3DLogic", "PySide6.Qt3DRender",
    "PySide6.QtBluetooth", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets", "PySide6.QtNetworkAuth", "PySide6.QtNfc",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtPositioning",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2", "PySide6.QtQuickWidgets", "PySide6.QtRemoteObjects",
    "PySide6.QtScxml", "PySide6.QtSensors", "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio", "PySide6.QtSql", "PySide6.QtStateMachine",
    "PySide6.QtTest", "PySide6.QtTextToSpeech", "PySide6.QtWebChannel",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineQuick", "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebSockets",
    "matplotlib", "scipy", "pandas", "IPython", "tkinter", "PyQt5", "PyQt6",
]

icon = "nandtrack.ico" if os.path.exists("nandtrack.ico") else None

a = Analysis(
    ["run.py"],
    pathex=[],
    binaries=[],
    # Retailer extraction rules, and the pictures the stylesheet uses;
    # paths.resource("rules", ...) and resource("art") find them here.
    datas=[("nandtrack/rules/*.json", "rules"), ("nandtrack/art/*.svg", "art")],
    hiddenimports=["pyqtgraph", "numpy"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# Without this plugin Qt can't ask Windows about the internet connection, and a
# lost one is only noticed when a page can't be fetched. No error would say so.
if os.name == "nt" and not any("qnetworklistmanager" in name.lower() for name, *_ in a.binaries):
    raise SystemExit("nandtrack.spec: Qt's networkinformation plugin was not collected")

# Without this file a new user starts with hundreds of products to review.
if not any(name.replace("\\", "/") == "rules/decisions.json" for name, *_ in a.datas):
    raise SystemExit("nandtrack.spec: rules/decisions.json was not collected")

# Without this file no price has a country or a currency, and nothing opens.
if not any(name.replace("\\", "/") == "rules/countries.json" for name, *_ in a.datas):
    raise SystemExit("nandtrack.spec: rules/countries.json was not collected")

# Without these the ticks and arrows are missing, and nothing else would say so.
missing = ({f"art/{path.name}" for path in Path(SPECPATH, "nandtrack", "art").glob("*")}
           - {name.replace("\\", "/") for name, *_ in a.datas})
if missing:
    raise SystemExit(f"nandtrack.spec: not collected: {sorted(missing)}")
if os.name == "nt" and not any("qsvg." in name.lower() for name, *_ in a.binaries):
    raise SystemExit("nandtrack.spec: Qt's SVG picture plugin was not collected")

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="NANDTrack",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=["vcruntime140.dll", "python3*.dll", "Qt6*.dll"],
    runtime_tmpdir=None,
    console=False,              # no console window: this is a desktop app
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
    version=None,
)
