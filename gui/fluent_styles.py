"""Fluent-inspired visual styling for the existing Qt Widgets interface.

This module intentionally contains presentation rules only.  Widget structure,
layout geometry, signals, and application behavior remain owned by
``main_window.py``.
"""

from __future__ import annotations


_BASE = """
* {
    font-family: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI",
                 "PingFang SC", sans-serif;
    font-size: 13px;
}

QLabel {
    background: transparent;
    border: none;
}

QPushButton {
    border-radius: 6px;
    padding: 8px 15px;
    min-height: 20px;
}
QPushButton#PillBtn {
    border-radius: 14px;
    padding: 4px 12px;
    min-height: 18px;
    font-size: 12px;
}
QPushButton:focus {
    border-color: __ACCENT__;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox,
QPlainTextEdit, QTextEdit {
    border-radius: 5px;
    padding: 8px 12px;
    min-height: 20px;
}

QCheckBox, QRadioButton {
    background: transparent;
    spacing: 8px;
    min-height: 22px;
    padding: 2px 4px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 3px;
    border: 1px solid __CHK_BORDER__;
    background: __CHK_BG__;
}
QCheckBox::indicator:hover {
    border-color: __ACCENT__;
    background: __CHK_HOVER__;
}
QCheckBox::indicator:checked {
    border: 1px solid __ACCENT__;
    background: __ACCENT__;
    image: url(__ICON_CHECK__);
}
QCheckBox::indicator:disabled {
    border-color: __DISABLED_BORDER__;
    background: __DISABLED_BG__;
}
QCheckBox::indicator:unchecked {
    image: none;
}

QRadioButton::indicator {
    width: 14px;
    height: 14px;
    border-radius: 8px;
    border: 1px solid __CHK_BORDER__;
    background: __CHK_BG__;
    image: none;
}
QRadioButton::indicator:hover {
    border-color: __ACCENT__;
    background: __CHK_HOVER__;
}
QRadioButton::indicator:checked {
    border: 4px solid __ACCENT__;
    background: __CHK_BG__;
    image: none;
}
QRadioButton::indicator:disabled {
    border-color: __DISABLED_BORDER__;
    background: __DISABLED_BG__;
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
    border-top-right-radius: 5px;
    height: 16px;
}
QSpinBox::down-button {
    subcontrol-position: bottom right;
    border-bottom-right-radius: 5px;
    height: 16px;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {
    background: __SPIN_BTN_HOVER__;
}
QSpinBox::up-arrow {
    width: 0;
    height: 0;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-bottom: 5px solid __SPIN_ARROW__;
}
QSpinBox::down-arrow {
    width: 0;
    height: 0;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid __SPIN_ARROW__;
}

QComboBox {
    padding-right: 30px;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 28px;
    border: none;
}
QComboBox::down-arrow {
    width: 0;
    height: 0;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid __SPIN_ARROW__;
}

QGroupBox {
    border-radius: 8px;
    margin-top: 18px;
    padding: 18px 16px 14px 16px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 8px;
    background: transparent;
}

QTableWidget {
    border-radius: 7px;
    gridline-color: transparent;
    outline: none;
}
QTableWidget::item {
    padding: 8px;
    border: none;
}
QHeaderView::section {
    border: none;
    padding: 10px 8px;
    font-weight: 600;
}

QTabWidget::pane {
    border-radius: 8px;
    top: -1px;
    padding: 4px;
}
QTabBar::tab {
    background: transparent;
    border: none;
    border-bottom: 3px solid transparent;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 9px 18px;
    margin-right: 4px;
}
QTabBar::tab:selected {
    font-weight: 600;
}
QSplitter::handle:horizontal {
    width: 6px;
    margin: 24px 1px;
    border-radius: 3px;
    background: transparent;
}
QMenu {
    border-radius: 8px;
    padding: 4px;
}
QMenu::item {
    padding: 6px 20px 6px 14px;
    border-radius: 4px;
}

QProgressBar {
    border-radius: 4px;
    text-align: center;
    min-height: 22px;
    max-height: 22px;
    font-size: 12px;
    font-weight: 600;
}
QProgressBar::chunk {
    border-radius: 3px;
}

QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    border-radius: 3px;
    min-height: 28px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    border-radius: 3px;
    min-width: 28px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}

QScrollArea, QAbstractScrollArea {
    border: none;
    background: transparent;
}
QScrollArea > QWidget#qt_scrollarea_viewport {
    background: transparent;
}
QFormLayout {
    background: transparent;
}

#BrandTitle {
    font-size: 15px;
    font-weight: 700;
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
    font-size: 14px;
    font-weight: 600;
    background: transparent;
}
#PageTitle {
    font-size: 20px;
    font-weight: 600;
    background: transparent;
}
#SectionTitle {
    font-size: 15px;
    font-weight: 600;
    background: transparent;
}
#MetaTitle {
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}
#PreviewStage {
    border-radius: 8px;
    padding: 6px;
}
#ToolSep {
    max-width: 1px;
    min-width: 1px;
    margin: 4px 2px;
}
#LogView {
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI", monospace;
    font-size: 12px;
    border-radius: 7px;
}
#Sidebar {
    border-right-width: 1px;
    border-right-style: solid;
}
#UserBadge, #StatCard, #HeroCard, #SettingsCard {
    border-radius: 8px;
}
#SettingsCard {
    margin-bottom: 4px;
}
QPushButton#PrimaryBtn {
    font-weight: 600;
}
QToolTip {
    padding: 6px 10px;
    border-radius: 4px;
}
"""


