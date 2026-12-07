"""Media Gallery visual design system (Cinema Darkroom & Daylight Paper) for Qt Widgets.

Aligned with DESIGN.md and Stitch Variant B (Cinema Darkroom) + Variant 3 (Daylight Paper).
Presentation tokens and QSS rules only; widget behavior stays in main_window.py & tabs.
"""

from __future__ import annotations

TOKENS: dict[str, dict[str, str]] = {
    "dark": {
        # Surfaces (never pure #000000)
        "canvas": "#0F1115",
        "rail": "#13161C",
        "stage": "#151920",
        "card": "#1A1F28",
        "tile": "#13171F",
        "hover": "#232936",
        "pressed": "#181D26",
        "input_bg": "#151922",
        "disabled_bg": "#151820",
        "preview_bg": "#0B0D11",
        "log_bg": "#0C0E12",
        "log_head_bg": "#12151B",
        # Borders
        "border": "#262C38",
        "border_hover": "#384154",
        "border_subtle": "#1E232E",
        "disabled_border": "#1F242E",
        # Typography
        "ink": "#F1F3F6",
        "ink_muted": "#949EAF",
        "ink_dim": "#636D80",
        "ink_on_accent": "#FFFFFF",
        # Single calibrated accent (Muted Cobalt Mist)
        "accent": "#5B8DEF",
        "accent_hover": "#6F9CF3",
        "accent_pressed": "#4A7DE0",
        "accent_disabled_bg": "#223250",
        "accent_disabled_fg": "#7C93B8",
        "accent_soft": "#1B2A44",
        "accent_soft_hover": "#233658",
        "accent_border": "#36568F",
        # Semantic
        "success": "#49B675",
        "success_bg": "#13291F",
        "success_bg_hover": "#193629",
        "success_bg_pressed": "#102219",
        "success_border": "#24573D",
        "danger": "#E56B6F",
        "danger_bg": "#2B181C",
        "danger_bg_hover": "#381E23",
        "danger_bg_pressed": "#241417",
        "danger_border": "#6F3238",
        "warning": "#E0A44B",
        "warning_bg": "#2A2215",
        # Controls
        "chk_border": "#525C70",
        "chk_bg": "#151922",
        "chk_hover": "#1E2430",
        "spin_btn_bg": "#1C212B",
        "spin_btn_hover": "#262D3B",
        "spin_arrow": "#949EAF",
        "scroll_thumb": "#2F3747",
        "scroll_thumb_hover": "#465166",
        "table_alt": "#141820",
        "table_header_bg": "#181C24",
        "tooltip_bg": "#202632",
        "path_link": "#7CA6F7",
        "seg_active_bg": "#1C2B45",
        "seg_active_fg": "#82ACFA",
        "seg_active_border": "#34538A",
    },
    "light": {
        # Surfaces (Daylight Gallery Paper)
        "canvas": "#F6F7F9",
        "rail": "#EFEFF3",
        "stage": "#F6F7F9",
        "card": "#FFFFFF",
        "tile": "#F5F7FA",
        "hover": "#E8ECF2",
        "pressed": "#DDE3EC",
        "input_bg": "#FFFFFF",
        "disabled_bg": "#F1F3F6",
        "preview_bg": "#ECEFF5",
        "log_bg": "#0F1116",
        "log_head_bg": "#161920",
        # Borders
        "border": "#E1E5ED",
        "border_hover": "#C3CBD9",
        "border_subtle": "#E8EBF1",
        "disabled_border": "#E5E8EE",
        # Typography
        "ink": "#181A1F",
        "ink_muted": "#5C6575",
        "ink_dim": "#8E97A8",
        "ink_on_accent": "#FFFFFF",
        # Single calibrated accent (Editorial Cobalt)
        "accent": "#2F66D0",
        "accent_hover": "#2555B3",
        "accent_pressed": "#1D4491",
        "accent_disabled_bg": "#B8CCEE",
        "accent_disabled_fg": "#FFFFFF",
        "accent_soft": "#EBF2FD",
        "accent_soft_hover": "#DCE9FB",
        "accent_border": "#A4C2F2",
        # Semantic
        "success": "#23854E",
        "success_bg": "#E9F7EF",
        "success_bg_hover": "#DBF1E4",
        "success_bg_pressed": "#CCE9D8",
        "success_border": "#96D2AE",
        "danger": "#C84349",
        "danger_bg": "#FDECEC",
        "danger_bg_hover": "#FADADA",
        "danger_bg_pressed": "#F6C9C9",
        "danger_border": "#E3A3A7",
        "warning": "#B87A14",
        "warning_bg": "#FDF5E6",
        # Controls
        "chk_border": "#8E97A8",
        "chk_bg": "#FFFFFF",
        "chk_hover": "#EDF3FC",
        "spin_btn_bg": "#F4F6F9",
        "spin_btn_hover": "#E8ECF2",
        "spin_arrow": "#5C6575",
        "scroll_thumb": "#C4CBD8",
        "scroll_thumb_hover": "#9CA6B8",
        "table_alt": "#F8F9FB",
        "table_header_bg": "#F2F4F8",
        "tooltip_bg": "#FFFFFF",
        "path_link": "#2F66D0",
        "seg_active_bg": "#FFFFFF",
        "seg_active_fg": "#2F66D0",
        "seg_active_border": "#D1DCF0",
    },
}


