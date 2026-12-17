# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for Fanicon Archive GUI
# Build: pyinstaller fanicon_archive.spec
# Output: dist/FaniconArchive/FaniconArchive.exe

import sys
from pathlib import Path

block_cipher = None
root = Path(SPECPATH)

a = Analysis(
    [str(root / "gui_main.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[
        (str(root / "config.example.yaml"), "."),
        (str(root / "README.md"), "."),
        (str(root / "LICENSE"), "."),
        (str(root / "NOTICE"), "."),
        (str(root / "gui" / "assets"), "gui/assets"),
    ],
    hiddenimports=[
        "fanicon_archive",
        "fanicon_archive.aria2",
        "fanicon_archive.cancel",
        "fanicon_archive.client",
        "fanicon_archive.config",
        "fanicon_archive.secret_store",
        "fanicon_archive.db",
        "fanicon_archive.doctor",
        "fanicon_archive.errors",
        "fanicon_archive.exporter",
        "fanicon_archive.live",
        "fanicon_archive.lock",
        "fanicon_archive.media",
        "fanicon_archive.search",
        "fanicon_archive.sync",
        "fanicon_archive.util",
        "gui",
        "gui.app",
        "gui.archive_tab",
        "gui.brand",
        "gui.config_bridge",
        "gui.doctor_panel",
        "gui.fluent_styles",
        "gui.gallery_grid",
        "gui.icons",
        "gui.lightbox",
        "gui.live_tab",
        "gui.logging_bridge",
        "gui.main_window",
        "gui.motion",
        "gui.paths",
        "gui.prefs",
        "gui.recent_tab",
        "gui.scheduler",
        "gui.single_instance",
        "gui.styles",
        "gui.tabs_about",
        "gui.tabs_account",
        "gui.tabs_settings",
        "gui.tabs_sync",
        "gui.thumbnails",
        "gui.tray",
        "gui.widgets",
        "gui.workers",
        "yaml",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtNetwork",
        "PySide6.QtWidgets",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "numpy",
        "pandas",
        "scipy",
        "PIL",
        "test",
        "unittest",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FaniconArchive",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # GUI, no console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(root / "gui" / "assets" / "fanicon_app.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="FaniconArchive",
)
