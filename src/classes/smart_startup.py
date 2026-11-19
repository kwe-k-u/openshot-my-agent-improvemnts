"""
 @file
 @brief Smart startup: reopen the last project when it isn't finished.

 A project counts as finished once its timeline has been exported, or an export of it has been sent with
 LocalSend, and it hasn't been edited since. When the editor starts without a project to open (and there's no
 crash backup to recover), the most recent project is opened again if it isn't finished; otherwise the editor
 starts with a new project as before. Preferences > General > "Reopen an unfinished project on startup".

 What is finished is kept in USER_PATH/project_status.json, keyed by project file path.
"""

import json
import os
import time

from classes.app import get_app
from classes.logger import log
from classes.updates import UpdateInterface

SETTING = "reopen-unfinished-project"
# Project keys that change without the timeline changing (export settings, undo history bookkeeping)
IGNORED_KEYS = {"export_settings", "export_path", "history"}
SETTLE_SECONDS = 4.0     # changes made automatically just after a project opens don't count as edits


def _path():
    from classes import info
    return os.path.join(info.USER_PATH, "project_status.json")


def _key(path):
    return os.path.normcase(os.path.abspath(path)) if path else ""


def _load():
    try:
        with open(_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("projects"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"projects": {}}


def _save(data):
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        # keep the 200 most recently touched projects
        projects = data["projects"]
        if len(projects) > 200:
            keep = sorted(projects, key=lambda k: projects[k].get("touched", 0), reverse=True)[:200]
            data["projects"] = {k: projects[k] for k in keep}
        temp = _path() + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=1)
        os.replace(temp, _path())
    except OSError:
        log.warning("Could not save project status", exc_info=True)


def _current_path():
    try:
        return get_app().project.current_filepath or ""
    except Exception:    # pylint: disable=broad-except
        return ""


def status(path):
    return _load()["projects"].get(_key(path))


def is_finished(path):
    entry = status(path)
    return bool(entry and entry.get("finished") and not entry.get("edited_after"))


def mark_finished(how, files=()):
    """The open project's timeline was exported (how="export") or an export of it was sent (how="localsend")."""
    path = _current_path()
    if not path:
        return
    data = _load()
    entry = data["projects"].setdefault(_key(path), {})
    now = time.time()
    entry.update(finished=now, how=how, edited_after=False, touched=now, path=path)
    names = set(entry.get("exports") or [])
    names.update(os.path.basename(f) for f in files if f)
    entry["exports"] = sorted(names)[-50:]
    _save(data)
    log.info("Project marked finished (%s): %s", how, path)


def _mark_edited():
    path = _current_path()
    if not path:
        return
    data = _load()
    entry = data["projects"].get(_key(path))
    if entry and entry.get("finished") and not entry.get("edited_after"):
        entry["edited_after"] = True
        entry["touched"] = time.time()
        _save(data)
        log.info("Project edited after it was finished: %s", path)


class _EditWatcher(UpdateInterface):
    """Notices the first real edit after a project was finished (one file write, then it stays quiet)."""

    def __init__(self):
        self.opened = 0.0
        self.armed = False       # True while the open project is finished and unedited

    def changed(self, action):
        try:
            if action.type == "load":
                self.opened = time.time()
                self.armed = None    # decided on the next edit, once the new path is known
                return
            if action.type not in ("insert", "update", "delete"):
                return
            key = action.key or []
            if key and str(key[0]) in IGNORED_KEYS:
                return
            if get_app().updates.ignore_history or time.time() - self.opened < SETTLE_SECONDS:
                return
            if self.armed is None:
                self.armed = is_finished(_current_path())
            if self.armed:
                self.armed = False
                _mark_edited()
        except Exception:    # pylint: disable=broad-except
            log.debug("Smart startup edit check failed", exc_info=True)


_watcher = _EditWatcher()


def rearm():
    """Called after a project was marked finished: the next edit marks it unfinished again."""
    _watcher.armed = True
    _watcher.opened = 0.0


# ---------------------------------------------------------------- hooks
def install(window):
    """Listen for edits and finished LocalSend transfers (called once by the editor shell)."""
    updates = get_app().updates
    if _watcher not in updates.updateListeners:
        updates.add_listener(_watcher)
    manager = getattr(window, "localsend", None)
    if manager is not None and hasattr(manager, "finished"):
        manager.finished.connect(_transfer_finished)


