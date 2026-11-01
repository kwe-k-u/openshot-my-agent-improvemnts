"""
 @file
 @brief Preview quality: render the preview at a fraction of its size so editing and playback stay smooth

 The preview is drawn by libopenshot at the size of the preview widget. At "Half" or "Quarter" it renders 4 or 16
 times fewer pixels and the picture is stretched to the widget, which makes heavy clips and effects play smoothly.
 Exports always use the full project size. The choice is remembered. "Optimize" builds small proxy copies of the
 videos for even smoother playback, using the editor's existing proxy service.
"""

import json
import os

from qt_api import QtCore, QtWidgets

from classes import info
from classes.logger import log

# (menu text, short side of the preview in pixels or 0 for "as large as the preview window", tooltip)
LEVELS = (("Full (window size)", 0, "Sharpest picture, slowest on heavy clips"),
          ("1080p", 1080, "1920 x 1080 for a landscape project"),
          ("720p", 720, "1280 x 720 for a landscape project"),
          ("540p", 540, "960 x 540 for a landscape project"),
          ("480p", 480, "854 x 480 for a landscape project"),
          ("360p", 360, "640 x 360 for a landscape project"),
          ("240p", 240, "426 x 240: fastest for heavy clips, soft picture"),
          ("144p", 144, "256 x 144: draft quality"))
MIN_SIDE = 96    # never render the preview smaller than this

state = {"height": 0, "auto_optimize": False}
_listeners = []


def _path():
    return os.environ.get("OPENSHOT_PREVIEW_QUALITY") or os.path.join(info.USER_PATH, "preview_quality.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as handle:
            saved = json.load(handle)
        if saved.get("height") in [level[1] for level in LEVELS]:
            state["height"] = int(saved["height"])
        elif saved.get("factor") in (0.5, 0.25):    # older settings: Half / Quarter
            state["height"] = 540 if saved["factor"] == 0.5 else 270
            state["height"] = min((level[1] for level in LEVELS if level[1]), key=lambda v: abs(v - state["height"]))
        state["auto_optimize"] = bool(saved.get("auto_optimize", False))
    except (OSError, ValueError, AttributeError):
        pass


def save():
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path(), "w", encoding="utf-8") as handle:
            json.dump(state, handle)
    except OSError:
        log.warning("Could not save the preview quality", exc_info=True)


def target_height():
    return state["height"]


def scaled(width, height):
    """The size to render the preview at, given the size of the preview widget.

    A level such as 720p fixes the short side of the picture (the height of a landscape project, the width of a
    portrait one). It never renders more pixels than the preview widget has."""
    target = state["height"]
    smallest = min(width, height) or 1
    if target <= 0 or target >= smallest:
        return width, height
    k = max(target, MIN_SIDE) / float(smallest)
    return max(1, round(width * k)), max(1, round(height * k))


def set_height(value):
    if state["height"] == value:
        return
    state["height"] = int(value)
    save()
    for listener in list(_listeners):
        listener()


def set_auto_optimize(on):
    state["auto_optimize"] = bool(on)
    save()


def add_listener(listener):
    _listeners.append(listener)


def label():
    for name, value, _tip in LEVELS:
        if value == state["height"]:
            return name
    return LEVELS[0][0]


def optimize_all(window):
    """Queue proxy copies for every video in the project that is large enough to benefit."""
    from classes.query import File
    service = getattr(window, "proxy_service", None)
    if service is None:
        return 0
    files = [f for f in File.filter() if (f.data.get("media_type") == "video" and int(f.data.get("width") or 0) > 1280
                                          and not f.data.get("proxy_reader"))]
    if files:
        service.create_for_files(files)
    return len(files)


class AutoOptimize:
    """Optional: queue a proxy for every large video as soon as it is imported."""

    def __init__(self, window):
        self.window = window
        self.pending = []
        from classes.app import get_app
        from classes.updates import UpdateInterface

        class Listener(UpdateInterface):
            def changed(listener, action):    # pylint: disable=no-self-argument
                self.changed(action)
        self.listener = Listener()
        get_app().updates.add_listener(self.listener)
        self.timer = QtCore.QTimer(window)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.flush)

    def changed(self, action):
        if not state["auto_optimize"] or action.type != "insert" or not action.key or action.key[0] != "files":
            return
        values = action.values if isinstance(action.values, dict) else {}
        file_id = values.get("id")
        if file_id:
            self.pending.append(file_id)
            self.timer.start(1500)    # let the import finish first

    def flush(self):
        from classes.query import File
        files = [File.get(id=i) for i in self.pending]
        self.pending = []
        files = [f for f in files if f and f.data.get("media_type") == "video" and int(f.data.get("width") or 0) > 1280
                 and not f.data.get("proxy_reader")]
        if files and getattr(self.window, "proxy_service", None):
            self.window.proxy_service.create_for_files(files)


def build_menu(button, window):
    menu = QtWidgets.QMenu(button)
    group = QtGui_ActionGroup(menu)
    for name, height, tip in LEVELS:
        action = menu.addAction(name)
        action.setCheckable(True)
        action.setToolTip(tip)
        action.setChecked(state["height"] == height)
        action.triggered.connect(lambda _checked=False, value=height: set_height(value))
        group.addAction(action)
    menu.addSeparator()
    optimize = menu.addAction("Optimize large videos now (proxies)")
    optimize.setToolTip("Makes small copies of big videos so they play smoothly. Exports still use the originals.")
    optimize.triggered.connect(lambda: window.statusBar.showMessage(
        "Optimizing %d video(s) for smooth playback..." % optimize_all(window), 5000))
    auto = menu.addAction("Optimize new videos automatically")
    auto.setCheckable(True)
    auto.setChecked(state["auto_optimize"])
    auto.toggled.connect(set_auto_optimize)
    return menu


def QtGui_ActionGroup(parent):
    from qt_api import QtGui
    return QtGui.QActionGroup(parent) if hasattr(QtGui, "QActionGroup") else QtWidgets.QActionGroup(parent)


load()
