"""Fanicon Live desktop design tokens; Qt sizes are logical pixels."""

from __future__ import annotations

# Shared across dark/light QSS; icon paint coordinates stay in Qt logical units.
METRICS = {
    "radius_control": "7px",
    "radius_panel": "11px",
    "pad_control": "4px 9px",
    "type_body": "13px",
    "type_small": "12px",
    "type_heading": "21px",
    "type_section": "15px",
    "pad_compact": "3px 7px",
}

TOKENS: dict[str, dict[str, str]] = {
    "dark": {
        "canvas": "#11131B",
        "rail_start": "#302440",
        "rail_mid": "#1B2033",
        "rail_end": "#173039",
        "brand_first": "#9575ED",
        "brand_mid": "#DAA6E8",
        "brand_last": "#66BFD0",
        "sleeve": "#221934",
        "main_start": "#7B4EC9",
        "main_end": "#555ECA",
        "hot_start": "#8457CE",
        "hot_end": "#5A63CC",
        "down_start": "#6352B5",
        "down_end": "#5556A4",
        "primary_edge": "#937CE6",
        "log_ink": "#D6DBE5",
        "rail": "#151927",
        "stage": "#181D29",
        "card": "#191D2A",
        "tile": "#12151D",
        "hover": "#272E40",
        "pressed": "#343B52",
        "input_bg": "#121722",
        "disabled_bg": "#15161D",
        "disabled_ink": "#909BB2",
        "preview_bg": "#090B11",
        "log_bg": "#0F1016",
        "log_head_bg": "#161820",
        "border": "#353D52",
        "input_border": "#8290AD",
        "primary_focus": "#FFFFFF",
        "border_hover": "#AAB3CC",
        "border_subtle": "#242B3A",
        "disabled_border": "#252836",
        "ink": "#F4F5FA",
        "ink_muted": "#BDCAE0",
        "ink_dim": "#ACB7CD",
        "ink_on_accent": "#FFFFFF",
        "accent": "#635ADA",
        "accent_hover": "#6A5FD8",
        "accent_pressed": "#534BB7",
        "accent_disabled_bg": "#302E50",
        "accent_disabled_fg": "#A5A2CB",
        "accent_soft": "#282841",
        "accent_soft_hover": "#363456",
        "accent_border": "#ACA6FF",
        "success": "#68CEA7",
        "success_bg": "#132A26",
        "success_bg_hover": "#19312C",
        "success_bg_pressed": "#11231F",
        "success_border": "#4CB28D",
        "danger": "#FD8D97",
        "danger_bg": "#301B24",
        "danger_bg_hover": "#3C202A",
        "danger_bg_pressed": "#2B1A24",
        "danger_border": "#C57482",
        "warning": "#F6C267",
        "warning_bg": "#302619",
        "chk_border": "#909FBC",
        "chk_bg": "#161820",
        "chk_hover": "#212133",
        "spin_btn_bg": "#1B1D26",
        "spin_btn_hover": "#262937",
        "spin_arrow": "#A5A9BC",
        "scroll_thumb": "#808EA8",
        "scroll_thumb_hover": "#A8B5CF",
        "table_alt": "#111219",
        "table_header_bg": "#14151D",
        "tooltip_bg": "#222432",
        "path_link": "#ADA8FF",
        "seg_active_bg": "#2D2D51",
        "seg_active_fg": "#C6C4FF",
        "seg_active_border": "#B4AFFF",
        "focus_ring": "#DDDFFF",
        "edge": "#151927",
        "on_rail": "#141724",
        "overlay": "#1A1B24",
        "progress": "#9C97FF",
    },
    "light": {
        "canvas": "#F7F7FB",
        "rail_start": "#F1EAFB",
        "rail_mid": "#EDF1FA",
        "rail_end": "#E8F3F4",
        "brand_first": "#5643AC",
        "brand_mid": "#95509E",
        "brand_last": "#317887",
        "sleeve": "#F9F7FF",
        "main_start": "#7448D1",
        "main_end": "#5357B7",
        "hot_start": "#785ACC",
        "hot_end": "#5A63CC",
        "down_start": "#6352B5",
        "down_end": "#5556A4",
        "primary_edge": "#6156BC",
        "log_ink": "#D6DBE5",
        "rail": "#EEF1F8",
        "stage": "#EFF3FA",
        "card": "#FFFFFF",
        "tile": "#F7F8FA",
        "hover": "#EDEDFC",
        "pressed": "#E5E5F6",
        "input_bg": "#FFFFFF",
        "disabled_bg": "#EFF0F5",
        "disabled_ink": "#5E6880",
        "preview_bg": "#EDEDF6",
        "log_bg": "#101116",
        "log_head_bg": "#191B24",
        "border": "#D9DCE8",
        "input_border": "#707D99",
        "primary_focus": "#04040A",
        "border_hover": "#505C7D",
        "border_subtle": "#E4E6F0",
        "disabled_border": "#E4E5EE",
        "ink": "#18192D",
        "ink_muted": "#424C65",
        "ink_dim": "#515D76",
        "ink_on_accent": "#FFFFFF",
        "accent": "#6156CB",
        "accent_hover": "#665DD1",
        "accent_pressed": "#5B4FC1",
        "accent_disabled_bg": "#C4C3E9",
        "accent_disabled_fg": "#454465",
        "accent_soft": "#E7E7FC",
        "accent_soft_hover": "#DAD9FF",
        "accent_border": "#675AB2",
        "success": "#095640",
        "success_bg": "#E2F5EE",
        "success_bg_hover": "#D4F0E4",
        "success_bg_pressed": "#CEEADC",
        "success_border": "#287159",
        "danger": "#951C36",
        "danger_bg": "#FCE8ED",
        "danger_bg_hover": "#F9D6DE",
        "danger_bg_pressed": "#EABFCB",
        "danger_border": "#AD3150",
        "warning": "#764706",
        "warning_bg": "#FFF1CF",
        "chk_border": "#687190",
        "chk_bg": "#FFFFFF",
        "chk_hover": "#F3F3FF",
        "spin_btn_bg": "#F0F1F6",
        "spin_btn_hover": "#E4E5F3",
        "spin_arrow": "#424C65",
        "scroll_thumb": "#687694",
        "scroll_thumb_hover": "#4C5774",
        "table_alt": "#F7F8FE",
        "table_header_bg": "#F3F4FA",
        "tooltip_bg": "#FFFFFF",
        "path_link": "#5246B9",
        "seg_active_bg": "#E3E2FF",
        "seg_active_fg": "#4338A2",
        "seg_active_border": "#5144A6",
        "focus_ring": "#433788",
        "edge": "#EDF0F8",
        "on_rail": "#FAFAFF",
        "overlay": "#EDEDF6",
        "progress": "#554AC3",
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
    border: none;
}
#SidebarScroll, #Sidebar {
    background: qlineargradient(x1:0,y1:0,x2:0.2,y2:1,
        stop:0 {rail_start}, stop:0.54 {rail_mid}, stop:1 {rail_end});
    border: none;
}
QPushButton#RailToggle {
    padding: 0px;
    min-width: 28px;
    min-height: 32px;
    border: 1px solid transparent;
    background: transparent;
    font-size: {type_heading};
    color: {ink_muted};
}
QPushButton#RailToggle[compact="true"] {
    font-size: {type_body};
    color: {seg_active_fg};
    background: {seg_active_bg};
}
QPushButton#RailToggle:hover {
    background: {hover};
    color: {ink};
}
QPushButton#RailToggle:pressed {
    background: {pressed};
}
QPushButton#NavItem[compact="true"], QPushButton#SidebarLinkBtn[compact="true"] {
    text-align: center;
    padding: 6px 0px 6px 4px;
    font-size: {type_small};
}
#NavLabel {
    color: {ink_muted};
    font-size: {type_small};
    font-weight: 600;
    padding: 6px 9px 2px 9px;
}
QPushButton#NavItem {
    text-align: left;
    padding: 6px 11px;
    min-height: 21px;
    border: 2px solid transparent;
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

}
QPushButton#NavItem:pressed {
    background: {accent_soft_hover};
}
#CollectionHeader {
    border: none;
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0.45,
        stop:0 {rail_start}, stop:0.63 {rail_mid}, stop:1 {rail_end});
    border-radius: {radius_panel};
}
#CollectionTitle {
    font-size: {type_heading};
    font-weight: 700;
    color: {ink};
}
#BrandSub {
    font-weight: 500;
}
#ArchiveOverview #StatValue {
    font-size: {type_section};
}
#StepNumber {
    background: {seg_active_bg};
    color: {seg_active_fg};
    font-size: {type_small};
    font-weight: 600;
    border-radius: 6px;
    padding: 2px 6px;
}
#CommandBar {
    background: {canvas};
    border-bottom: 1px solid {border_subtle};

}
#CommandBar QPushButton#CommandBtn::menu-indicator {
    width: 0px;
    height: 0px;
    image: none;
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
    color: {disabled_ink};
    border-color: {disabled_border};
    border-style: dashed;
}
#BrandTitle {
    font-size: {type_section};
    font-weight: 700;
    color: {ink};
}
#BrandSub {
    font-size: {type_small};
    color: {ink_muted};
}
#UserBadge {
    background-color: {on_rail};
    border: none;
    border-radius: {radius_panel};
}
#UserName {
    font-size: 13px;
    font-weight: 600;
    color: {ink};
}
#SessionPill {
    font-size: {type_small};
    font-weight: 600;
    color: {success};
    background-color: {success_bg};
    border: none;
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
    font-size: {type_section};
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
    font-size: {type_section};
    font-weight: 600;
    color: {ink};
}
#MetaTitle {
    font-size: {type_section};
    font-weight: 600;
    color: {ink};
}
#MetaBadge {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: {type_small};
    font-weight: 600;
    color: {seg_active_fg};
    background-color: {accent_soft};
    border: none;
    border-radius: 5px;
    padding: 2px 8px;
}
#StatusPill {
    font-size: {type_small};
    font-weight: 500;
    color: {success};
    background-color: {success_bg};
    border: none;
    border-radius: 12px;
    padding: 3px 10px;
}
#StatusPill[busy="true"] {
    color: {seg_active_fg};
    background-color: {accent_soft};
    border-color: {accent_border};
}