DARK = (
    _BASE
    + """
QMainWindow, QDialog {
    background-color: #202020;
    color: #f5f5f5;
}
QWidget#CentralRoot, QWidget#MainPane, QWidget#TabInner,
QWidget#SettingsScrollInner, QWidget#LogWrap {
    background-color: #202020;
    color: #f5f5f5;
}
QLabel {
    color: #f5f5f5;
}
#Sidebar {
    background-color: #1c1c1c;
    border-right-color: #383838;
}
#BrandTitle {
    color: #ffffff;
}
#BrandSub, #UserMeta, #StatLabel, #PageHint, #FieldHint {
    color: #b8b8b8;
}
#UserBadge {
    background-color: #272a31;
    border: 1px solid #393e48;
    border-left: 3px solid #479ef5;
}
#UserName {
    color: #ffffff;
}
#StatCard, #HeroCard, #SettingsCard {
    background-color: #26282e;
    border: 1px solid #383c45;
}
#StatValue, #PageTitle, #SectionTitle, #MetaTitle {
    color: #ffffff;
}
#PreviewStage {
    background-color: #16181e;
    border: 1px solid #313540;
    color: #8f96a3;
}
#ToolSep {
    background-color: #3d414b;
}
QSplitter::handle:horizontal:hover {
    background-color: #479ef5;
}
QMenu {
    background-color: #2b2e36;
    border: 1px solid #434854;
    color: #f5f5f5;
}
QMenu::item:selected {
    background-color: #324f6b;
    color: #ffffff;
}
QMenu::item:disabled {
    color: #6e737f;
}
#PathValue {
    color: #75b6ff;
}

QPushButton {
    background-color: #323232;
    color: #f5f5f5;
    border: 1px solid #4a4a4a;
}
QPushButton:hover {
    background-color: #3b3b3b;
    border-color: #5a5a5a;
}
QPushButton:pressed {
    background-color: #292929;
    border-color: #424242;
}
QPushButton:disabled {
    color: #777777;
    background-color: #292929;
    border-color: #353535;
}
QPushButton#PrimaryBtn {
    background-color: #479ef5;
    border: 1px solid #479ef5;
    color: #071b2b;
}
QPushButton#PrimaryBtn:hover {
    background-color: #62abf5;
    border-color: #62abf5;
}
QPushButton#PrimaryBtn:pressed {
    background-color: #3588d4;
    border-color: #3588d4;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #294866;
    border-color: #294866;
    color: #7c91a3;
}
QPushButton#DangerBtn {
    background-color: transparent;
    border: 1px solid #8c4a42;
    color: #ff9f94;
}
QPushButton#DangerBtn:hover {
    background-color: #442724;
    border-color: #a9584e;
}
QPushButton#DangerBtn:pressed {
    background-color: #351f1d;
}
QPushButton#GhostBtn {
    background-color: transparent;
    border: 1px solid #484848;
    color: #e0e0e0;
}
QPushButton#GhostBtn:hover {
    background-color: #303030;
    border-color: #5a5a5a;
}
QPushButton#GhostBtn:pressed {
    background-color: #282828;
}
QPushButton#GhostBtn:checked {
    background-color: #1f3b5c;
    border-color: #479ef5;
    color: #ffffff;
}
QPushButton#GhostBtn:checked:hover {
    background-color: #27486f;
    border-color: #62abf5;
}
QPushButton#PillBtn {
    background-color: transparent;
    border: 1px solid #444852;
    color: #d6dae2;
}
QPushButton#PillBtn:hover {
    background-color: #313540;
    border-color: #585e6b;
    color: #ffffff;
}
QPushButton#PillBtn:checked {
    background-color: #1e3b5c;
    border-color: #479ef5;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#PillBtn:checked:hover {
    background-color: #274a72;
    border-color: #62abf5;
}
QPushButton#SuccessBtn {
    background-color: #173a24;
    border: 1px solid #287a42;
    color: #8de5a8;
}
QPushButton#SuccessBtn:hover {
    background-color: #1d472c;
    border-color: #369654;
}
QPushButton#SuccessBtn:pressed {
    background-color: #14331f;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox,
QPlainTextEdit, QTextEdit {
    background-color: #292929;
    color: #f5f5f5;
    border: 1px solid #4a4a4a;
    selection-background-color: #479ef5;
    selection-color: #071b2b;
}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover,
QComboBox:hover, QPlainTextEdit:hover, QTextEdit:hover {
    border-color: #5c5c5c;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 1px solid #479ef5;
}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QComboBox:disabled, QPlainTextEdit:disabled, QTextEdit:disabled {
    color: #777777;
    background-color: #242424;
    border-color: #353535;
}
QComboBox QAbstractItemView {
    background-color: #2b2b2b;
    color: #f5f5f5;
    border: 1px solid #4a4a4a;
    selection-background-color: #3d3d3d;
    selection-color: #ffffff;
    outline: none;
}
QCheckBox, QRadioButton {
    color: #e6e6e6;
}

QGroupBox {
    border: 1px solid #3d3d3d;
    background-color: #292929;
    color: #f5f5f5;
}
QGroupBox::title {
    color: #c7c7c7;
}

QTableWidget {
    background-color: #242424;
    alternate-background-color: #292929;
    border: 1px solid #3d3d3d;
    selection-background-color: #324f6b;
    selection-color: #ffffff;
    color: #f5f5f5;
}
QTableWidget::item:hover {
    background-color: #303030;
}
QListWidget {
    background-color: #242424;
    border: 1px solid #3d3d3d;
    border-radius: 6px;
    color: #f5f5f5;
    outline: none;
}
QListWidget::item {
    border-radius: 6px;
    padding: 6px;
    color: #f5f5f5;
}
QListWidget::item:hover {
    background-color: #303030;
}
QListWidget::item:selected {
    background-color: #324f6b;
    color: #ffffff;
}
QHeaderView::section {
    background-color: #2d2d2d;
    color: #c7c7c7;
    border-bottom: 1px solid #414141;
    border-right: 1px solid #383838;
}
QTableCornerButton::section {
    background-color: #2d2d2d;
    border: none;
    border-right: 1px solid #383838;
    border-bottom: 1px solid #414141;
}

QTabWidget::pane {
    border: 1px solid #3d3d3d;
    background: #242424;
}
QTabBar::tab {
    color: #b8b8b8;
}
QTabBar::tab:hover:!selected {
    background: #2b2b2b;
    color: #ffffff;
}
QTabBar::tab:selected {
    color: #ffffff;
    border-bottom: 2px solid #479ef5;
}
QTabBar::tab:disabled {
    color: #666666;
}

QProgressBar {
    border: 1px solid #444444;
    background: #292929;
    color: #e6e6e6;
}
QProgressBar::chunk {
    background-color: #479ef5;
}

QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #5a5a5a;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: #707070;
}

QStatusBar {
    background: #1c1c1c;
    color: #b8b8b8;
    border-top: 1px solid #383838;
}
QStatusBar::item {
    border: none;
}
QToolTip {
    background-color: #323232;
    color: #ffffff;
    border: 1px solid #525252;
}
#LogView {
    background-color: #181818;
    color: #d6d6d6;
    border: 1px solid #3d3d3d;
}
QSplitter::handle {
    background: #383838;
}
QMenu {
    background-color: #2b2b2b;
    color: #f5f5f5;
    border: 1px solid #4a4a4a;
    padding: 4px;
}
QMenu::item {
    border-radius: 4px;
    padding: 7px 24px 7px 10px;
}
QMenu::item:selected {
    background-color: #3a3a3a;
}
"""
)