def tokens_for(theme: str) -> dict[str, str]:
    """Return a copy of the design tokens for ``'dark'`` or ``'light'``."""
    key = "light" if str(theme).lower() == "light" else "dark"
    return dict(TOKENS[key])


_QSS_TEMPLATE = """
* {
    font-family: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI",
                 "PingFang SC", sans-serif;
    font-size: 13px;
}

QMainWindow, QDialog {
    background-color: {canvas};
    color: {ink};
}
QWidget#CentralRoot, QWidget#MainPane, QWidget#TabInner,
QWidget#SettingsScrollInner {
    background-color: {canvas};
    color: {ink};
}

QLabel {
    background: transparent;
    border: none;
    color: {ink};
}

/* ---------------- Sidebar (Left Control Rail) ---------------- */
#Sidebar {
    background-color: {rail};
    border-right: 1px solid {border_subtle};
}
#BrandTitle {
    font-size: 15px;
    font-weight: 700;
    color: {ink};
}
#BrandSub {
    font-size: 11px;
    color: {ink_muted};
}
#UserBadge {
    background-color: {card};
    border: 1px solid {border};
    border-radius: 10px;
}
#UserName {
    font-size: 13px;
    font-weight: 600;
    color: {ink};
}
#SessionPill {
    font-size: 11px;
    font-weight: 600;
    color: {success};
    background-color: {success_bg};
    border: 1px solid {success_border};
    border-radius: 9px;
    padding: 2px 7px;
}
#SessionPill[state="warn"] {
    color: {warning};
    background-color: {warning_bg};
    border-color: {border};
}
#SessionPill[state="err"] {
    color: {danger};
    background-color: {danger_bg};
    border-color: {danger_border};
}
#UserMeta, #StatLabel, #PageHint, #FieldHint {
    font-size: 12px;
    color: {ink_muted};
}
#StatHeader {
    font-size: 12px;
    font-weight: 600;
    color: {ink_muted};
}
#StatTile {
    background-color: {tile};
    border: 1px solid {border_subtle};
    border-radius: 6px;
}
#StatValue {
    font-family: "Cascadia Mono", "Consolas", "Segoe UI Variable Text", monospace;
    font-size: 12px;
    font-weight: 600;
    color: {ink};
}
#StatValue[tone="ok"] {
    color: {success};
}
#StatValue[tone="warn"] {
    color: {warning};
}
#StatValue[tone="err"] {
    color: {danger};
}
#StatDivider {
    background-color: {border_subtle};
    max-height: 1px;
    min-height: 1px;
}
#SidebarDivider {
    background-color: {border_subtle};
    max-height: 1px;
    min-height: 1px;
}
#PathValue {
    font-size: 12px;
    color: {path_link};
}
#PageTitle {
    font-size: 19px;
    font-weight: 700;
    color: {ink};
}
#SectionTitle {
    font-size: 14px;
    font-weight: 600;
    color: {ink};
}
#MetaTitle {
    font-size: 13px;
    font-weight: 600;
    color: {ink};
}
#MetaBadge {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px;
    font-weight: 600;
    color: {seg_active_fg};
    background-color: {accent_soft};
    border: 1px solid {accent_border};
    border-radius: 5px;
    padding: 2px 8px;
}
#StatusPill {
    font-size: 12px;
    font-weight: 500;
    color: {success};
    background-color: {success_bg};
    border: 1px solid {success_border};
    border-radius: 12px;
    padding: 3px 10px;
}
#StatusPill[busy="true"] {
    color: {accent};
    background-color: {accent_soft};
    border-color: {accent_border};
}

/* ---------------- Cards, Toolbar & Inspector ---------------- */
#StatCard, #HeroCard, #SettingsCard {
    background-color: {card};
    border: 1px solid {border};
    border-radius: 10px;
}
#SettingsCard {
    margin-bottom: 4px;
}
#GalleryToolbar {
    background-color: transparent;
    border: none;
    border-bottom: 1px solid {border_subtle};
}
#InspectorPane {
    background-color: {rail};
    border-left: 1px solid {border_subtle};
}
#MetaCard {
    background-color: {card};
    border: 1px solid {border_subtle};
    border-radius: 10px;
}
#MetaKey {
    font-size: 12px;
    color: {ink_muted};
}
#MetaVal {
    font-size: 12px;
    font-weight: 500;
    color: {ink};
}
#MetaValMono {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
    color: {ink};
}
#MetaValStatus[tone="ok"] {
    font-size: 12px;
    font-weight: 600;
    color: {success};
}
#MetaValStatus[tone="err"] {
    font-size: 12px;
    font-weight: 600;
    color: {danger};
}
#MetaValStatus[tone="warn"] {
    font-size: 12px;
    font-weight: 600;
    color: {warning};
}
#PreviewStage {
    background-color: {preview_bg};
    border: 1px solid {border_subtle};
    border-radius: 10px;
    padding: 0px;
    color: {ink_dim};
}
#ToolSep {
    background-color: {border};
    max-width: 1px;
    min-width: 1px;
    margin: 4px 3px;
}

/* ---------------- Segmented Control Track ---------------- */
#SegGroup {
    background-color: {rail};
    border: 1px solid {border};
    border-radius: 8px;
}
#SegGroup QPushButton#PillBtn {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px 10px;
    min-height: 18px;
    font-size: 12px;
    color: {ink_muted};
}
#SegGroup QPushButton#PillBtn:hover {
    background-color: {hover};
    color: {ink};
}
#SegGroup QPushButton#PillBtn:checked {
    background-color: {seg_active_bg};
    border: 1px solid {seg_active_border};
    color: {seg_active_fg};
    font-weight: 600;
}

/* ---------------- Buttons ---------------- */
QPushButton {
    background-color: {card};
    color: {ink};
    border: 1px solid {border};
    border-radius: 8px;
    padding: 7px 14px;
    min-height: 20px;
}
QPushButton:hover {
    background-color: {hover};
    border-color: {border_hover};
}
QPushButton:pressed {
    background-color: {pressed};
    border-color: {border};
}
QPushButton:focus {
    border-color: {accent};
}
QPushButton:disabled {
    color: {ink_dim};
    background-color: {disabled_bg};
    border-color: {disabled_border};
}

QPushButton#PrimaryBtn {
    background-color: {accent};
    border: 1px solid {accent};
    color: {ink_on_accent};
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background-color: {accent_hover};
    border-color: {accent_hover};
}
QPushButton#PrimaryBtn:pressed {
    background-color: {accent_pressed};
    border-color: {accent_pressed};
}
QPushButton#PrimaryBtn:disabled {
    background-color: {accent_disabled_bg};
    border-color: {accent_disabled_bg};
    color: {accent_disabled_fg};
}

QPushButton#SuccessBtn {
    background-color: {success_bg};
    border: 1px solid {success_border};
    color: {success};
    font-weight: 600;
}
QPushButton#SuccessBtn:hover {
    background-color: {success_bg_hover};
    border-color: {success};
}
QPushButton#SuccessBtn:pressed {
    background-color: {success_bg_pressed};
}
QPushButton#SuccessBtn:disabled {
    color: {ink_dim};
    background-color: {disabled_bg};
    border-color: {disabled_border};
}

QPushButton#DangerBtn {
    background-color: transparent;
    border: 1px solid {danger_border};
    color: {danger};
    font-weight: 500;
}
QPushButton#DangerBtn:hover {
    background-color: {danger_bg_hover};
    border-color: {danger};
}
QPushButton#DangerBtn:pressed {
    background-color: {danger_bg_pressed};
}
QPushButton#DangerBtn:disabled {
    color: {ink_dim};
    background-color: transparent;
    border-color: {disabled_border};
}

QPushButton#GhostBtn {
    background-color: {card};
    border: 1px solid {border};
    color: {ink};
}
QPushButton#GhostBtn:hover {
    background-color: {hover};
    border-color: {border_hover};
}
QPushButton#GhostBtn:pressed {
    background-color: {pressed};
}
QPushButton#GhostBtn:checked {
    background-color: {accent_soft};
    border-color: {accent};
    color: {seg_active_fg};
    font-weight: 600;
}
QPushButton#GhostBtn:checked:hover {
    background-color: {accent_soft_hover};
    border-color: {accent_hover};
}

QPushButton#SidebarLinkBtn {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    color: {ink_muted};
    text-align: left;
    padding: 6px 10px;
    min-height: 18px;
    font-size: 12px;
}
QPushButton#SidebarLinkBtn:hover {
    background-color: {hover};
    color: {ink};
}
QPushButton#SidebarLinkBtn:pressed {
    background-color: {pressed};
}

QPushButton#PillBtn {
    background-color: transparent;
    border: 1px solid {border};
    border-radius: 7px;
    padding: 4px 11px;
    min-height: 18px;
    font-size: 12px;
    color: {ink_muted};
}
QPushButton#PillBtn:hover {
    background-color: {hover};
    border-color: {border_hover};
    color: {ink};
}
QPushButton#PillBtn:checked {
    background-color: {seg_active_bg};
    border-color: {seg_active_border};
    color: {seg_active_fg};
    font-weight: 600;
}
QPushButton#PillBtn:checked:hover {
    background-color: {accent_soft_hover};
    border-color: {accent};
}

/* ---------------- Inputs & Form Controls ---------------- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox,
QPlainTextEdit, QTextEdit {
    background-color: {input_bg};
    color: {ink};
    border: 1px solid {border};
    border-radius: 7px;
    padding: 6px 11px;
    min-height: 20px;
    selection-background-color: {accent};
    selection-color: {ink_on_accent};
}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover,
QComboBox:hover, QPlainTextEdit:hover, QTextEdit:hover {
    border-color: {border_hover};
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 1px solid {accent};
}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QComboBox:disabled, QPlainTextEdit:disabled, QTextEdit:disabled {
    color: {ink_dim};
    background-color: {disabled_bg};
    border-color: {disabled_border};
}

QComboBox {
    padding-right: 26px;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
}
QComboBox::down-arrow {
    width: 0;
    height: 0;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid {spin_arrow};
}
QComboBox QAbstractItemView {
    background-color: {card};
    color: {ink};
    border: 1px solid {border};
    border-radius: 7px;
    selection-background-color: {accent_soft};
    selection-color: {ink};
    outline: none;
    padding: 4px;
}

QSpinBox {
    padding-right: 28px;
}
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border;
    width: 22px;
    border-left: 1px solid {border};
    background: {spin_btn_bg};
}
QSpinBox::up-button {
    subcontrol-position: top right;
    border-top-right-radius: 6px;
    height: 16px;
}
QSpinBox::down-button {
    subcontrol-position: bottom right;
    border-bottom-right-radius: 6px;
    height: 16px;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {
    background: {spin_btn_hover};
}
QSpinBox::up-arrow {
    width: 0;
    height: 0;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-bottom: 5px solid {spin_arrow};
}
QSpinBox::down-arrow {
    width: 0;
    height: 0;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid {spin_arrow};
}

QCheckBox, QRadioButton {
    background: transparent;
    color: {ink};
    spacing: 8px;
    min-height: 22px;
    padding: 2px 4px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {chk_border};
    background: {chk_bg};
}
QCheckBox::indicator:hover {
    border-color: {accent};
    background: {chk_hover};
}
QCheckBox::indicator:checked {
    border: 1px solid {accent};
    background: {accent};
    image: url({icon_check});
}
QCheckBox::indicator:disabled {
    border-color: {disabled_border};
    background: {disabled_bg};
}
QCheckBox::indicator:unchecked {
    image: none;
}

QRadioButton::indicator {
    width: 14px;
    height: 14px;
    border-radius: 8px;
    border: 1px solid {chk_border};
    background: {chk_bg};
    image: none;
}
QRadioButton::indicator:hover {
    border-color: {accent};
    background: {chk_hover};
}
QRadioButton::indicator:checked {
    border: 4px solid {accent};
    background: {chk_bg};
    image: none;
}
QRadioButton::indicator:disabled {
    border-color: {disabled_border};
    background: {disabled_bg};
}

QGroupBox {
    border: 1px solid {border};
    border-radius: 10px;
    background-color: {card};
    color: {ink};
    margin-top: 18px;
    padding: 18px 16px 14px 16px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 8px;
    background: transparent;
    color: {ink_muted};
}

/* ---------------- Tables & Media Gallery Lists ---------------- */
QTableWidget {
    background-color: {card};
    alternate-background-color: {table_alt};
    border: 1px solid {border_subtle};
    border-radius: 8px;
    gridline-color: transparent;
    selection-background-color: {accent_soft};
    selection-color: {ink};
    color: {ink};
    outline: none;
}
QTableWidget::item {
    padding: 8px;
    border: none;
}
QTableWidget::item:hover {
    background-color: {hover};
}
QHeaderView::section {
    background-color: {table_header_bg};
    color: {ink_muted};
    border: none;
    border-bottom: 1px solid {border};
    border-right: 1px solid {border_subtle};
    padding: 9px 10px;
    font-weight: 600;
    font-size: 12px;
}
QTableCornerButton::section {
    background-color: {table_header_bg};
    border: none;
    border-right: 1px solid {border_subtle};
    border-bottom: 1px solid {border};
}

QListWidget {
    background-color: {stage};
    border: 1px solid {border};
    border-radius: 8px;
    color: {ink};
    outline: none;
    padding: 6px;
}
QListWidget#MediaGalleryGrid {
    background-color: transparent;
    border: none;
    border-radius: 0px;
    padding: 4px 2px;
}
QListWidget::item {
    border-radius: 8px;
    padding: 6px;
    color: {ink};
}
QListWidget::item:hover {
    background-color: {hover};
}
QListWidget::item:selected {
    background-color: {accent_soft};
    color: {ink};
}
QListWidget#MediaGalleryGrid::item {
    padding: 0px;
    border: none;
    background: transparent;
}
QListWidget#MediaGalleryGrid::item:hover,
QListWidget#MediaGalleryGrid::item:selected {
    background: transparent;
}

/* ---------------- Tabs (Edge-to-Edge Stitch Navigation) ---------------- */
QTabWidget::pane {
    border: none;
    border-top: 1px solid {border_subtle};
    border-radius: 0px;
    background: {canvas};
    top: -1px;
    padding: 0px;
}
QTabBar::tab {
    background: transparent;
    color: {ink_muted};
    border: none;
    border-bottom: 2px solid transparent;
    padding: 9px 15px;
    margin-right: 2px;
}
QTabBar::tab:hover:!selected {
    color: {ink};
}
QTabBar::tab:selected {
    color: {accent};
    font-weight: 600;
    border-bottom: 2px solid {accent};
}
QTabBar::tab:disabled {
    color: {ink_dim};
}

/* ---------------- Progress, Splitters, Menus, Scrollbars ---------------- */
QProgressBar {
    border: 1px solid {border};
    border-radius: 6px;
    background: {card};
    color: {ink};
    text-align: center;
    min-height: 20px;
    max-height: 20px;
    font-size: 11px;
    font-weight: 600;
}
QProgressBar::chunk {
    background-color: {accent};
    border-radius: 5px;
}

QSplitter::handle {
    background: transparent;
}
QSplitter::handle:horizontal {
    width: 1px;
    margin: 0px;
    background: {border_subtle};
}
QSplitter::handle:horizontal:hover {
    background-color: {accent};
}

QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 2px 1px;
}
QScrollBar::handle:vertical {
    background: {scroll_thumb};
    border-radius: 3px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: {scroll_thumb_hover};
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}

QScrollBar:horizontal {
    background: transparent;
    height: 7px;
    margin: 1px 2px;
}
QScrollBar::handle:horizontal {
    background: {scroll_thumb};
    border-radius: 3px;
    min-width: 28px;
}
QScrollBar::handle:horizontal:hover {
    background: {scroll_thumb_hover};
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

QStatusBar {
    background: {rail};
    color: {ink_muted};
    border-top: 1px solid {border_subtle};
    font-size: 12px;
}
QStatusBar::item {
    border: none;
}

QToolTip {
    background-color: {tooltip_bg};
    color: {ink};
    border: 1px solid {border_hover};
    border-radius: 6px;
    padding: 6px 10px;
}

QMenu {
    background-color: {card};
    color: {ink};
    border: 1px solid {border};
    border-radius: 8px;
    padding: 4px;
}
QMenu::item {
    border-radius: 5px;
    padding: 7px 22px 7px 12px;
}
QMenu::item:selected {
    background-color: {accent_soft};
    color: {ink};
}
QMenu::item:disabled {
    color: {ink_dim};
}

/* ---------------- Docked Terminal Activity Log (dark in both themes) ---------------- */
#LogWrap {
    background-color: {log_bg};
    border-top: 1px solid {border};
}
#LogHeader {
    background-color: {log_head_bg};
    border-bottom: 1px solid #1E232E;
}
#LogTitle {
    font-size: 12px;
    font-weight: 600;
    color: #D6DBE5;
}
#LogHeader QPushButton#PillBtn {
    background-color: #1A1F28;
    border: 1px solid #2A3140;
    border-radius: 5px;
    padding: 2px 10px;
    min-height: 16px;
    font-size: 11px;
    color: #A7B0C0;
}
#LogHeader QPushButton#PillBtn:hover {
    background-color: #252C3A;
    color: #F1F3F6;
}
#LogView {
    background-color: {log_bg};
    color: #D6DBE5;
    border: none;
    border-radius: 0px;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI", monospace;
    font-size: 12px;
    padding: 6px 14px;
}
"""


