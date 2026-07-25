"""Dark / Light stylesheets for Fanicon Archive GUI.

Important: do NOT set background on bare QWidget/QLabel — that paints
opaque black/white boxes behind every text label on Windows.
"""

from __future__ import annotations

# Shared layout tokens (not colors)
_BASE = """
* {
    font-family: "Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif;
    font-size: 13px;
}
QLabel {
    background: transparent;
    border: none;
}
QCheckBox, QRadioButton {
    background: transparent;
    spacing: 10px;
    min-height: 22px;
    padding: 2px 4px;
}
/* 纯色方框 + 勾选填充；不用 file 图标，避免 Windows 盘符把 QSS url 弄坏 */
QCheckBox::indicator, QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 2px solid __CHK_BORDER__;
    background: __CHK_BG__;
}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {
    border-color: #3d6df0;
}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {
    border: 2px solid #3d6df0;
    background: #3d6df0;
    image: url(__ICON_CHECK__);
}
QCheckBox::indicator:unchecked, QRadioButton::indicator:unchecked {
    image: none;
}
QSpinBox {
    padding-right: 28px;
}
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border;
    width: 22px;
    border-left: 1px solid __SPIN_BORDER__;
    background: __SPIN_BTN_BG__;
}
QSpinBox::up-button {
    subcontrol-position: top right;
    border-top-right-radius: 8px;
    height: 16px;
}
QSpinBox::down-button {
    subcontrol-position: bottom right;
    border-bottom-right-radius: 8px;
    height: 16px;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {
    background: __SPIN_BTN_HOVER__;
}
QSpinBox::up-arrow {
    width: 0px;
    height: 0px;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-bottom: 6px solid __SPIN_ARROW__;
}
QSpinBox::down-arrow {
    width: 0px;
    height: 0px;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid __SPIN_ARROW__;
}
QGroupBox {
    border-radius: 12px;
    margin-top: 18px;
    padding: 18px 16px 14px 16px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 8px;
    background: transparent;
}
QPushButton {
    border-radius: 8px;
    padding: 9px 16px;
    min-height: 20px;
}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    border-radius: 8px;
    padding: 8px 12px;
    min-height: 20px;
}
QTableWidget {
    border-radius: 10px;
    gridline-color: transparent;
}
QTableWidget::item {
    padding: 8px;
}
QHeaderView::section {
    border: none;
    padding: 10px 8px;
    font-weight: 600;
}
QTabWidget::pane {
    border-radius: 12px;
    top: -1px;
    padding: 4px;
}
QTabBar::tab {
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 9px 18px;
    margin-right: 4px;
}
QProgressBar {
    border-radius: 8px;
    text-align: center;
    min-height: 22px;
    max-height: 22px;
    font-size: 12px;
    font-weight: 600;
}
QProgressBar::chunk {
    border-radius: 7px;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    border-radius: 4px;
    min-height: 28px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
}
QScrollBar::handle:horizontal {
    border-radius: 4px;
}
QScrollArea {
    border: none;
    background: transparent;
}
QAbstractScrollArea {
    background: transparent;
}
QFormLayout {
    background: transparent;
}
#BrandTitle {
    font-size: 17px;
    font-weight: 700;
    letter-spacing: 0.4px;
    background: transparent;
}
#BrandSub {
    font-size: 11px;
    background: transparent;
}
#UserName {
    font-size: 14px;
    font-weight: 600;
    background: transparent;
}
#UserMeta, #StatLabel, #PageHint, #FieldHint, #PathValue {
    font-size: 12px;
    background: transparent;
}
#StatValue {
    font-size: 18px;
    font-weight: 700;
    background: transparent;
}
#PageTitle {
    font-size: 20px;
    font-weight: 700;
    background: transparent;
}
#SectionTitle {
    font-size: 15px;
    font-weight: 700;
    background: transparent;
}
#LogView {
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI", monospace;
    font-size: 12px;
    border-radius: 10px;
}
#Sidebar {
    border-right-width: 1px;
    border-right-style: solid;
}
#UserBadge, #StatCard, #HeroCard, #SettingsCard {
    border-radius: 12px;
}
#SettingsCard {
    margin-bottom: 4px;
}
QPushButton#PrimaryBtn {
    font-weight: 600;
}
QToolTip {
    padding: 6px 10px;
    border-radius: 6px;
}
"""

