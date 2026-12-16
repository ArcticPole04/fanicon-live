"""Fanicon Live desktop design tokens; Qt sizes are logical pixels."""

from __future__ import annotations

# Shared across dark/light QSS; icon paint coordinates stay in Qt logical units.
METRICS = {
    "radius_control": "7px",
    "radius_panel": "11px",
    "pad_control": "5px 10px",
    "type_body": "13px",
    "type_small": "12px",
    "type_heading": "19px",
}

TOKENS: dict[str, dict[str, str]] = {
    "dark": {
        "canvas": "#0E0F14",
        "rail": "#141622",
        "stage": "#17191F",
        "card": "#191B23",
        "tile": "#12151D",
        "hover": "#252735",
        "pressed": "#1A1B29",
        "input_bg": "#101117",
        "disabled_bg": "#15161D",
        "preview_bg": "#090B11",
        "log_bg": "#0F1016",
        "log_head_bg": "#161820",
        "border": "#2B2D3A",
        "border_hover": "#525770",
        "border_subtle": "#21232F",
        "disabled_border": "#252836",
        "ink": "#F4F5FA",
        "ink_muted": "#B0B4C5",
        "ink_dim": "#80879F",
        "ink_on_accent": "#FFFFFF",
        "accent": "#6158D8",
        "accent_hover": "#6B62E0",
        "accent_pressed": "#4F47BD",
        "accent_disabled_bg": "#302E50",
        "accent_disabled_fg": "#A5A2CB",
        "accent_soft": "#22223E",
        "accent_soft_hover": "#2B2A4B",
        "accent_border": "#655FA6",
        "success": "#68CEA7",
        "success_bg": "#132A26",
        "success_bg_hover": "#19312C",
        "success_bg_pressed": "#11231F",
        "success_border": "#225645",
        "danger": "#FD8D97",
        "danger_bg": "#301B24",
        "danger_bg_hover": "#3C202A",
        "danger_bg_pressed": "#2B1A24",
        "danger_border": "#663343",
        "warning": "#F6C267",
        "warning_bg": "#302619",
        "chk_border": "#686B80",
        "chk_bg": "#161820",
        "chk_hover": "#212133",
        "spin_btn_bg": "#1B1D26",
        "spin_btn_hover": "#262937",
        "spin_arrow": "#A5A9BC",
        "scroll_thumb": "#363949",
        "scroll_thumb_hover": "#50546C",
        "table_alt": "#111219",
        "table_header_bg": "#14151D",
        "tooltip_bg": "#222432",
        "path_link": "#ADA8FF",
        "seg_active_bg": "#2D2D51",
        "seg_active_fg": "#C6C4FF",
        "seg_active_border": "#534F89",
        "focus_ring": "#A8A2FF",
        "rail_top": "#272946",
        "rail_bottom": "#0F2229",
        "edge": "#08090E",
        "surface_line": "#33364B",
        "on_rail": "#141724",
        "overlay": "#1A1B24",
        "progress": "#5B52CC",
    },
    "light": {
        "canvas": "#F7F8FC",
        "rail": "#F0F0FB",
        "stage": "#F1F2F9",
        "card": "#FFFFFF",
        "tile": "#F7F8FA",
        "hover": "#EDEDFC",
        "pressed": "#E5E5F6",
        "input_bg": "#FFFFFF",
        "disabled_bg": "#EFF0F5",
        "preview_bg": "#EDEDF6",
        "log_bg": "#101116",
        "log_head_bg": "#191B24",
        "border": "#D9DCE8",
        "border_hover": "#AFB2D0",
        "border_subtle": "#E4E6F0",
        "disabled_border": "#E4E5EE",
        "ink": "#18192D",
        "ink_muted": "#585E73",
        "ink_dim": "#73788B",
        "ink_on_accent": "#FFFFFF",
        "accent": "#5549C8",
        "accent_hover": "#4E43B0",
        "accent_pressed": "#39348E",
        "accent_disabled_bg": "#C4C3E9",
        "accent_disabled_fg": "#454465",
        "accent_soft": "#E7E7FC",
        "accent_soft_hover": "#DAD9FF",
        "accent_border": "#A5A1EA",
        "success": "#137454",
        "success_bg": "#E2F5EE",
        "success_bg_hover": "#D4F0E4",
        "success_bg_pressed": "#CEEADC",
        "success_border": "#8ACFB6",
        "danger": "#B62F47",
        "danger_bg": "#FCE8ED",
        "danger_bg_hover": "#F9D6DE",
        "danger_bg_pressed": "#EABFCB",
        "danger_border": "#E3A0B0",
        "warning": "#89580D",
        "warning_bg": "#FFF1CF",
        "chk_border": "#82889E",
        "chk_bg": "#FFFFFF",
        "chk_hover": "#F3F3FF",
        "spin_btn_bg": "#F0F1F6",
        "spin_btn_hover": "#E4E5F3",
        "spin_arrow": "#585E73",
        "scroll_thumb": "#C2C4D8",
        "scroll_thumb_hover": "#999DB2",
        "table_alt": "#F7F8FE",
        "table_header_bg": "#F3F4FA",
        "tooltip_bg": "#FFFFFF",
        "path_link": "#5246B9",
        "seg_active_bg": "#E3E2FF",
        "seg_active_fg": "#4338A2",
        "seg_active_border": "#C0BEFA",
        "focus_ring": "#5549C8",
        "rail_top": "#EBEAFF",
        "rail_bottom": "#EDF8F9",
        "edge": "#E7E8F1",
        "surface_line": "#D3D5E8",
        "on_rail": "#FAFAFF",
        "overlay": "#EDEDF6",
        "progress": "#B6AEFF",
    }
}


