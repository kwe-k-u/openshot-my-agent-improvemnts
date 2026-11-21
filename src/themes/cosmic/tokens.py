"""
 @file
 @brief Design tokens for the Cosmic Dusk theme ("Cosmic Dusk 2" revamp).

 Every colour, size and radius the interface uses is named here once. The theme's stylesheet is passed
 through remap_css(), which swaps the theme's older hard-coded colours for these tokens, and EXTRA_QSS adds
 the rules for the new shell (top bar, library rail, inspector tabs). Panels that paint themselves read
 TOKENS directly, so nothing picks its own grey any more.
"""

import os
import re

# ---------------------------------------------------------------- colours
TOKENS = {
    # surfaces, darkest to lightest
    "bg.app": "#0B0F16",        # window, top bar, status bar
    "bg.sunken": "#0E131C",     # viewer, timeline lanes, list backgrounds
    "bg.panel": "#111722",      # library, inspector, timeline headers
    "bg.field": "#18202D",      # fields, cards
    "bg.raised": "#212B3B",     # secondary buttons, hover
    "bg.selected": "#253145",   # active tab / segment
    "bg.menu": "#1B2433",       # menus, popups, tooltips
    "line": "#263144",          # borders and dividers
    "line.soft": "#1E2738",     # panel edges
    "line.strong": "#2E3A50",   # popup borders
    # text
    "text": "#E8EEF8",
    "text.muted": "#A9B6C8",
    "text.faint": "#8794A9",    # 4.5:1 on bg.panel
    "text.disabled": "#5E6C82",
    # accent
    "accent": "#4C94FF",        # selection, focus rings, sliders
    "accent.soft": "#91C3FF",   # active text on dark
    "accent.button": "#1F6FE0", # primary button fill (white text passes 4.5:1)
    "accent.hover": "#2F7BF0",
    "accent.pressed": "#1A63CC",
    "accent.tint": "#16233A",   # selected card background
    "accent.edge": "#2F4A73",   # border of a toggled-on button
    # signals
    "playhead": "#FABE0A",
    "success": "#6FD3A0",
    "warning": "#F4D58A",
    "danger": "#E5606E",
    "danger.fill": "#5A1E26",
    # track / clip kinds (also differ in lightness)
    "track.video": "#4C94FF",
    "track.video.fill": "#1D3A66",
    "track.title": "#9C7CF4",
    "track.title.fill": "#3A2C66",
    "track.image": "#3CC4B4",
    "track.image.fill": "#173F3C",
    "track.audio": "#E59B3A",
    "track.audio.fill": "#3D2A12",
}

# sizes
SIZES = {
    "radius.chip": 4, "radius.field": 6, "radius.panel": 10,
    "control.height": 30, "control.compact": 26,
    "font.body": 9, "font.small": 8.25,   # point sizes; 9pt is 12px at 96 dpi
}

UI_FONTS = ["Inter", "Segoe UI", "Ubuntu", "Noto Sans", "Helvetica Neue", "Arial"]
MONO_FONTS = ["JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Menlo", "monospace"]


def t(name):
    """A token's colour."""
    return TOKENS[name]