LIGHT = (
    _BASE
    + """
QMainWindow, QDialog {
    background-color: #f3f3f3;
    color: #1a1a1a;
}
QWidget#CentralRoot, QWidget#MainPane, QWidget#TabInner,
QWidget#SettingsScrollInner, QWidget#LogWrap {
    background-color: #f3f3f3;
    color: #1a1a1a;
}
QLabel {
    color: #1a1a1a;
}
#Sidebar {
    background-color: #fafafa;
    border-right-color: #e2e2e2;
}
#BrandTitle {
    color: #111111;
}
#BrandSub, #UserMeta, #StatLabel, #PageHint, #FieldHint {
    color: #616161;
}
#UserBadge {
    background-color: #fbfcfe;
    border: 1px solid #dfe4ec;
    border-left: 3px solid #0f6cbd;
}
#UserName {
    color: #111111;
}
#StatCard, #HeroCard, #SettingsCard {
    background-color: #ffffff;
    border: 1px solid #e1e5ec;
}
#StatValue, #PageTitle, #SectionTitle, #MetaTitle {
    color: #111111;
}
#PreviewStage {
    background-color: #f2f5fa;
    border: 1px solid #dce3ee;
    color: #6e7685;
}
#ToolSep {
    background-color: #d8dee8;
}
QSplitter::handle:horizontal:hover {
    background-color: #0f6cbd;
}
QMenu {
    background-color: #ffffff;
    border: 1px solid #d5dbe4;
    color: #1a1a1a;
}
QMenu::item:selected {
    background-color: #e8f3fc;
    color: #0f6cbd;
}
QMenu::item:disabled {
    color: #a0a6b0;
}
#PathValue {
    color: #0f6cbd;
}

QPushButton {
    background-color: #ffffff;
    color: #1a1a1a;
    border: 1px solid #d1d1d1;
}
QPushButton:hover {
    background-color: #f6f6f6;
    border-color: #c4c4c4;
}
QPushButton:pressed {
    background-color: #ededed;
    border-color: #bdbdbd;
}
QPushButton:disabled {
    color: #a0a0a0;
    background-color: #f5f5f5;
    border-color: #e5e5e5;
}
QPushButton#PrimaryBtn {
    background-color: #0f6cbd;
    border: 1px solid #0f6cbd;
    color: #ffffff;
}
QPushButton#PrimaryBtn:hover {
    background-color: #115ea3;
    border-color: #115ea3;
}
QPushButton#PrimaryBtn:pressed {
    background-color: #0c3b5e;
    border-color: #0c3b5e;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #c7d9ea;
    border-color: #c7d9ea;
    color: #ffffff;
}
QPushButton#DangerBtn {
    background-color: transparent;
    border: 1px solid #d48a82;
    color: #b42318;
}
QPushButton#DangerBtn:hover {
    background-color: #fdf0ef;
    border-color: #c96b61;
}
QPushButton#DangerBtn:pressed {
    background-color: #f8dfdc;
}
QPushButton#GhostBtn {
    background-color: transparent;
    border: 1px solid #d1d1d1;
    color: #323232;
}
QPushButton#GhostBtn:hover {
    background-color: #eeeeee;
    border-color: #c4c4c4;
}
QPushButton#GhostBtn:pressed {
    background-color: #e5e5e5;
}
QPushButton#GhostBtn:checked {
    background-color: #e8f3fc;
    border-color: #0f6cbd;
    color: #0f6cbd;
}
QPushButton#GhostBtn:checked:hover {
    background-color: #d6eaf9;
    border-color: #115ea3;
}
QPushButton#PillBtn {
    background-color: transparent;
    border: 1px solid #d1d6df;
    color: #363c48;
}
QPushButton#PillBtn:hover {
    background-color: #eef2f7;
    border-color: #bdc4d0;
    color: #111111;
}
QPushButton#PillBtn:checked {
    background-color: #e8f3fc;
    border-color: #0f6cbd;
    color: #0f6cbd;
    font-weight: 600;
}
QPushButton#PillBtn:checked:hover {
    background-color: #d6eaf9;
    border-color: #115ea3;
}
QPushButton#SuccessBtn {
    background-color: #edf7ed;
    border: 1px solid #79b879;
    color: #0e6b0e;
}
QPushButton#SuccessBtn:hover {
    background-color: #e0f0e0;
    border-color: #5da35d;
}
QPushButton#SuccessBtn:pressed {
    background-color: #d4e8d4;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox,
QPlainTextEdit, QTextEdit {
    background-color: #ffffff;
    color: #1a1a1a;
    border: 1px solid #d1d1d1;
    selection-background-color: #0f6cbd;
    selection-color: #ffffff;
}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover,
QComboBox:hover, QPlainTextEdit:hover, QTextEdit:hover {
    border-color: #bdbdbd;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 1px solid #0f6cbd;
}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QComboBox:disabled, QPlainTextEdit:disabled, QTextEdit:disabled {
    color: #9a9a9a;
    background-color: #f5f5f5;
    border-color: #e3e3e3;
}
QComboBox QAbstractItemView {
    background-color: #ffffff;
    color: #1a1a1a;
    border: 1px solid #d1d1d1;
    selection-background-color: #e8f3fc;
    selection-color: #111111;
    outline: none;
}
QCheckBox, QRadioButton {
    color: #323232;
}

QGroupBox {
    border: 1px solid #e1e1e1;
    background-color: #fbfbfb;
    color: #1a1a1a;
}
QGroupBox::title {
    color: #4f4f4f;
}

QTableWidget {
    background-color: #ffffff;
    alternate-background-color: #fafafa;
    border: 1px solid #e1e1e1;
    selection-background-color: #e8f3fc;
    selection-color: #111111;
    color: #1a1a1a;
}
QTableWidget::item:hover {
    background-color: #f5f5f5;
}
QListWidget {
    background-color: #ffffff;
    border: 1px solid #e1e1e1;
    border-radius: 6px;
    color: #1a1a1a;
    outline: none;
}
QListWidget::item {
    border-radius: 6px;
    padding: 6px;
    color: #1a1a1a;
}
QListWidget::item:hover {
    background-color: #f5f5f5;
}
QListWidget::item:selected {
    background-color: #e8f3fc;
    color: #111111;
}
QHeaderView::section {
    background-color: #f5f5f5;
    color: #4f4f4f;
    border-bottom: 1px solid #dedede;
    border-right: 1px solid #e8e8e8;
}
QTableCornerButton::section {
    background-color: #f5f5f5;
    border: none;
    border-right: 1px solid #e8e8e8;
    border-bottom: 1px solid #dedede;
}

QTabWidget::pane {
    border: 1px solid #e1e1e1;
    background: #fbfbfb;
}
QTabBar::tab {
    color: #616161;
}
QTabBar::tab:hover:!selected {
    background: #eeeeee;
    color: #1a1a1a;
}
QTabBar::tab:selected {
    color: #111111;
    border-bottom: 2px solid #0f6cbd;
}
QTabBar::tab:disabled {
    color: #a0a0a0;
}

QProgressBar {
    border: 1px solid #d1d1d1;
    background: #eeeeee;
    color: #323232;
}
QProgressBar::chunk {
    background-color: #0f6cbd;
}

QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #b8b8b8;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: #929292;
}

QStatusBar {
    background: #fafafa;
    color: #616161;
    border-top: 1px solid #e2e2e2;
}
QStatusBar::item {
    border: none;
}
QToolTip {
    background-color: #ffffff;
    color: #1a1a1a;
    border: 1px solid #c8c8c8;
}
#LogView {
    background-color: #1e1e1e;
    color: #d6d6d6;
    border: 1px solid #d9d9d9;
}
QSplitter::handle {
    background: #e2e2e2;
}
QMenu {
    background-color: #ffffff;
    color: #1a1a1a;
    border: 1px solid #d1d1d1;
    padding: 4px;
}
QMenu::item {
    border-radius: 4px;
    padding: 7px 24px 7px 10px;
}
QMenu::item:selected {
    background-color: #eeeeee;
}
"""
)