DARK = (
    _BASE
    + """
QMainWindow, QDialog {
    background-color: #12141a;
    color: #e8eaef;
}
QWidget#CentralRoot, QWidget#MainPane, QWidget#TabInner,
QWidget#SettingsScrollInner, QWidget#LogWrap {
    background-color: #12141a;
    color: #e8eaef;
}
QLabel { color: #e8eaef; }
#Sidebar {
    background-color: #0c0e13;
    border-right-color: #232833;
}
#BrandTitle { color: #f2f4f8; }
#BrandSub, #UserMeta, #StatLabel, #PageHint, #FieldHint { color: #8b93a7; }
#UserBadge {
    background-color: #1a1f2b;
    border: 1px solid #2a3142;
}
#UserName { color: #f0f3fa; }
#StatCard, #HeroCard, #SettingsCard {
    background-color: #161a22;
    border: 1px solid #262c3a;
}
#StatValue, #PageTitle, #SectionTitle { color: #eef1f7; }
#PathValue { color: #9eb0ff; }

QPushButton {
    background-color: #1e2430;
    color: #e8eaef;
    border: 1px solid #323a4d;
}
QPushButton:hover {
    background-color: #272e3d;
    border-color: #45506a;
}
QPushButton:pressed { background-color: #151922; }
QPushButton:disabled {
    color: #5c6478;
    background-color: #171b24;
    border-color: #252b38;
}
QPushButton#PrimaryBtn {
    background-color: #3d6df0;
    border: 1px solid #3d6df0;
    color: #ffffff;
}
QPushButton#PrimaryBtn:hover {
    background-color: #4d7af5;
    border-color: #4d7af5;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #2a3a66;
    border-color: #2a3a66;
    color: #9aa6c7;
}
QPushButton#DangerBtn {
    background-color: #3a1d24;
    border: 1px solid #7a3040;
    color: #ffb4c0;
}
QPushButton#DangerBtn:hover { background-color: #4a2430; }
QPushButton#GhostBtn {
    background-color: transparent;
    border: 1px solid #323a4d;
    color: #d0d6e4;
}
QPushButton#GhostBtn:hover { background-color: #1a1f2b; }
QPushButton#SuccessBtn {
    background-color: #1a3a2e;
    border: 1px solid #2f7a5a;
    color: #9dffd0;
}
QPushButton#SuccessBtn:hover { background-color: #214a3a; }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background-color: #0f1218;
    color: #e8eaef;
    border: 1px solid #2a3142;
    selection-background-color: #3d6df0;
}
QLineEdit:focus, QSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 1px solid #3d6df0;
}
QLineEdit:disabled, QSpinBox:disabled {
    color: #5c6478;
    background-color: #141820;
}
QCheckBox, QRadioButton { color: #d7dbe6; }
QGroupBox {
    border: 1px solid #262c3a;
    background-color: #161a22;
    color: #e8eaef;
}
QGroupBox::title { color: #aab3c7; }

QTableWidget {
    background-color: #0f1218;
    alternate-background-color: #141820;
    border: 1px solid #262c3a;
    selection-background-color: #243056;
    selection-color: #ffffff;
    color: #e8eaef;
}
QHeaderView::section {
    background-color: #171b24;
    color: #9aa3b8;
    border-bottom: 1px solid #262c3a;
    border-right: 1px solid #1e2430;
}
QTabWidget::pane {
    border: 1px solid #262c3a;
    background: #141820;
}
QTabBar::tab {
    background: #10141c;
    color: #8b93a7;
    border: 1px solid #262c3a;
}
QTabBar::tab:selected {
    background: #141820;
    color: #eef1f7;
    border-bottom: 2px solid #3d6df0;
}
QTabBar::tab:hover:!selected { color: #c5ccdb; }
QProgressBar {
    border: 1px solid #2a3142;
    background: #0f1218;
    color: #d7dbe6;
}
QProgressBar::chunk { background-color: #3d6df0; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #2a3142;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: #3a4256;
}
QStatusBar {
    background: #0c0e13;
    color: #8b93a7;
    border-top: 1px solid #232833;
}
QToolTip {
    background-color: #1e2430;
    color: #e8eaef;
    border: 1px solid #3a4256;
}
#LogView {
    background-color: #0a0c10;
    color: #c5ccdb;
    border: 1px solid #262c3a;
}
QSplitter::handle {
    background: #232833;
}
"""
)