# ---------------------------------------------------------------- old colour -> token
# The pre-revamp theme used about 180 hard-coded colours, including neutral greys that fought the navy.
REMAP = {
    "#192332": t("bg.panel"),
    "#141923": t("bg.sunken"),
    "#283241": t("bg.raised"),
    "#323c50": "#2A3548",
    "#202938": t("bg.field"),
    "#1d2737": t("bg.field"),
    "#202b3a": t("bg.menu"),
    "#222c3c": t("line.soft"),
    "#2a374a": t("line"),
    "#2f3848": t("line"),
    "#3a4558": "#34415A",
    "#3a4456": "#34415A",
    "#35465c": "#34415A",
    "#40536c": "#3E4D66",
    "#91c3ff": "#DCE6F4",
    "#0078ff": t("accent.button"),
    "#006ee6": t("accent.pressed"),
    "#1a86ff": t("accent.hover"),
    "#0a82ff": t("accent.hover"),
    "#3d9bff": t("accent.hover"),
    "#1688ff": t("accent.hover"),
    "#0875e8": t("accent.pressed"),
    "#3398ff": t("accent.hover"),
    "#2996ff": t("accent.hover"),
    "#1685f4": t("accent.hover"),
    "#2f8cff": t("accent"),
    "#5aa2e6": t("accent"),
    "#53a0ed": t("accent"),
    "#4f9aff": t("accent"),
    "#7fb8ff": t("accent.soft"),
    "#121212": t("bg.app"),
    "#666666": t("text.disabled"),
    "#808080": t("text.faint"),
    "#536984": "#3A4A62",
    "#69788c": t("text.faint"),
    "#657386": t("text.faint"),
    "#6f7b8d": t("text.faint"),
    "#9aa8bd": t("text.muted"),
    "#9bb2cc": t("text.muted"),
    "#c4cedd": "#C8D4E4",
    "#e6f0ff": t("text"),
    "#f4f7ff": t("text"),
    "#1d2a3c": t("bg.field"),
    "#192536": t("bg.panel"),
    "#151f2e": t("bg.panel"),
    "#344b68": "#34415A",
    "#3b4b61": "#34415A",
    "#334156": t("line.strong"),
    "#c43d4b": "#B83A48",
    "#df5361": t("danger"),
}

_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")


def remap_css(css):
    """Swap the old theme colours in a stylesheet for token colours."""
    return _HEX.sub(lambda m: REMAP.get(m.group(0).lower(), m.group(0)), css)


def remap_color(name):
    """Token colour for one old colour name (for code that paints with QColor)."""
    return REMAP.get(str(name).lower(), name)


# ---------------------------------------------------------------- palette and fonts
def build_palette(palette):
    """The Fusion palette in token colours (replaces the neutral-grey dark palette)."""
    from qt_api import QColor, QPalette
    roles = {
        QPalette.Window: "bg.panel", QPalette.WindowText: "text", QPalette.Base: "bg.sunken",
        QPalette.AlternateBase: "bg.field", QPalette.Light: "bg.selected", QPalette.Midlight: "line",
        QPalette.Mid: "line.soft", QPalette.Dark: "bg.app", QPalette.Shadow: "bg.app",
        QPalette.Text: "text", QPalette.Button: "bg.raised", QPalette.ButtonText: "text",
        QPalette.BrightText: "text", QPalette.Highlight: "accent.button", QPalette.HighlightedText: "text",
        QPalette.ToolTipBase: "bg.menu", QPalette.ToolTipText: "text", QPalette.Link: "accent.soft",
        QPalette.LinkVisited: "track.title",
    }
    for role, token in roles.items():
        palette.setColor(role, QColor(t(token)))
    try:
        palette.setColor(QPalette.PlaceholderText, QColor(t("text.faint")))
    except AttributeError:
        pass
    for role, token in ((QPalette.WindowText, "text.disabled"), (QPalette.Text, "text.disabled"),
                        (QPalette.ButtonText, "text.disabled"), (QPalette.Button, "bg.field"),
                        (QPalette.Base, "bg.panel"), (QPalette.Highlight, "line")):
        palette.setColor(QPalette.Disabled, role, QColor(t(token)))
    return palette


def load_bundled_fonts():
    """Register Inter / JetBrains Mono if their files were added under images/fonts (optional)."""
    from qt_api import QFontDatabase
    from classes import info
    folder = os.path.join(info.IMAGES_PATH, "fonts")
    if not os.path.isdir(folder):
        return
    for name in os.listdir(folder):
        low = name.lower()
        if low.endswith((".ttf", ".otf")) and (low.startswith("inter") or low.startswith("jetbrainsmono")):
            QFontDatabase.addApplicationFont(os.path.join(folder, name))