LOG_COLORS = {
    "dark": {
        "DEBUG": "#8a8a8a",
        "INFO": "#d6d6d6",
        "WARNING": "#f2cc60",
        "ERROR": "#ff9f94",
        "CRITICAL": "#ff7b72",
        "default": "#d6d6d6",
    },
    "light": {
        # The log surface intentionally stays dark in both themes.
        "DEBUG": "#8a8a8a",
        "INFO": "#d6d6d6",
        "WARNING": "#f2cc60",
        "ERROR": "#ff9f94",
        "CRITICAL": "#ff7b72",
        "default": "#d6d6d6",
    },
}


def _qss_file_url(path: str) -> str:
    """Return a URL that Qt's QSS parser can actually load.

    On Windows ``Path.as_uri()`` produces ``file:///C:/x.png``. Qt re-parses
    that into a backslash form it cannot open and only logs
    ``Could not create pixmap from file:...`` -- the image silently never
    draws (this is why the checkbox tick was missing). A plain forward-slash
    path such as ``C:/x.png`` loads fine, including when the directory name
    has spaces or parentheses. POSIX keeps the canonical ``file://`` form.
    """
    if not path:
        return ""
    from pathlib import Path

    try:
        p = Path(path).resolve()
    except Exception:
        return str(path).replace("\\", "/")
    posix = p.as_posix()
    if len(posix) >= 2 and posix[1] == ":":
        return posix
    return p.as_uri()


