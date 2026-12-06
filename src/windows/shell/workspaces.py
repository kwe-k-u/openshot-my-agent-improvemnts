"""
 @file
 @brief Workspaces: Edit, Colour, Audio, Captions and Thumbnail. Each arranges the same panels for one job.

 Edit:     library (rail) left | viewer centre | inspector tabs (Inspector, Colour, Audio) right | timeline below
 Colour:   scopes left | viewer | colour panel + wheels right | timeline below
 Audio:    library left | viewer | audio tools + levels right | timeline below
 Captions: library left | viewer | caption editor + audio tools right | timeline below
"""

from qt_api import QCoreApplication, QTabWidget, QTimer, Qt

from classes.app import get_app
from classes.logger import log

ORDER = ("edit", "colour", "audio", "captions", "thumbnail")


def _inspector_group(window):
    return [window.dockProperties, window._ensure_color_dock(), window._ensure_audio_dock()]


def timeline_wide(window):
    return bool(getattr(window, "timeline_wide", False))


def _set_corners(window):
    """The viewer (right area) runs the full height; the library stops above the timeline, which spans the rest.
    With the timeline expanded it takes the bottom right corner too and spans the full width."""
    window.setCorner(Qt.TopLeftCorner, Qt.LeftDockWidgetArea)
    window.setCorner(Qt.TopRightCorner, Qt.RightDockWidgetArea)
    window.setCorner(Qt.BottomLeftCorner, Qt.BottomDockWidgetArea)
    window.setCorner(Qt.BottomRightCorner, Qt.BottomDockWidgetArea if timeline_wide(window) else Qt.RightDockWidgetArea)


def _tab_group(window, area, docks):
    for dock in docks:
        window.addDockWidget(area, dock)
    for dock in docks[1:]:
        window.tabifyDockWidget(docks[0], dock)


def _hide_everything_else(window, keep):
    for dock in window.getDocks():
        if dock not in keep and window.dockWidgetArea(dock) != Qt.NoDockWidgetArea and dock.isVisible():
            dock.hide()


