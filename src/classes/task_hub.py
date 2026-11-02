"""
 @file
 @brief Background tasks: one list for exports, LocalSend transfers and anything else that takes a while

 Producers (the export dialog, the picture exporter, LocalSend) register a Task and update it as they go; the Task
 Center window and the status bar read the list. A task can carry an "open" callback (bring its dialog back) and a
 "cancel" callback. Everything here is plain Python plus one QObject for the change signal, and is only touched
 from the UI thread.
"""

import itertools
import time

from qt_api import QObject, pyqtSignal

KINDS = {"video": "Video export", "pictures": "Picture export", "send": "Sending", "receive": "Receiving", "other": "Task"}
ACTIVE = ("queued", "running")
_ids = itertools.count(1)


class Task:
    def __init__(self, kind, title, key=None, on_open=None, on_cancel=None):
        self.id = next(_ids)
        self.kind, self.title, self.key = kind, title, key
        self.on_open, self.on_cancel = on_open, on_cancel
        self.on_retry = None           # shown as "Retry" once the task has failed or been cancelled
        self.on_send = None            # shown as "Send with LocalSend" once the task is done
        self.state = "queued"          # queued, running, done, failed or cancelled
        self.progress = -1.0           # 0..1, or -1 while unknown
        self.detail = ""
        self.path = ""                 # the finished file or folder, when there is one
        self.started = time.time()
        self.ended = None

    @property
    def active(self):
        return self.state in ACTIVE

    @property
    def kind_name(self):
        return KINDS.get(self.kind, KINDS["other"])

    def percent(self):
        return int(round(self.progress * 100)) if self.progress >= 0 else -1


class TaskHub(QObject):
    changed = pyqtSignal(object)       # a task was added or changed (None: the list was cleaned up)

    def __init__(self):
        super().__init__()
        self.tasks = []                # oldest first
        self._by_key = {}

    def add(self, kind, title, key=None, on_open=None, on_cancel=None):
        task = Task(kind, title, key, on_open, on_cancel)
        self.tasks.append(task)
        if key is not None:
            self._by_key[(kind, key)] = task
        del self.tasks[:-60]
        self.changed.emit(task)
        return task

    def find(self, kind, key):
        return self._by_key.get((kind, key))

    def update(self, task, state=None, progress=None, detail=None, path=None, title=None):
        if state is not None:
            task.state = state
            if state not in ACTIVE:
                task.ended = time.time()
                if state == "done":
                    task.progress = 1.0
        if progress is not None:
            task.progress = max(-1.0, min(1.0, progress))
        if detail is not None:
            task.detail = detail
        if path is not None:
            task.path = path
        if title is not None:
            task.title = title
        self.changed.emit(task)

    def active(self):
        return [t for t in self.tasks if t.active]

    def clear_finished(self):
        self.tasks = [t for t in self.tasks if t.active]
        self._by_key = {k: t for k, t in self._by_key.items() if t in self.tasks}
        self.changed.emit(None)

    def summary(self):
        """(text, progress 0..1 or -1) for the status bar button."""
        running = self.active()
        if not running:
            return "Tasks", -1.0
        known = [t.progress for t in running if t.progress >= 0]
        average = sum(known) / len(known) if known else -1.0
        text = "%d running" % len(running) if len(running) > 1 else "%s %s" % (
            running[0].kind_name, "%d%%" % running[0].percent() if running[0].progress >= 0 else "...")
        return text, average


_hub = None


def get_hub():
    global _hub
    if _hub is None:
        _hub = TaskHub()
    return _hub