LIGHT = (
    _BASE
    + """
QMainWindow, QDialog {
    background-color: #f4f6fa;
    color: #1a1f2b;
}
QWidget#CentralRoot, QWidget#MainPane, QWidget#TabInner,
QWidget#SettingsScrollInner, QWidget#LogWrap {
    background-color: #f4f6fa;
    color: #1a1f2b;
}
QLabel { color: #1a1f2b; }
#Sidebar {
    background-color: #ffffff;
    border-right-color: #dde3ef;
}
#BrandTitle { color: #12151c; }
#BrandSub, #UserMeta, #StatLabel, #PageHint, #FieldHint { color: #667085; }
#UserBadge {
    background-color: #f0f3f9;
    border: 1px solid #d8deea;
}
#UserName { color: #12151c; }
#StatCard, #HeroCard, #SettingsCard {
    background-color: #ffffff;
    border: 1px solid #dfe5f0;
}
#StatValue, #PageTitle, #SectionTitle { color: #12151c; }
#PathValue { color: #2f5de0; }

QPushButton {
    background-color: #ffffff;
    color: #1a1f2b;
    border: 1px solid #cfd7e6;
}
QPushButton:hover {
    background-color: #eef2fa;
    border-color: #b0bdd4;
}
QPushButton:pressed { background-color: #e4eaf6; }
QPushButton:disabled {
    color: #98a2b3;
    background-color: #f2f4f8;
    border-color: #e4e7ec;
}
QPushButton#PrimaryBtn {
    background-color: #3d6df0;
    border: 1px solid #3d6df0;
    color: #ffffff;
}
QPushButton#PrimaryBtn:hover {
    background-color: #4d7af5;
    border-color: #4d7af5;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #a8bdf8;
    border-color: #a8bdf8;
    color: #ffffff;
}
QPushButton#DangerBtn {
    background-color: #fff1f3;
    border: 1px solid #f3a4b0;
    color: #c01048;
}
QPushButton#DangerBtn:hover { background-color: #ffe4e8; }
QPushButton#GhostBtn {
    background-color: transparent;
    border: 1px solid #cfd7e6;
    color: #344054;
}
QPushButton#GhostBtn:hover { background-color: #eef2fa; }
QPushButton#SuccessBtn {
    background-color: #e8f8f0;
    border: 1px solid #6fcea0;
    color: #087443;
}
QPushButton#SuccessBtn:hover { background-color: #d8f3e6; }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background-color: #ffffff;
    color: #1a1f2b;
    border: 1px solid #cfd7e6;
    selection-background-color: #3d6df0;
    selection-color: #ffffff;
}
QLineEdit:focus, QSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 1px solid #3d6df0;
}
QLineEdit:disabled, QSpinBox:disabled {
    color: #98a2b3;
    background-color: #f2f4f8;
}
QCheckBox, QRadioButton { color: #344054; }
QGroupBox {
    border: 1px solid #dfe5f0;
    background-color: #ffffff;
    color: #1a1f2b;
}
QGroupBox::title { color: #475467; }

QTableWidget {
    background-color: #ffffff;
    alternate-background-color: #f7f9fc;
    border: 1px solid #dfe5f0;
    selection-background-color: #dce6ff;
    selection-color: #12151c;
    color: #1a1f2b;
}
QHeaderView::section {
    background-color: #f0f3f9;
    color: #475467;
    border-bottom: 1px solid #dfe5f0;
    border-right: 1px solid #e8edf6;
}
QTabWidget::pane {
    border: 1px solid #dfe5f0;
    background: #ffffff;
}
QTabBar::tab {
    background: #eef2f8;
    color: #667085;
    border: 1px solid #dfe5f0;
}
QTabBar::tab:selected {
    background: #ffffff;
    color: #12151c;
    border-bottom: 2px solid #3d6df0;
}
QTabBar::tab:hover:!selected { color: #344054; }
QProgressBar {
    border: 1px solid #cfd7e6;
    background: #eef2f8;
    color: #344054;
}
QProgressBar::chunk { background-color: #3d6df0; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #c5cddc;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: #a8b3c7;
}
QStatusBar {
    background: #ffffff;
    color: #667085;
    border-top: 1px solid #dde3ef;
}
QToolTip {
    background-color: #ffffff;
    color: #1a1f2b;
    border: 1px solid #cfd7e6;
}
#LogView {
    background-color: #0f141c;
    color: #d0d6e0;
    border: 1px solid #dfe5f0;
}
QSplitter::handle {
    background: #dde3ef;
}
"""
)

