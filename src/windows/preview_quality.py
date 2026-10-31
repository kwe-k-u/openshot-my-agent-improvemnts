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

LEVELS = (("Full quality", 1.0, "Sharpest picture, slowest on heavy clips"),
          ("Half resolution", 0.5, "Four times fewer pixels to draw"),
          ("Quarter resolution", 0.25, "Sixteen times fewer pixels: fastest, softer picture"))
MIN_SIDE = 96    # never render the preview smaller than this

state = {"factor": 1.0, "auto_optimize": False}
_listeners = []


def _path():
    return os.environ.get("OPENSHOT_PREVIEW_QUALITY") or os.path.join(info.USER_PATH, "preview_quality.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as handle:
            saved = json.load(handle)
        if saved.get("factor") in [level[1] for level in LEVELS]:
            state["factor"] = float(saved["factor"])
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


def factor():
    return state["factor"]


def scaled(width, height):
    """The size to render the preview at, given the size of the preview widget."""
    k = state["factor"]
    if k >= 1.0:
        return width, height
    smallest = min(width, height) or 1
    k = max(k, min(1.0, MIN_SIDE / float(smallest)))
    return max(1, round(width * k)), max(1, round(height * k))


def set_factor(value):
    if state["factor"] == value:
        return
    state["factor"] = float(value)
    save()
    for listener in list(_listeners):
        listener()


def set_auto_optimize(on):
    state["auto_optimize"] = bool(on)
    save()


def add_listener(listener):
    _listeners.append(listener)


def label():
    for name, k, _tip in LEVELS:
        if k == state["factor"]:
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
    for name, k, tip in LEVELS:
        action = menu.addAction(name)
        action.setCheckable(True)
        action.setToolTip(tip)
        action.setChecked(state["factor"] == k)
        action.triggered.connect(lambda _checked=False, value=k: set_factor(value))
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