def ui_font(point_size=None):
    from qt_api import QFont, QFontDatabase
    available = set(QFontDatabase().families())
    family = next((f for f in UI_FONTS if f in available), "Ubuntu")
    font = QFont(family)
    font.setPointSizeF(point_size or SIZES["font.body"])
    return font


def mono_family():
    from qt_api import QFontDatabase
    available = set(QFontDatabase().families())
    return next((f for f in MONO_FONTS if f in available), "monospace")


def ui_family():
    from qt_api import QFontDatabase
    available = set(QFontDatabase().families())
    return next((f for f in UI_FONTS if f in available), "Ubuntu")


# ---------------------------------------------------------------- stylesheet for the new shell
def extra_qss():
    c = dict(TOKENS)
    c["mono"] = mono_family()
    qss = """
/* ---------- base surfaces ---------- */
QMainWindow, QDialog { background-color: %(bg.panel)s; color: %(text)s; }
QDockWidget { color: %(text)s; }
QToolTip { color: %(text)s; background-color: %(bg.menu)s; border: 1px solid %(line.strong)s; border-radius: 6px; padding: 4px 6px; }
QLabel { color: %(text)s; }
QLabel:disabled { color: %(text.disabled)s; }

/* ---------- menu bar = top bar ---------- */
QMenuBar { background-color: %(bg.app)s; color: %(text.muted)s; border: none; border-bottom: 1px solid %(line.soft)s; padding: 0 4px; min-height: 44px; }
QMenuBar::item { padding: 6px 9px; margin: 9px 0; border-radius: 6px; background: transparent; color: %(text.muted)s; }
QMenuBar::item:selected { background-color: %(bg.raised)s; color: %(text)s; }
QMenuBar::item:pressed { background-color: %(bg.selected)s; color: %(text)s; }
QMenu { background-color: %(bg.menu)s; color: %(text)s; border: 1px solid %(line.strong)s; border-radius: 9px; padding: 6px; }
QMenu::item { padding: 6px 28px 6px 12px; border-radius: 5px; }
QMenu::item:selected { background-color: %(bg.selected)s; color: %(text)s; }
QMenu::item:disabled { color: %(text.disabled)s; }
QMenu::separator { height: 1px; background: %(line.strong)s; margin: 4px 6px; }
QMenu::section { color: %(text.faint)s; padding: 4px 12px; }

QWidget#shellTopLeft, QWidget#shellTopRight { background: transparent; }
QLabel#shellProjectName { color: %(text)s; font-weight: 600; padding: 0 2px; }
QLabel#shellSaveState { color: %(text.faint)s; }
QLabel#shellSaveState[dirty="true"] { color: %(warning)s; }
QFrame#shellWorkspaces { background-color: #141B27; border: 1px solid %(line.soft)s; border-radius: 9px; }
QFrame#shellWorkspaces QToolButton { background: transparent; color: %(text.muted)s; border: none; border-radius: 6px; padding: 5px 14px; font-weight: 500; }
QFrame#shellWorkspaces QToolButton:hover { color: %(text)s; background-color: %(bg.raised)s; }
QFrame#shellWorkspaces QToolButton:checked { background-color: %(bg.selected)s; color: %(text)s; font-weight: 600; }
QFrame#shellWorkspaces[compact="true"] QToolButton { padding: 5px 8px; }
QToolButton#shellSearch { background-color: #141B27; border: 1px solid %(line.soft)s; color: %(text.faint)s; border-radius: 7px; padding: 5px 10px; text-align: left; }
QToolButton#shellSearch:hover { border-color: %(line)s; color: %(text.muted)s; }
QToolButton#shellExport { background-color: %(accent.button)s; color: #FFFFFF; border: none; border-radius: 7px; padding: 6px 14px; font-weight: 600; }
QToolButton#shellExport:hover { background-color: %(accent.hover)s; }
QToolButton#shellExport:pressed { background-color: %(accent.pressed)s; }
QToolButton#shellIconButton { background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 5px; }
QToolButton#shellIconButton:hover { background-color: %(bg.raised)s; }
QWidget#shellTopRight QToolButton { color: %(text.muted)s; }
QWidget#shellTopRight QProgressBar { background-color: %(bg.field)s; border: none; border-radius: 3px; }
QWidget#shellTopRight QProgressBar::chunk { background-color: %(accent)s; border-radius: 3px; }

/* ---------- library rail ---------- */
QToolBar#shellRail { background-color: %(bg.app)s; border: none; border-right: 1px solid %(line.soft)s; padding: 8px 6px; spacing: 4px; }
QToolBar#shellRail QToolButton { width: 46px; min-height: 44px; border: none; border-radius: 9px; color: %(text.faint)s; font-size: 8pt; font-weight: 600; padding: 4px 0 3px 0; }
QToolBar#shellRail QToolButton:hover { background-color: %(bg.raised)s; color: %(text.muted)s; }
QToolBar#shellRail QToolButton:checked { background-color: #1B2638; color: %(accent.soft)s; }
QToolBar#shellRail::separator { height: 1px; background: %(line)s; margin: 6px 10px; }

/* ---------- docks, tabs and titles ---------- */
QDockWidget QWidget#dockFilesContents, QWidget#dockTransitionsContents, QWidget#dockEmojisContents,
QWidget#dockEffectsContents, QWidget#dockCaptionContents, QWidget#dockPropertiesContents { background-color: %(bg.panel)s; }
QDockWidget QWidget#dockVideoContents { background-color: %(bg.sunken)s; }
QLabel#dock-title-label { color: %(text)s; font-weight: 600; }
QTabBar::tab { color: %(text.muted)s; }
QTabBar::tab:selected { color: %(text)s; }

/* ---------- fields ---------- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background-color: %(bg.field)s; color: %(text)s; border: 1px solid %(line)s; border-radius: 6px;
    selection-background-color: %(accent.button)s; selection-color: #FFFFFF; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus { border: 1px solid %(accent)s; }
QLineEdit#filesFilter, QLineEdit#effectsFilter, QLineEdit#transitionsFilter, QLineEdit#emojisFilter, QLineEdit#txtPropertyFilter {
    background-color: %(bg.field)s; border: 1px solid %(line)s; border-radius: 6px; padding: 4px 8px; min-height: 20px; }
QComboBox QAbstractItemView { background-color: %(bg.menu)s; color: %(text)s; border: 1px solid %(line.strong)s; selection-background-color: %(bg.selected)s; }
QCheckBox, QRadioButton { color: %(text)s; }

/* ---------- buttons ---------- */
QPushButton { background-color: %(bg.raised)s; color: %(text)s; border: 1px solid transparent; border-radius: 6px; padding: 6px 14px; }
QPushButton:hover { background-color: #2A3548; }
QPushButton:pressed { background-color: %(bg.selected)s; }
QPushButton:focus { border: 1px solid %(accent)s; }
QPushButton:disabled { background-color: %(bg.field)s; color: %(text.disabled)s; }
QPushButton:default, QPushButton[dialogRole="primary"] { background-color: %(accent.button)s; color: #FFFFFF; font-weight: 600; }
QPushButton:default:hover, QPushButton[dialogRole="primary"]:hover { background-color: %(accent.hover)s; }

/* ---------- lists ---------- */
QListView, QTreeView, QTableView { background-color: %(bg.panel)s; color: %(text)s; border: none; selection-background-color: %(accent.tint)s; selection-color: %(text)s; }
QListView::item:selected, QTreeView::item:selected { background-color: %(accent.tint)s; color: %(text)s; border-radius: 6px; }
QListView::item:hover, QTreeView::item:hover { background-color: %(bg.field)s; border-radius: 6px; }
QHeaderView::section { background-color: %(bg.panel)s; color: %(text.faint)s; border: none; border-bottom: 1px solid %(line.soft)s; padding: 4px 6px; }

/* ---------- toolbars inside panels ---------- */
QToolBar#filesToolbar QToolButton, QToolBar#effectsToolbar QToolButton, QToolBar#transitionsToolbar QToolButton {
    color: %(text.muted)s; background: transparent; border: 1px solid %(line)s; border-radius: 11px; padding: 1px 7px; margin: 1px 1px; }
QToolBar#filesToolbar QToolButton:checked, QToolBar#effectsToolbar QToolButton:checked, QToolBar#transitionsToolbar QToolButton:checked {
    color: %(text)s; background-color: %(bg.selected)s; border: 1px solid %(bg.selected)s; font-weight: 600; }
QWidget#shellChipRow { background: transparent; }
QTabBar#timelineTabs, QTabBar#pageSetTabs { background: transparent; }
QTabBar#timelineTabs::tab, QTabBar#pageSetTabs::tab { color: %(text.muted)s; background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 3px 10px; margin: 0px 1px; }
QTabBar#timelineTabs::tab:hover:!selected, QTabBar#pageSetTabs::tab:hover:!selected { background-color: %(bg.field)s; }
QTabBar#timelineTabs::tab:selected, QTabBar#pageSetTabs::tab:selected { color: %(text)s; background-color: %(bg.selected)s; border: 1px solid %(accent.edge)s; }
QToolBar#timelineToolbar QToolButton#timelineTabAdd { color: %(text.muted)s; background: transparent; border: 1px solid %(line)s; border-radius: 6px; padding: 2px 8px; }
QToolBar#timelineToolbar QToolButton#timelineTabAdd:hover { color: %(text)s; background-color: %(bg.field)s; }
QToolBar#timelineToolbar QToolButton#timelineTabAdd::menu-indicator { image: none; width: 0px; }
QToolButton#shellChip { color: %(text.muted)s; background: transparent; border: 1px solid %(line)s; border-radius: 11px; padding: 2px 9px; }
QToolButton#shellChip:hover { background-color: %(bg.field)s; }
QToolButton#shellChip:checked { color: %(text)s; background-color: %(bg.selected)s; border: 1px solid %(bg.selected)s; font-weight: 600; }

/* ---------- timeline toolbar ---------- */
QToolBar#timelineToolbar { background-color: %(bg.panel)s; border: none; border-bottom: 1px solid #1A2232; padding: 4px 8px; spacing: 6px; }
QToolBar#timelineToolbar QToolButton { color: %(text.muted)s; background: transparent; border: 1px solid %(line)s; border-radius: 6px; padding: 3px 8px; }
QToolBar#timelineToolbar QToolButton:hover { background-color: %(bg.raised)s; color: %(text)s; }
QToolBar#timelineToolbar QToolButton:checked { background-color: #1B2638; border: 1px solid %(accent.edge)s; color: %(accent.soft)s; }
QFrame#shellToolGroup { background-color: %(bg.sunken)s; border: 1px solid %(line.soft)s; border-radius: 8px; }
QFrame#shellToolGroup QToolButton { border: none; border-radius: 6px; padding: 3px 7px; color: %(text.muted)s; background: transparent; }
QFrame#shellToolGroup QToolButton:checked { background-color: %(bg.selected)s; color: %(text)s; font-weight: 600; }

/* ---------- viewer bar ---------- */
QToolBar#videoToolbar { background-color: %(bg.sunken)s; border: none; border-top: 1px solid #1A2232; padding: 4px 8px; }
QToolBar#videoToolbar QToolButton { color: %(text.muted)s; border: none; border-radius: 6px; padding: 4px; background: transparent; }
QToolBar#videoToolbar QToolButton:hover { background-color: %(bg.raised)s; }
QToolBar#videoToolbar QToolButton:checked { background-color: #1B2638; color: %(accent.soft)s; }
QToolBar#videoToolbar QCheckBox { color: %(text.muted)s; }
QLabel#shellTimecode { color: %(text)s; font-family: "%(mono)s"; font-size: 12pt; font-weight: 600; padding: 0 6px; }
QLabel#shellDuration { color: %(text.faint)s; font-family: "%(mono)s"; font-size: 9pt; }
QSlider#shellVolume::groove:horizontal { height: 3px; background: #2A3548; border-radius: 1px; }
QSlider#shellVolume::sub-page:horizontal { background: %(text.muted)s; border-radius: 1px; }
QSlider#shellVolume::handle:horizontal { width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; background: %(text)s; }

/* ---------- viewer header ---------- */
QWidget#shellViewerHeader { background-color: %(bg.sunken)s; border-bottom: 1px solid #1A2232; }
QLabel#shellViewerTitle { color: %(text)s; font-weight: 600; }
QWidget#shellViewerHeader QToolButton { color: %(text.muted)s; background: transparent; border: 1px solid %(line)s; border-radius: 6px; padding: 3px 8px; }
QWidget#shellViewerHeader QToolButton:hover { background-color: %(bg.raised)s; color: %(text)s; }
QWidget#shellViewerHeader QToolButton:checked { background-color: #1B2638; border-color: %(accent.edge)s; color: %(accent.soft)s; }
QWidget#shellViewerHeader QToolButton::menu-indicator { image: none; width: 0; }
QWidget#shellViewerHeader QCheckBox { color: %(text.muted)s; padding: 0 4px; }

/* ---------- library panel rows ---------- */
QLineEdit#shellLibrarySearch { margin: 2px 10px 6px 10px; }

/* ---------- export sidebar ---------- */
QFrame#shellExportSidebar { background: transparent; }
QLabel#shellExportHeading { color: %(text.muted)s; font-weight: 600; padding-top: 4px; }
QListWidget#shellExportPresets { background-color: %(bg.sunken)s; border: 1px solid %(line.soft)s; border-radius: 8px; padding: 4px; }
QListWidget#shellExportPresets::item { padding: 4px 8px; border-radius: 6px; color: %(text)s; }
QListWidget#shellExportPresets::item:selected { background-color: %(accent.tint)s; border: 1px solid %(accent)s; }
QLabel#shellExportEstimate { background-color: %(bg.field)s; border: 1px solid %(line)s; border-radius: 8px; padding: 8px 10px; color: %(text)s; }

QDialog#exportDialog QPushButton { min-width: 84px; }
QRadioButton::indicator { width: 14px; height: 14px; border-radius: 8px; border: 1px solid %(text.faint)s; background: %(bg.field)s; }
QRadioButton::indicator:checked { border: 4px solid %(accent)s; background: %(text)s; }

/* ---------- command palette ---------- */
QDialog#shellPalette { background-color: %(bg.menu)s; border: 1px solid %(line.strong)s; border-radius: 12px; }
QDialog#shellPalette QLineEdit { background-color: %(bg.field)s; border: 1px solid %(line)s; border-radius: 8px; padding: 8px 10px; font-size: 11pt; }
QDialog#shellPalette QListWidget { background: transparent; border: none; outline: none; }
QDialog#shellPalette QListWidget::item { padding: 7px 10px; border-radius: 6px; color: %(text)s; }
QDialog#shellPalette QListWidget::item:selected { background-color: %(bg.selected)s; }

/* ---------- scroll bars ---------- */
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #2A3548; border-radius: 4px; min-height: 30px; margin: 2px; }
QScrollBar::handle:vertical:hover { background: #34415A; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background: #2A3548; border-radius: 4px; min-width: 30px; margin: 2px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
"""
    return qss % c