LOG_COLORS = {
    "dark": {
        "DEBUG": "#7d8699",
        "INFO": "#c5ccdb",
        "WARNING": "#f0c674",
        "ERROR": "#ff8b9a",
        "CRITICAL": "#ff5c7a",
        "default": "#c5ccdb",
    },
    "light": {
        # log view stays dark for readability
        "DEBUG": "#7d8699",
        "INFO": "#c5ccdb",
        "WARNING": "#f0c674",
        "ERROR": "#ff8b9a",
        "CRITICAL": "#ff5c7a",
        "default": "#c5ccdb",
    },
}


def _qss_file_url(path: str) -> str:
    """Windows QSS cannot parse url(H:/x.png) because of the drive colon.
    Path.as_uri() -> file:///H:/x.png works."""
    if not path:
        return ""
    try:
        from pathlib import Path

        return Path(path).resolve().as_uri()
    except Exception:
        p = str(path).replace("\\", "/")
        if len(p) >= 2 and p[1] == ":":
            return "file:///" + p
        return p


def stylesheet_for(theme: str, icons: dict[str, str] | None = None) -> str:
    theme = "light" if str(theme).lower() == "light" else "dark"
    ss = LIGHT if theme == "light" else DARK
    if theme == "light":
        spin_border, spin_bg, spin_hover = "#cfd7e6", "#f0f3f9", "#e4eaf6"
        spin_arrow = "#667085"
        chk_border, chk_bg = "#c0c9d9", "#ffffff"
    else:
        spin_border, spin_bg, spin_hover = "#2a3142", "#1a1f2b", "#272e3d"
        spin_arrow = "#9aa3b8"
        chk_border, chk_bg = "#3a4256", "#0f1218"
    icons = icons or {}
    # only checkmark image (white tick on blue); use file:/// URL
    check_url = _qss_file_url(icons.get("check", ""))
    repl = {
        "__ICON_CHECK__": check_url,
        "__SPIN_BORDER__": spin_border,
        "__SPIN_BTN_BG__": spin_bg,
        "__SPIN_BTN_HOVER__": spin_hover,
        "__SPIN_ARROW__": spin_arrow,
        "__CHK_BORDER__": chk_border,
        "__CHK_BG__": chk_bg,
    }
    for k, v in repl.items():
        ss = ss.replace(k, v)
    return ss


# backward-compatible alias
APP_STYLE = stylesheet_for("dark")

# Keep the original import surface stable while the maintained visual system
# lives in a focused, presentation-only module.
from .fluent_styles import (  # noqa: E402,F401
    APP_STYLE,
    DARK,
    LIGHT,
    LOG_COLORS,
    stylesheet_for,
)
