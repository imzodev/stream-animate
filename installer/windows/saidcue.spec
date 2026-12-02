# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Windows build of Saidcue.

Run from the repo root with:
    pyinstaller installer/windows/saidcue.spec --noconfirm

Produces a onedir build at dist/Saidcue/Saidcue.exe. The Inno Setup
script (saidcue.iss, next to this file) packages that folder into an
installer.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve().parents[1]  # installer/windows/ -> repo root

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[
        (str(ROOT / "assets" / "icon.ico"), "assets"),
        (str(ROOT / "assets" / "icon.png"), "assets"),
        (str(ROOT / "config" / "schema.json"), "config"),
        (str(ROOT / "config" / "shortcuts.sample.json"), "config"),
        # GPL v3 notices for the bundled speech components (espeak-ng, phonemizer).
        (str(ROOT / "licenses"), "licenses"),
        (str(ROOT / "LICENSE"), "."),
    ]
    # Silero VAD model files (faster_whisper/assets/*.onnx). Without them
    # speech detection can't load and Whisper's VAD filter fails.
    + collect_data_files("faster_whisper")
    # Voice assistant TTS: kokoro-onnx config, espeak-ng (DLL + language data).
    + collect_data_files("kokoro_onnx")
    + collect_data_files("espeakng_loader"),
    hiddenimports=[
        "uiautomation",
        "pycaw",
        "pycaw.pycaw",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Saidcue",
    debug=False,
    strip=False,
    upx=False,
    console=False,  # verified working with console=True first; see git history
    icon=str(ROOT / "assets" / "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Saidcue",
)