LOG_COLORS = {
    "dark": {
        "DEBUG": "#6F788C",
        "INFO": "#D6DBE5",
        "WARNING": "#E0A44B",
        "ERROR": "#E56B6F",
        "CRITICAL": "#FF7B7B",
        "default": "#D6DBE5",
    },
    "light": {
        # The log surface intentionally stays dark in both themes.
        "DEBUG": "#6F788C",
        "INFO": "#D6DBE5",
        "WARNING": "#E0A44B",
        "ERROR": "#E56B6F",
        "CRITICAL": "#FF7B7B",
        "default": "#D6DBE5",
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


def _render_qss(theme: str, icon_check: str = "") -> str:
    tok = tokens_for(theme)
    tok["icon_check"] = icon_check
    out = _QSS_TEMPLATE
    for k, v in tok.items():
        out = out.replace("{" + k + "}", v)
    return out


DARK = _render_qss("dark")
LIGHT = _render_qss("light")


def stylesheet_for(
    theme: str, icons: dict[str, str] | None = None
) -> str:
    """Build the visual stylesheet for the requested light or dark theme."""
    theme = "light" if str(theme).lower() == "light" else "dark"
    icons = icons or {}
    icon_check = _qss_file_url(icons.get("check", ""))
    return _render_qss(theme, icon_check=icon_check)


APP_STYLE = stylesheet_for("dark")