def stylesheet_for(
    theme: str, icons: dict[str, str] | None = None
) -> str:
    """Build the visual stylesheet for the requested light or dark theme."""
    theme = "light" if str(theme).lower() == "light" else "dark"
    stylesheet = LIGHT if theme == "light" else DARK

    if theme == "light":
        palette = {
            "__ACCENT__": "#0f6cbd",
            "__CHK_BORDER__": "#7a7a7a",
            "__CHK_BG__": "#ffffff",
            "__CHK_HOVER__": "#f0f6fb",
            "__DISABLED_BORDER__": "#c8c8c8",
            "__DISABLED_BG__": "#f3f3f3",
            "__SPIN_BORDER__": "#d1d1d1",
            "__SPIN_BTN_BG__": "#f7f7f7",
            "__SPIN_BTN_HOVER__": "#ededed",
            "__SPIN_ARROW__": "#616161",
        }
    else:
        palette = {
            "__ACCENT__": "#479ef5",
            "__CHK_BORDER__": "#9a9a9a",
            "__CHK_BG__": "#292929",
            "__CHK_HOVER__": "#333333",
            "__DISABLED_BORDER__": "#555555",
            "__DISABLED_BG__": "#242424",
            "__SPIN_BORDER__": "#4a4a4a",
            "__SPIN_BTN_BG__": "#303030",
            "__SPIN_BTN_HOVER__": "#3b3b3b",
            "__SPIN_ARROW__": "#b8b8b8",
        }

    icons = icons or {}
    palette["__ICON_CHECK__"] = _qss_file_url(icons.get("check", ""))
    for token, value in palette.items():
        stylesheet = stylesheet.replace(token, value)
    return stylesheet


APP_STYLE = stylesheet_for("dark")