/* ---------------- Cards, Toolbar & Inspector ---------------- */
#StatCard {
    background-color: {on_rail};
    border: none;
    border-radius: {radius_panel};
}
#HeroCard, #SettingsCard {
    background-color: {card};
    border: none;
    border-radius: {radius_panel};
}
#SettingsCard {
    margin-bottom: 4px;
}
#GalleryToolbar {
    background-color: transparent;
    border: none;
}
#InspectorPane {
    background-color: {stage};
    border: none;
}
#MetaCard {
    background-color: transparent;
    border: none;
    border-radius: {radius_panel};
}
#MetaKey {
    font-size: {type_small};
    color: {ink_muted};
}
QTextEdit#FieldHint {
    background: {stage};
    border: 1px solid transparent;
    padding: 0;
    color: {ink_muted};
}
QTextEdit#FieldHint:focus {
    border-color: {focus_ring};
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
    border: none;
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
    border: none;
    border-radius: 8px;
}
#SegGroup QPushButton#PillBtn {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: {pad_compact};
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
QPushButton:disabled, QPushButton#GhostBtn:disabled, QPushButton#PillBtn:disabled,
#SegGroup QPushButton#PillBtn:disabled {
    color: {disabled_ink};
    background-color: {disabled_bg};
    border-color: {disabled_border};
    border-style: dashed;
}

