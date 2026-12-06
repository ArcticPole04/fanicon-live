from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from .icons import ensure_theme_icons
from .main_window import MainWindow
from .paths import app_root
from .prefs import load_prefs
from .styles import stylesheet_for
from .tray import make_app_icon


def run() -> int:
    # HiDPI
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("Fanicon Archive")
    app.setOrganizationName("FaniconArchive")
    app.setWindowIcon(make_app_icon("idle"))
    app.setStyle("Fusion")

    root = app_root()
    theme = str(load_prefs(root).get("theme") or "dark")
    icons = ensure_theme_icons(root / ".gui_icons", theme=theme)
    app.setStyleSheet(stylesheet_for(theme, icons))

    win = MainWindow()
    app.commitDataRequest.connect(win.on_session_commit_data)
    win.show()
    return app.exec()