def watch_export(dialog):
    """Mark the project finished when this Export dialog completes an export successfully."""
    state = {"path": ""}
    try:
        dialog.ExportEnded.connect(lambda path: state.__setitem__("path", path or ""))
    except Exception:    # pylint: disable=broad-except
        return
    original = dialog.celebrate_export

    def celebrate(*args, **kwargs):
        try:
            mark_finished("export", [state["path"]])
            rearm()
        except Exception:    # pylint: disable=broad-except
            log.debug("Could not mark the project finished", exc_info=True)
        return original(*args, **kwargs)

    dialog.celebrate_export = celebrate


def _transfer_finished(transfer, error):
    """A LocalSend transfer ended: sending an export of the open project finishes it."""
    try:
        if error or getattr(transfer, "direction", "") != "send":
            return
        files = getattr(transfer, "files", {}) or {}
        names = [str(f.get("fileName", "")) for f in files.values() if isinstance(f, dict)]
        path = _current_path()
        if not path or not names:
            return
        entry = status(path) or {}
        exported = set(entry.get("exports") or [])
        project_name = os.path.splitext(os.path.basename(path))[0].lower()
        if any(name in exported or (project_name and name.lower().startswith(project_name)) for name in names):
            mark_finished("localsend", names)
            rearm()
    except Exception:    # pylint: disable=broad-except
        log.debug("Smart startup could not read the LocalSend transfer", exc_info=True)


# ---------------------------------------------------------------- startup
def project_to_reopen():
    """The last project, when it exists and isn't finished (and the preference is on); else None."""
    settings = get_app().get_settings()
    try:
        if settings.get(SETTING) is False:
            return None
    except Exception:    # pylint: disable=broad-except
        pass
    recent = settings.get("recent_projects") or []
    if not recent:
        return None
    path = recent[-1]
    if not path or not os.path.isfile(path) or not path.lower().endswith(".osp"):
        return None
    if is_finished(path):
        log.info("Last project is finished (exported or sent); starting a new one: %s", path)
        return None
    return path


def reopen_unfinished(window):
    """Open the last project if it isn't finished. True when it was opened."""
    try:
        path = project_to_reopen()
        if not path:
            return False
        log.info("Smart startup: reopening the unfinished project %s", path)
        window.OpenProjectSignal.emit(path)
        from qt_api import QTimer
        QTimer.singleShot(1200, lambda: _notice(window, path))
        return True
    except Exception:    # pylint: disable=broad-except
        log.error("Smart startup could not reopen the last project", exc_info=True)
        return False


def _notice(window, path):
    """A short note at the bottom of the window, with a way out to a new project."""
    try:
        from qt_api import QFrame, QHBoxLayout, QLabel, QPushButton, QTimer
        if _current_path() and _key(_current_path()) != _key(path):
            return
        entry = status(path) or {}
        name = os.path.splitext(os.path.basename(path))[0]
        reason = "it was changed after its last export" if entry.get("edited_after") else "it hasn't been exported yet"
        frame = QFrame(window)
        frame.setObjectName("shellNotice")
        frame.setStyleSheet("QFrame#shellNotice{background:#1B2433;border:1px solid #2F4A73;border-radius:8px;}"
                            "QFrame#shellNotice QLabel{color:#E8EEF8;}")
        line = QHBoxLayout(frame)
        line.setContentsMargins(14, 8, 8, 8)
        line.setSpacing(10)
        line.addWidget(QLabel("Reopened “%s”: %s." % (name, reason)))
        new_button = QPushButton("New project")
        close_button = QPushButton("OK")
        line.addWidget(new_button)
        line.addWidget(close_button)
        close_button.clicked.connect(frame.hide)

        def start_new():
            frame.hide()
            action = getattr(window, "actionNew", None)
            if action is not None:
                action.trigger()
        new_button.clicked.connect(start_new)
        frame.adjustSize()
        frame.move(max(8, (window.width() - frame.width()) // 2), max(8, window.height() - frame.height() - 36))
        frame.show()
        frame.raise_()
        def expire():
            try:
                frame.deleteLater()
            except RuntimeError:     # already closed
                pass
        QTimer.singleShot(12000, expire)
    except Exception:    # pylint: disable=broad-except
        log.debug("Could not show the reopen notice", exc_info=True)