QPushButton#PrimaryBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0.75, stop:0 {main_start}, stop:1 {main_end});
    border: 2px solid {primary_edge};
    padding: 3px 8px;
    color: {ink_on_accent};
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0.75, stop:0 {hot_start}, stop:1 {hot_end});
    border-color: {primary_edge};
}
QPushButton#PrimaryBtn:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0.75, stop:0 {down_start}, stop:1 {down_end});
    border-color: {primary_edge};
}
QPushButton#PrimaryBtn:disabled {
    background: {accent_disabled_bg};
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
    color: {disabled_ink};
    background-color: transparent;
    border-color: {disabled_border};
    border-style: dashed;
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
    border-color: {seg_active_border};
    color: {seg_active_fg};
    font-weight: 600;
}
QPushButton#GhostBtn:checked:hover {
    background-color: {accent_soft_hover};
    border-color: {seg_active_border};
}

QPushButton#SidebarLinkBtn {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {radius_control};
    color: {ink_muted};
    text-align: left;
    padding: 6px 10px;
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
    padding: {pad_compact};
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
    border-color: {seg_active_border};
}

/* ---------------- Inputs & Form Controls ---------------- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox,
QPlainTextEdit, QTextEdit, QTextEdit#CookiePaste {
    background-color: {input_bg};
    color: {ink};
    placeholder-text-color: {ink_dim};
    border: 1px solid {input_border};
    border-radius: {radius_control};
    padding: {pad_control};
    min-height: 20px;
    selection-background-color: {accent};
    selection-color: {ink_on_accent};
}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover,
QComboBox:hover, QPlainTextEdit:hover, QTextEdit:hover, QTextEdit#CookiePaste:hover {
    border-color: {border_hover};
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus, QTextEdit#CookiePaste:focus {
    border: 1px solid {focus_ring};
}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QComboBox:disabled, QPlainTextEdit:disabled, QTextEdit:disabled, QTextEdit#CookiePaste:disabled {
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
    border: 1px solid transparent;
    border-radius: 4px;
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
    border-color: {focus_ring};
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
    border-color: {focus_ring};
    background: {chk_hover};
}
QRadioButton::indicator:checked {
    border: 4px solid {seg_active_border};
    background: {chk_bg};
    image: none;
}
QRadioButton::indicator:disabled {
    border-color: {disabled_border};
    background: {disabled_bg};
}

QGroupBox {
    border: none;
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
    color: {log_ink};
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
    font-size: {type_small};
    font-weight: 600;
}
QProgressBar::chunk {
    background-color: {progress};
    border-radius: 5px;
}

QSplitter::handle {
    background: {border_subtle};
}
QSplitter::handle:horizontal {
    margin: 0px;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0.47 {border_subtle}, stop:0.471 {scroll_thumb},
        stop:0.529 {scroll_thumb}, stop:0.53 {border_subtle});
}
QSplitter::handle:vertical {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0.48 {border_subtle}, stop:0.481 {scroll_thumb},
        stop:0.519 {scroll_thumb}, stop:0.52 {border_subtle});
}
QSplitter::handle:disabled {
    background: {border_subtle};
}
QSplitter::handle:enabled:hover {
    background: {focus_ring};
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
QStatusBar QPushButton {
    background: transparent;
    border: 1px solid transparent;
    font-size: {type_small};
    color: {ink_muted};
    padding: 3px 9px;
    min-height: 18px;
}
QStatusBar QPushButton:hover {
    background: {hover};
    color: {ink};
}
QStatusBar QPushButton:pressed {
    background: {pressed};
}
QPushButton#LogToggle[level="warning"] {
    color: {warning};
    background: {warning_bg};
    font-weight: 600;
}
QPushButton#LogToggle[level="error"] {
    color: {danger};
    background: {danger_bg};
    font-weight: 600;
}
QPushButton#LogToggle:hover {
    border-color: {input_border};
}
QPushButton#LogToggle:pressed {
    border-color: {focus_ring};
}
#LogView {
    background-color: {log_bg};
    color: {log_ink};
    border: none;
    border-radius: 0px;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI", monospace;
    font-size: {type_small};
    padding: 6px 14px;
}

/* Focus comes last. Checked/hover/pressed states must not erase it. */
QPushButton:focus, QStatusBar QPushButton:focus, QCheckBox:focus, QRadioButton:focus,
#CommandBar QPushButton#CommandBtn:focus, QPushButton#NavItem:focus,
QPushButton#DangerBtn:focus, QPushButton#SuccessBtn:focus, QPushButton#RailToggle:focus,
QPushButton#PillBtn:focus, QPushButton#PillBtn:checked:hover:focus,
QPushButton#GhostBtn:focus, QPushButton#GhostBtn:checked:hover:focus, QPushButton#SidebarLinkBtn:focus,
QPushButton#LogToggle:focus, #SegGroup QPushButton#PillBtn:focus,
#SegGroup QPushButton#PillBtn:checked:focus {
    border-color: {focus_ring};
    border-style: dashed;
}
QPushButton#PrimaryBtn:focus, QPushButton#PrimaryBtn:focus:pressed,
QPushButton#PrimaryBtn:focus:hover {
    border: 2px solid {primary_focus};
}
QPushButton#NavItem:focus, QPushButton#NavItem:focus:checked {
    border: 2px solid {focus_ring};
}
QTableWidget::item:focus, QListWidget#ProbeTargets::item:focus {
    border-bottom: 2px solid {focus_ring};
}
QProgressBar#JobProgress {
    min-height: 5px;
    max-height: 5px;
    border: none;
    border-radius: 2px;
    background: {hover};
}
QProgressBar#JobProgress::chunk {
    border-radius: 2px;
}
"""


LOG_COLORS = {
    "dark": {
        "DEBUG": "#96A3BE",
        "INFO": "#D6DBE5",
        "WARNING": "#E0A44B",
        "ERROR": "#FF9299",
        "CRITICAL": "#FF7B7B",
        "default": "#D6DBE5",
    },
    "light": {
        # The log surface intentionally stays dark in both themes.
        "DEBUG": "#96A3BE",
        "INFO": "#D6DBE5",
        "WARNING": "#E0A44B",
        "ERROR": "#FF9299",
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
