"""
 @file
 @brief The revamped editor shell: one-row top bar with workspaces, a library rail, a docked inspector with
        tabs, a labelled timeline toolbar, a viewer bar with timecode / in-out / volume, a command palette and
        reorganised menus. Installed once at the end of MainWindow.__init__ (see install()).
"""

from qt_api import QAction, QFrame, QHBoxLayout, QKeySequence, QObject, QShortcut, QTimer, QToolButton, Qt, QSize

from classes.app import get_app
from classes.logger import log
from themes.cosmic.tokens import t
from . import icons, menus, panels
from .palette import CommandPalette
from .rail import LibraryRail
from .topbar import TopBar
from .viewer import ViewerBar
from .workspaces import Workspaces, saved_workspace, save_workspace


class Shell(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        window.shell = self
        self.palette = None
        _ = get_app()._tr

        # The old top toolbar is replaced by the top bar; keep it empty and hidden.
        window.studio_toolbar_settings = lambda: []
        theme = get_app().theme_manager.get_current_theme() if get_app().theme_manager else None
        if theme is not None:
            try:
                theme.set_toolbar_buttons(window.toolBar, settings=[])
            except Exception:    # pylint: disable=broad-except
                log.debug("Could not clear the old toolbar", exc_info=True)
        window.toolBar.hide()
        window.toolBar.toggleViewAction().setVisible(False)

        self._rename_docks()
        panels.tidy(window)
        self.rail = LibraryRail(window, self)
        self.viewer = ViewerBar(window, self)
        window.shell_viewer = self.viewer
        self.topbar = TopBar(window, self)
        self.workspaces = Workspaces(window, self)
        self.timeline_tools = TimelineTools(window, self)
        window.shell_timeline_tools = self.timeline_tools
        menus.build(window, self)
        timeline_menu = getattr(window, "menuTimeline", None)
        if timeline_menu is not None:
            timeline_menu.addSeparator()
            for action in (self.viewer.actionMarkIn, self.viewer.actionMarkOut, self.viewer.actionClearInOut,
                           self.viewer.actionLoop):
                timeline_menu.addAction(action)

        self.palette_shortcut = QShortcut(QKeySequence("Ctrl+Shift+P"), window)
        self.palette_shortcut.setContext(Qt.WindowShortcut)
        self.palette_shortcut.activated.connect(self.show_palette)

        # Rebuild the viewer and timeline toolbars in the new arrangement
        if theme is not None:
            self.rebuild_toolbars(theme)
        window.ThemeChangedSignal.connect(lambda theme_obj=None: QTimer.singleShot(0, self._after_theme))

        # Startup and "Expand" use the workspaces instead of the old studio layout
        window._restore_saved_window_state = self._restore_saved_window_state
        window._apply_studio_layout = self._apply_studio_layout
        for dock in self.rail.docks():
            dock.visibilityChanged.connect(lambda *_a: QTimer.singleShot(0, self.rail.sync))

        # Audio Levels opened next to the inspector tabs gets a short strip, not half the column
        levels = getattr(window, "dockAudio", None)
        if levels is not None:
            levels.visibilityChanged.connect(lambda visible: visible and QTimer.singleShot(0, self._fit_levels))

        # Remember finished projects (exported / sent) so startup can reopen an unfinished one
        try:
            from classes import smart_startup
            smart_startup.install(window)
        except Exception:    # pylint: disable=broad-except
            log.error("Smart startup could not start", exc_info=True)

        # Magnetic tracks close their gaps after every change
        try:
            from classes.track_audio import MagnetWatcher
            window.magnet_watcher = MagnetWatcher(get_app())
        except Exception:    # pylint: disable=broad-except
            log.error("The track magnet could not start", exc_info=True)

    def _fit_levels(self):
        w = self.window
        levels = getattr(w, "dockAudio", None)
        if levels is None or levels.isFloating() or not levels.isVisible():
            return
        if w.dockWidgetArea(levels) != Qt.RightDockWidgetArea:
            return
        tabbed = w.tabifiedDockWidgets(levels)
        if any(d.isVisible() for d in tabbed):
            return
        try:
            w.resizeDocks([levels], [170], Qt.Vertical)
        except Exception:    # pylint: disable=broad-except
            log.debug("Could not size the Audio Levels panel", exc_info=True)

    # ------------------------------------------------------------------ setup helpers
    def _rename_docks(self):
        _ = get_app()._tr
        w = self.window
        for attr, title in (("dockFiles", _("Media")), ("dockProperties", _("Inspector")),
                            ("dockEmojis", _("Stickers"))):
            dock = getattr(w, attr, None)
            if dock is not None:
                dock.setWindowTitle(title)
        templates = w._ensure_templates_dock()
        templates.setWindowTitle(_("Titles"))

    def rebuild_toolbars(self, theme):
        w = self.window
        try:
            theme.set_toolbar_buttons(w.videoToolbar, icon_size=20, settings=[
                {"expand": True},
                {"action": w.actionJumpStart, "icon": "themes/cosmic/images/tool-media-skip-back.svg", "style": Qt.ToolButtonIconOnly},
                {"action": w.actionRewind, "icon": "themes/cosmic/images/tool-media-rewind.svg", "style": Qt.ToolButtonIconOnly},
                {"action": w.actionPlay, "icon": "themes/cosmic/images/tool-media-play.svg", "style": Qt.ToolButtonIconOnly},
                {"action": w.actionFastForward, "icon": "themes/cosmic/images/tool-media-forward.svg", "style": Qt.ToolButtonIconOnly},
                {"action": w.actionJumpEnd, "icon": "themes/cosmic/images/tool-media-skip-forward.svg", "style": Qt.ToolButtonIconOnly},
                {"expand": True}])
            self.timeline_tools.build(theme)
        except Exception:    # pylint: disable=broad-except
            log.error("Could not rebuild the viewer / timeline toolbars", exc_info=True)

    def _after_theme(self):
        theme = get_app().theme_manager.get_current_theme()
        self.window.toolBar.hide()
        if theme is not None:
            self.rebuild_toolbars(theme)

    # ------------------------------------------------------------------ workspaces
    def set_workspace(self, key, force=False):
        if key == self.workspaces.current and not force and key != "thumbnail":
            self.topbar.set_checked(key)
            return
        self.window.video_expanded = False
        if hasattr(self.window, "actionExpandVideo"):
            self.window.actionExpandVideo.setChecked(False)
        self.workspaces.apply(key)
        self.topbar.set_checked(key)
        save_workspace(key)

    def _restore_saved_window_state(self):
        if getattr(self.window, "_restored_saved_window", False):
            return
        self.window._restored_saved_window = True
        self.set_workspace(saved_workspace(), force=True)
        # The window may still be settling (maximise, DPI); size the panels again once it has
        QTimer.singleShot(1500, lambda: self.workspaces.last_sizes and self.workspaces._resize(self.workspaces.last_sizes))

    def _apply_studio_layout(self, expanded=False):
        current = self.workspaces.current or "edit"
        if current == "thumbnail":
            current = "edit"
        self.workspaces.apply(current, expanded=expanded)
        self.topbar.set_checked(current)

    # ------------------------------------------------------------------ helpers used by menus
    def show_palette(self):
        if self.palette is None:
            self.palette = CommandPalette(self.window)
        self.palette.open()

    def open_library(self, key):
        if self.workspaces.current not in ("edit", "audio", "captions"):
            self.set_workspace("edit")
        self.rail.show(key)

    def focus_inspector(self, section):
        w = self.window
        if section == "colour":
            if self.workspaces.current not in ("edit", "colour"):
                self.set_workspace("edit")
            dock = w._ensure_color_dock()
            dock.show()
            dock.raise_()
            return
        if self.workspaces.current != "edit":
            self.set_workspace("edit")
        w.dockProperties.show()
        w.dockProperties.raise_()
        panel = getattr(w, "inspectorPanel", None)
        jump = getattr(panel, "scroll_to_section", None)
        if callable(jump):
            jump(section)


class TimelineTools(QObject):
    """Timeline toolbar: Add Track, Undo/Redo, labelled tool modes, Snap / Auto keys, markers, timeline tabs, zoom."""

    def __init__(self, window, shell):
        super().__init__(window)
        self.window, self.shell = window, shell
        _ = get_app()._tr
        w = window
        self.actionSelectTool = QAction(icons.icon("select", t("text.muted"), t("text")), _("Select"), w)
        self.actionSelectTool.setObjectName("actionSelectTool")
        self.actionSelectTool.setCheckable(True)
        self.actionSelectTool.setToolTip(_("Select and move clips (Esc)"))
        self.actionSelectTool.triggered.connect(self.select_tool)
        w.actionSelectTool = self.actionSelectTool
        self.group = QFrame(w)
        self.group.setObjectName("shellToolGroup")
        row = QHBoxLayout(self.group)
        row.setContentsMargins(2, 2, 2, 2)
        row.setSpacing(2)
        self.tool_buttons = []
        specs = ((self.actionSelectTool, _("Select"), "select"),
                 (w.actionRazorTool, _("Razor"), "razor"),
                 (w.actionTimingTool, _("Timing"), "timing"),
                 (getattr(w, "actionDirectText", None), _("Text"), "text"))
        for action, label, icon_name in specs:
            if action is None:
                continue
            action.setIcon(icons.icon(icon_name, t("text.muted"), t("text")))
            action.setIconText(label)
            button = QToolButton(self.group)
            button.setDefaultAction(action)
            button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            button.setIconSize(QSize(14, 14))
            row.addWidget(button)
            self.tool_buttons.append(button)
        for action in (w.actionRazorTool, w.actionTimingTool):
            action.toggled.connect(lambda *_a: self.sync())
        self.sync()
        self._compact = None
        w.timelineToolbar.installEventFilter(self)

    def eventFilter(self, obj, event):
        from qt_api import QEvent
        if event.type() in (QEvent.Resize, QEvent.Show):
            self.adapt(obj.width())
        return False

    def adapt(self, width):
        """Labels where there is room; icons only on narrow windows, so Fit and zoom stay reachable."""
        w = self.window
        level = 0 if width >= 1500 else (1 if width >= 1200 else 2)
        if level == self._compact:
            return
        self._compact = level
        beside, only = Qt.ToolButtonTextBesideIcon, Qt.ToolButtonIconOnly
        for action in (w.actionSnappingTool, w.actionAutoKeyframes, w.actionAddMarker, w.actionAddTrack,
                       getattr(w, "actionFitToClips", None), getattr(w, "actionExpandTimeline", None)):
            if action is None:
                continue
            button = w.timelineToolbar.widgetForAction(action)
            if button is not None:
                button.setToolButtonStyle(beside if level == 0 else only)
        for button in self.tool_buttons:
            button.setToolButtonStyle(beside if level < 2 else only)
        # A narrow timeline (the viewer takes the right-hand column): drop what can be done another way, so the
        # tools, zoom buttons, Fit and Expand all stay in view
        narrow = level == 2
        for action in (w.actionPreviousMarker, w.actionNextMarker):
            button = w.timelineToolbar.widgetForAction(action)
            if button is not None:
                # (the toolbar shows a hidden button again when it lays out, so squeeze it to nothing instead)
                button.setMaximumWidth(0 if narrow else 16777215)
        w.sliderZoomWidget.setMinimumWidth(0 if narrow else 120)
        w.sliderZoomWidget.setMaximumWidth(0 if narrow else 200)
        tabs = getattr(w, "timeline_tabs", None)
        if tabs is not None:
            tabs.setMaximumWidth(96 if narrow else 16777215)

    def select_tool(self, checked=True):
        w = self.window
        for action in (w.actionRazorTool, w.actionTimingTool):
            if action.isChecked():
                action.trigger()
        self.sync()

    def sync(self):
        w = self.window
        busy = w.actionRazorTool.isChecked() or w.actionTimingTool.isChecked()
        self.actionSelectTool.setChecked(not busy)

    def build(self, theme):
        w = self.window
        icon = lambda name: icons.icon(name, t("text.muted"), t("accent.soft"))
        w.actionSnappingTool.setIcon(icon("snap"))
        w.actionSnappingTool.setIconText(get_app()._tr("Snap"))
        w.actionAutoKeyframes.setIcon(icon("keys"))
        w.actionAutoKeyframes.setIconText(get_app()._tr("Auto keys"))
        w.actionAddMarker.setIcon(icon("marker"))
        w.actionAddMarker.setIconText(get_app()._tr("Marker"))
        w.actionPreviousMarker.setIcon(icon("prev"))
        w.actionNextMarker.setIcon(icon("next"))
        w.actionAddTrack.setIcon(icon("add_track"))
        w.actionAddTrack.setIconText(get_app()._tr("Track"))
        w.actionUndo.setIcon(icon("undo"))
        w.actionRedo.setIcon(icon("redo"))
        w.actionCenterOnPlayhead.setIcon(icon("center"))
        w.actionTimelineZoomIn.setIcon(icon("zoom_in"))
        w.actionTimelineZoomOut.setIcon(icon("zoom_out"))
        if hasattr(w, "actionFitToClips"):
            w.actionFitToClips.setIcon(icon("fit"))
        beside, only = Qt.ToolButtonTextBesideIcon, Qt.ToolButtonIconOnly
        settings = [
            {"action": w.actionAddTrack, "style": beside},
            {"divide": True},
            {"widget": self.group},
            {"divide": True},
            {"action": w.actionSnappingTool, "style": beside},
            {"action": w.actionAutoKeyframes, "style": beside},
            {"divide": True},
            {"action": w.actionAddMarker, "style": beside},
            {"action": w.actionPreviousMarker, "style": only},
            {"action": w.actionNextMarker, "style": only},
        ]
        tabs = getattr(w, "timeline_tabs", None)
        if tabs is not None:
            settings.append({"widget": tabs})
        settings.append({"expand": True})
        settings += [{"action": w.actionTimelineZoomOut, "style": only},
                     {"widget": w.sliderZoomWidget},
                     {"action": w.actionTimelineZoomIn, "style": only}]
        if hasattr(w, "actionFitToClips"):
            settings.append({"action": w.actionFitToClips, "style": beside})
        if hasattr(w, "actionExpandTimeline"):
            # first, so it stays reachable when the timeline is narrow
            w.actionExpandTimeline.setIcon(icon("expand_timeline"))
            w.actionExpandTimeline.setIconText(get_app()._tr("Expand"))
            settings[:0] = [{"action": w.actionExpandTimeline, "style": beside}, {"divide": True}]
        theme.set_toolbar_buttons(w.timelineToolbar, icon_size=14, settings=settings)
        w.sliderZoomWidget.setMinimumWidth(120)
        w.sliderZoomWidget.setMaximumWidth(200)
        self._compact = None
        self.adapt(w.timelineToolbar.width())
        self.sync()


def install(window):
    try:
        return Shell(window)
    except Exception:    # pylint: disable=broad-except
        log.error("Could not install the new editor shell", exc_info=True)
        return None