def tokens_for(theme: str) -> dict[str, str]:
    """Return a copy of the design tokens for ``'dark'`` or ``'light'``."""
    key = "light" if str(theme).lower() == "light" else "dark"
    return dict(TOKENS[key])


_QSS_TEMPLATE = """
* {
    font-family: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif;
    font-size: {type_body};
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
QWidget#CentralRoot {
    background-color: {edge};
}
QFrame#MainPane {
    background-color: {canvas};
    border: 1px solid {border_subtle};
    border-radius: {radius_panel};
}
#SidebarScroll {
    background: transparent;
    border: none;
}
#Sidebar {
    background: qlineargradient(x1:0,y1:0,x2:0.12,y2:1,
        stop:0 {rail_top}, stop:0.52 {rail}, stop:1 {rail_bottom});
    border: 1px solid {surface_line};
    border-radius: {radius_panel};
}
#NavLabel {
    color: {ink_muted};
    font-size: 11px;
    font-weight: 600;
    padding: 6px 9px 2px 9px;
}
QPushButton#NavItem {
    text-align: left;
    padding: 5px 10px;
    min-height: 18px;
    border: 1px solid transparent;
    border-radius: {radius_control};
    color: {ink_muted};
    background: transparent;
}
QPushButton#NavItem:hover {
    color: {ink};
    background: {hover};
}
QPushButton#NavItem:checked {
    color: {ink};
    font-weight: 600;
    background: {seg_active_bg};
    border-color: {seg_active_border};
}
QPushButton#NavItem:pressed {
    background: {accent_soft_hover};
}
#CommandBar {
    background: {canvas};
    border-bottom: 1px solid {border_subtle};
    border-top-left-radius: {radius_panel};
    border-top-right-radius: {radius_panel};
}
#CommandBar QPushButton#CommandBtn {
    color: {ink_muted};
    background: transparent;
    border-color: transparent;
}
#CommandBar QPushButton#CommandBtn:hover {
    background: {hover};
    color: {ink};
}
#CommandBar QPushButton#CommandBtn:pressed {
    background: {pressed};
}
#CommandBar QPushButton#CommandBtn:disabled {
    color: {ink_dim};
}
#CommandBar QPushButton#CommandBtn:focus, QPushButton#NavItem:focus,
QPushButton#PrimaryBtn:focus, QPushButton#DangerBtn:focus, QPushButton#SuccessBtn:focus,
QPushButton#PillBtn:focus, QPushButton#GhostBtn:focus, QPushButton#SidebarLinkBtn:focus,
#SegGroup QPushButton#PillBtn:focus {
    border-color: {focus_ring};
}
#BrandTitle {
    font-size: 16px;
    font-weight: 700;
    color: {ink};
}
#BrandSub {
    font-size: 11px;
    color: {ink_muted};
}
#UserBadge {
    background-color: {on_rail};
    border: 1px solid {surface_line};
    border-radius: {radius_panel};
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
    font-size: {type_small};
    color: {ink_muted};
}
#StatHeader {
    font-size: {type_small};
    font-weight: 600;
    color: {ink_muted};
}
#StatTile {
    background: transparent;
    border: none;
}
#StatValue {
    font-family: "Cascadia Mono", "Consolas", "Segoe UI Variable Text", monospace;
    font-size: {type_small};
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
    font-size: {type_small};
    color: {path_link};
}
#PageTitle {
    font-size: {type_heading};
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
    font-size: {type_small};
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
#StatCard {
    background-color: {on_rail};
    border: 1px solid {surface_line};
    border-radius: {radius_panel};
}
#HeroCard, #SettingsCard {
    background-color: {card};
    border: 1px solid {border};
    border-radius: {radius_panel};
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
    background-color: {stage};
    border-left: 1px solid {border_subtle};
}
#MetaCard {
    background-color: {card};
    border: 1px solid {border_subtle};
    border-radius: {radius_panel};
}
#MetaKey {
    font-size: {type_small};
    color: {ink_muted};
}
#MetaVal {
    font-size: {type_small};
    font-weight: 500;
    color: {ink};
}
#MetaValMono {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: {type_small};
    color: {ink};
}
#MetaValStatus[tone="ok"] {
    font-size: {type_small};
    font-weight: 600;
    color: {success};
}
#MetaValStatus[tone="err"] {
    font-size: {type_small};
    font-weight: 600;
    color: {danger};
}
#MetaValStatus[tone="warn"] {
    font-size: {type_small};
    font-weight: 600;
    color: {warning};
}
#PreviewStage {
    background-color: {preview_bg};
    border: 1px solid {border_subtle};
    border-radius: {radius_panel};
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
    padding: 3px 8px;
    min-height: 18px;
    font-size: {type_small};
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
    padding: {pad_control};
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
    border-radius: {radius_control};
    color: {ink_muted};
    text-align: left;
    padding: 5px 3px;
    min-height: 18px;
    font-size: {type_small};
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
    border-radius: {radius_control};
    padding: 5px 9px;
    min-height: 18px;
    font-size: {type_small};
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
    border-radius: {radius_control};
    padding: 5px 10px;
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
QComboBox::down-arrow, QSpinBox::down-arrow {
    image: url({icon_down});
    width: 9px;
    height: 6px;
}
QComboBox QAbstractItemView {
    background-color: {card};
    color: {ink};
    border: 1px solid {border};
    border-radius: {radius_control};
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
    image: url({icon_up});
    width: 9px;
    height: 6px;
}

QCheckBox, QRadioButton {
    background: transparent;
    color: {ink};
    spacing: 8px;
    min-height: 22px;
    padding: 2px 4px;
}
QListWidget#ProbeTargets::indicator, QTableWidget::indicator, QCheckBox::indicator {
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
QListWidget#ProbeTargets::indicator:checked, QTableWidget::indicator:checked, QCheckBox::indicator:checked {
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
    border-radius: {radius_panel};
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
    background-color: {canvas};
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
    padding: 3px 8px;
    border-bottom: 1px solid {border_subtle};
}
QTableWidget::item:selected {
    background: {accent_soft};
    color: {ink};
    border-bottom: 1px solid {seg_active_border};
}
QTableWidget::item:focus {
    border-bottom: 1px solid {focus_ring};
}
QTableWidget::item:hover {
    background-color: {hover};
}
QHeaderView::section {
    background-color: {table_header_bg};
    color: {ink_muted};
    border: none;
    border-bottom: 1px solid {border};
    padding: 7px 10px;
    font-weight: 600;
    font-size: {type_small};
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
    padding: 0px;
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

/* The rail controls the native tab stack; dialogs retain native window chrome. */
QTabWidget::pane {
    border: none;
    background: {canvas};
    padding: 0px;
}
QDialog {
    background: {stage};
}
QDialog#ImageLightbox {
    background: {preview_bg};
}
#LbBar {
    background: {log_head_bg};
    border-bottom: 1px solid {border};
}
#LightboxInfo {
    font-family: "Cascadia Mono", "Segoe UI", "Microsoft YaHei UI", sans-serif;
    font-size: {type_small};
    color: #D6DBE5;
}
QListWidget#ProbeTargets {
    background: {card};
    border: 1px solid {border};
    border-radius: {radius_panel};
    padding: 6px;
}
QListWidget#ProbeTargets::item {
    padding: 8px 12px;
    border: 1px solid transparent;
    border-radius: {radius_control};
}
QListWidget#ProbeTargets::item:selected {
    background: {seg_active_bg};
    border-color: {seg_active_border};
    color: {ink};
}
QListWidget#ProbeTargets::item:hover {
    background: {accent_soft_hover};
}
QMessageBox QLabel {
    padding: 5px;
}
QDialogButtonBox QPushButton, QMessageBox QPushButton {
    min-width: 74px;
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
    background-color: {progress};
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
QScrollArea#InspectorScroll,
QScrollArea#InspectorScroll > QWidget#qt_scrollarea_viewport,
QFrame#InspectorBody {
    background: {stage};
    border: none;
}
QFormLayout {
    background: transparent;
}

QStatusBar {
    background: {edge};
    color: {ink_muted};
    border: none;
    font-size: {type_small};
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
    font-size: {type_small};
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
    font-size: {type_small};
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


def _render_qss(theme: str, icon_check: str = "", icon_up: str = "", icon_down: str = "") -> str:
    tok = tokens_for(theme)
    tok.update(METRICS)
    tok.update(icon_check=icon_check, icon_up=icon_up, icon_down=icon_down)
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
    return _render_qss(theme, icon_check, _qss_file_url(icons.get("up", "")), _qss_file_url(icons.get("down", "")))


APP_STYLE = stylesheet_for("dark")
