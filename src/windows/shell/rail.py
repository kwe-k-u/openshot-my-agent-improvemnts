"""
 @file
 @brief The library rail: a column of icons on the left that switches the one library panel
        (Media, Effects, Transitions, Titles, Stickers) and opens AI generation.
"""

from qt_api import QAction, QActionGroup, QObject, QToolBar, Qt, QSize

from classes.app import get_app
from themes.cosmic.tokens import t
from . import icons

# key, label, icon, dock attribute (or callable name on the window)
ENTRIES = (
    ("media", "Media", "media", "dockFiles"),
    ("effects", "Effects", "effects", "dockEffects"),
    ("transitions", "Trans.", "transitions", "dockTransitions"),
    ("titles", "Titles", "templates", "_ensure_templates_dock"),
    ("stickers", "Stickers", "stickers", "dockEmojis"),
)
TOOLTIPS = {"media": "Media: your imported files (Shift+1)", "effects": "Effects (Shift+8)",
            "transitions": "Transitions (Shift+7)", "titles": "Title templates and text styles",
            "stickers": "Stickers and emoji (Shift+9)"}


class LibraryRail(QObject):
    def __init__(self, window, shell):
        super().__init__(window)
        self.window, self.shell = window, shell
        _ = get_app()._tr
        self.bar = QToolBar(_("Library"), window)
        self.bar.setObjectName("shellRail")
        self.bar.setOrientation(Qt.Vertical)
        self.bar.setMovable(False)
        self.bar.setFloatable(False)
        self.bar.setIconSize(QSize(20, 20))
        self.bar.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.bar.toggleViewAction().setVisible(False)
        self.group = QActionGroup(self)
        self.group.setExclusive(False)   # clicking the open panel again collapses it
        self.actions = {}
        for key, label, icon_name, _dock in ENTRIES:
            action = QAction(icons.icon(icon_name, t("text.faint"), t("accent.soft"), size=20), _(label), self)
            action.setObjectName("actionRail" + key.title())
            action.setCheckable(True)
            action.setToolTip(_(TOOLTIPS[key]))
            action.triggered.connect(lambda checked=False, k=key: self.toggle(k))
            self.group.addAction(action)
            self.bar.addAction(action)
            self.actions[key] = action
        generate = getattr(window, "actionGenerate", None) or getattr(window, "actionAIGenerate", None)
        if generate is not None:
            self.bar.addSeparator()
            proxy = QAction(icons.icon("generate", t("text.faint"), t("accent.soft"), size=20), _("Generate"), self)
            proxy.setToolTip(generate.toolTip() or _("Generate media with AI"))
            proxy.triggered.connect(lambda checked=False: generate.trigger())
            self.bar.addAction(proxy)
        window.addToolBar(Qt.LeftToolBarArea, self.bar)
        self.current = self._setting() or "media"

    # ---- docks
    def dock(self, key):
        for k, _label, _icon, attr in ENTRIES:
            if k == key:
                value = getattr(self.window, attr, None)
                return value() if callable(value) else value
        return None

    def docks(self):
        return [d for d in (self.dock(k) for k, *_rest in ENTRIES) if d is not None]

    def key_for(self, dock):
        for key, *_rest in ENTRIES:
            if self.dock(key) is dock:
                return key
        return None

    # ---- switching
    def toggle(self, key):
        dock = self.dock(key)
        if dock is None:
            return
        if key == self.current and dock.isVisible():
            self.collapse()
            return
        self.show(key)

    def show(self, key):
        dock = self.dock(key)
        if dock is None:
            return
        self.current = key
        self._save(key)
        window = self.window
        area = Qt.LeftDockWidgetArea
        if window.dockWidgetArea(dock) == Qt.NoDockWidgetArea:
            window.addDockWidget(area, dock)
        for other in self.docks():
            if other is not dock and other.isVisible() and window.dockWidgetArea(other) == window.dockWidgetArea(dock):
                other.hide()
        dock.show()
        dock.raise_()
        self.sync()

    def collapse(self):
        for dock in self.docks():
            if dock.isVisible():
                dock.hide()
        self.sync()

    def sync(self):
        for key, action in self.actions.items():
            dock = self.dock(key)
            action.setChecked(bool(dock is not None and dock.isVisible()))

    def setVisible(self, visible):
        self.bar.setVisible(visible)

    # ---- settings
    def _setting(self):
        try:
            return get_app().get_settings().get("shell-library")
        except Exception:    # pylint: disable=broad-except
            return None

    def _save(self, key):
        try:
            get_app().get_settings().set("shell-library", key)
        except Exception:    # pylint: disable=broad-except
            pass