class Workspaces:
    def __init__(self, window, shell):
        self.window, self.shell = window, shell
        self.current = None
        self.last_sizes = None

    # ------------------------------------------------------------------ public
    def apply(self, key, expanded=False):
        window = self.window
        if key == "thumbnail":
            self.current = key
            window.set_ui_mode("thumbnail")
            return
        if getattr(window, "ui_mode", "video") == "thumbnail":
            window.set_ui_mode("video")
        builder = getattr(self, "_build_" + key, None)
        if builder is None:
            key, builder = "edit", self._build_edit
        self.current = key
        window._studio_applying = True
        try:
            window.removeDocks()
            window.floatDocks(False)
            _set_corners(window)
            keep, sizes = builder(expanded)
            _hide_everything_else(window, keep)
            for area in (Qt.LeftDockWidgetArea, Qt.RightDockWidgetArea, Qt.TopDockWidgetArea, Qt.BottomDockWidgetArea):
                window.setTabPosition(area, QTabWidget.North)
        except Exception:    # pylint: disable=broad-except
            log.error("Could not apply the %s workspace", key, exc_info=True)
            sizes = None
        finally:
            window._studio_applying = False
        window.toolBar.hide()
        QCoreApplication.processEvents()
        window.style_dock_widgets()
        self.last_sizes = sizes
        if sizes:
            QTimer.singleShot(0, lambda: self._resize(sizes))
            QTimer.singleShot(350, lambda: self._resize(sizes))
        self.shell.rail.sync()

    # ------------------------------------------------------------------ layouts
    def _common(self, right_docks, left_docks=None, rail=True, expanded=False):
        window = self.window
        rail_obj = self.shell.rail
        rail_obj.setVisible(rail)
        keep = []
        if left_docks is None and rail:
            left_docks = rail_obj.docks()
        if left_docks:
            _tab_group(window, Qt.LeftDockWidgetArea, left_docks)
        window.addDockWidget(Qt.RightDockWidgetArea, window.dockVideo)
        if right_docks:
            _tab_group(window, Qt.TopDockWidgetArea, right_docks)
        window.addDockWidget(Qt.BottomDockWidgetArea, window.dockTimeline)
        shown = [window.dockVideo, window.dockTimeline] + list(right_docks or [])
        window.showDocks(shown)
        keep += shown
        if rail and left_docks:
            library = rail_obj.dock(rail_obj.current) or left_docks[0]
            if expanded:
                for dock in left_docks:
                    dock.hide()
            else:
                window.showDocks([library])
                for dock in left_docks:
                    if dock is not library:
                        dock.hide()
                keep.append(library)
        elif left_docks:
            window.showDocks(left_docks)
            keep += left_docks
        if right_docks:
            right_docks[0].raise_()
        return keep

    def _build_edit(self, expanded=False):
        window = self.window
        group = _inspector_group(window)
        keep = self._common(group, expanded=expanded)
        window.dockProperties.raise_()
        if expanded:
            for dock in group:
                dock.hide()
        return keep, {"left": 330, "video": 580, "timeline": 0.40}

    def _build_colour(self, expanded=False):
        window = self.window
        scopes = [window.dockLumaWaveform, window.dockVectorscope, window.dockHistogram]
        right = [window._ensure_color_dock()]
        wheels = getattr(getattr(window, "propertyTableView", None), "color_grade_wheels_dock", None)
        window.addDockWidget(Qt.LeftDockWidgetArea, scopes[0])
        for previous, dock in zip(scopes, scopes[1:]):
            window.addDockWidget(Qt.LeftDockWidgetArea, dock)
            window.splitDockWidget(previous, dock, Qt.Vertical)
        window.showDocks(scopes)
        keep = self._common(right, left_docks=[], rail=False)
        if wheels is not None:
            window.addDockWidget(Qt.TopDockWidgetArea, wheels)
            window.tabifyDockWidget(right[0], wheels)
            window.showDocks([wheels])
            keep.append(wheels)
        from .clip_strip import ensure_dock
        strip = ensure_dock(window)
        window.addDockWidget(Qt.BottomDockWidgetArea, strip)
        window.tabifyDockWidget(window.dockTimeline, strip)
        window.showDocks([strip])
        strip.raise_()
        keep.append(strip)
        right[0].raise_()
        window.setCorner(Qt.BottomLeftCorner, Qt.LeftDockWidgetArea)   # scopes run the full height
        if timeline_wide(window):
            window.setCorner(Qt.BottomRightCorner, Qt.BottomDockWidgetArea)
        return keep + scopes, {"left": 300, "video": 520, "timeline": 0.26}

    def _build_audio(self, expanded=False):
        window = self.window
        tools = window._ensure_audio_dock()
        keep = self._common([tools])
        window.addDockWidget(Qt.TopDockWidgetArea, window.dockAudio)
        window.splitDockWidget(tools, window.dockAudio, Qt.Horizontal)
        window.showDocks([window.dockAudio])
        tools.raise_()
        return keep + [window.dockAudio], {"left": 330, "video": 540, "timeline": 0.42}

    def _build_captions(self, expanded=False):
        window = self.window
        right = [window.dockCaptionEditor, window._ensure_audio_dock()]
        keep = self._common(right)
        window.dockCaptionEditor.raise_()
        return keep, {"left": 330, "video": 540, "timeline": 0.38}

    # ------------------------------------------------------------------ sizes
    def _resize(self, sizes):
        window = self.window
        try:
            width, height = max(window.width(), 1), max(window.height(), 1)

            def first(area):
                return next((d for d in window.getDocks() if d.isVisible() and not d.isFloating()
                             and window.dockWidgetArea(d) == area), None)
            left, top = first(Qt.LeftDockWidgetArea), first(Qt.TopDockWidgetArea)
            video = window.dockVideo
            docks, widths = [], []
            if left is not None and sizes.get("left"):
                docks.append(left)
                widths.append(int(sizes["left"]))
            if video.isVisible() and sizes.get("video"):
                docks.append(video)
                widths.append(int(min(sizes["video"], width * 0.45)))
            if len(docks) > 1 or (docks and top is None):
                window.resizeDocks(docks, widths, Qt.Horizontal)
            elif docks and top is not None:
                window.resizeDocks(docks + [top], widths + [max(200, width - sum(widths))], Qt.Horizontal)
            if sizes.get("timeline"):
                below = int(height * sizes["timeline"])
                if top is not None:
                    window.resizeDocks([top, window.dockTimeline], [max(150, height - below), below], Qt.Vertical)
                else:
                    window.resizeDocks([window.dockTimeline], [below], Qt.Vertical)
        except Exception:    # pylint: disable=broad-except
            log.debug("Workspace resize skipped", exc_info=True)


def saved_workspace():
    try:
        value = get_app().get_settings().get("shell-workspace")
    except Exception:    # pylint: disable=broad-except
        value = None
    return value if value in ORDER and value != "thumbnail" else "edit"


def save_workspace(key):
    if key == "thumbnail":
        return
    try:
        get_app().get_settings().set("shell-workspace", key)
    except Exception:    # pylint: disable=broad-except
        pass
