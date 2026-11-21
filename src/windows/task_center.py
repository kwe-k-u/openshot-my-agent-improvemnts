"""
 @file
 @brief Task Center: every export and file transfer that is running or recently finished, with its progress

 TaskList is the list itself (it is also embedded in the Export window). TaskCenter is the stand-alone window
 the status bar button opens; the "Open" button on a row brings the dialog behind that task back.
"""

import os

from qt_api import QtCore, QtWidgets

from classes.task_hub import get_hub

Qt = QtCore.Qt
STATE_TEXT = {"queued": "Waiting", "running": "Running", "done": "Finished", "failed": "Failed", "cancelled": "Cancelled"}
STATE_COLOR = {"done": "#1fa855", "failed": "#e5484d", "cancelled": "#8a8f98", "running": "#2a82da", "queued": "#8a8f98"}
# Progress bar fill once a task has ended: green when it worked, red when it failed, grey when cancelled
BAR_COLOR = {"done": "#22A861", "failed": "#E5484D", "cancelled": "#6B7385"}


def color_bar(bar, state):
    """Paint a progress bar's fill for a finished task (green / red / grey); running bars keep the theme's look.
    A failed or cancelled bar is filled all the way so its colour is easy to see."""
    color = BAR_COLOR.get(state)
    key = color or ""
    if bar.property("resultColor") == key:
        return
    bar.setProperty("resultColor", key)
    if not color:
        bar.setStyleSheet("")
        return
    if state in ("failed", "cancelled"):
        bar.setRange(0, 100)
        bar.setValue(100)
    bar.setStyleSheet(
        "QProgressBar { border: 1px solid %s; border-radius: 4px; background-color: #18202D; color: #FFFFFF;"
        " text-align: center; }"
        "QProgressBar::chunk { background-color: %s; border-radius: 3px; }" % (color, color))


class TaskRow(QtWidgets.QFrame):
    def __init__(self, task, hub, parent=None):
        super().__init__(parent)
        self.task, self.hub = task, hub
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        col = QtWidgets.QVBoxLayout(self)
        col.setContentsMargins(10, 8, 10, 8)
        col.setSpacing(4)
        top = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel()
        self.title.setStyleSheet("font-weight: bold;")
        self.state = QtWidgets.QLabel()
        top.addWidget(self.title, 1)
        top.addWidget(self.state)
        col.addLayout(top)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setTextVisible(True)
        self.bar.setFixedHeight(16)
        col.addWidget(self.bar)
        bottom = QtWidgets.QHBoxLayout()
        self.detail = QtWidgets.QLabel()
        self.detail.setStyleSheet("color: gray;")
        self.detail.setWordWrap(True)
        bottom.addWidget(self.detail, 1)
        self.open_button = QtWidgets.QPushButton("Open")
        self.open_button.setToolTip("Bring back the window for this task")
        self.open_button.clicked.connect(lambda: task.on_open and task.on_open())
        self.file_button = QtWidgets.QPushButton("Show file")
        self.file_button.clicked.connect(self._show_file)
        self.cancel_button = QtWidgets.QPushButton("Cancel")
        self.cancel_button.clicked.connect(lambda: task.on_cancel and task.on_cancel())
        self.retry_button = QtWidgets.QPushButton("Retry")
        self.retry_button.clicked.connect(lambda: task.on_retry and task.on_retry())
        self.send_button = QtWidgets.QPushButton("Send with LocalSend")
        self.send_button.clicked.connect(lambda: task.on_send and task.on_send())
        for button in (self.open_button, self.file_button, self.send_button, self.retry_button, self.cancel_button):
            bottom.addWidget(button)
        col.addLayout(bottom)
        self.refresh()

    def _show_file(self):
        path = self.task.path
        if path and os.path.exists(path):
            target = path if os.path.isdir(path) else os.path.dirname(path)
            from qt_api import QtGui
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(target))

    def refresh(self):
        task = self.task
        self.title.setText("%s: %s" % (task.kind_name, task.title))
        self.state.setText(STATE_TEXT.get(task.state, task.state))
        self.state.setStyleSheet("color: %s; font-weight: bold;" % STATE_COLOR.get(task.state, "gray"))
        if task.progress < 0:
            self.bar.setRange(0, 0 if task.active else 1)
            self.bar.setValue(0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(task.percent())
        if task.state == "done":
            self.bar.setRange(0, 100)
            self.bar.setValue(100)
        color_bar(self.bar, task.state)
        if task.state in ("failed", "cancelled"):
            self.bar.setFormat(STATE_TEXT.get(task.state, task.state))
        else:
            self.bar.setFormat("%p%")
        self.detail.setText(task.detail)
        self.open_button.setVisible(task.on_open is not None and task.active)
        self.cancel_button.setVisible(task.on_cancel is not None and task.active)
        self.file_button.setVisible(bool(task.path) and task.state == "done")
        self.retry_button.setVisible(task.on_retry is not None and task.state in ("failed", "cancelled"))
        self.send_button.setVisible(task.on_send is not None and task.state == "done")


class TaskList(QtWidgets.QScrollArea):
    """The tasks, newest first. kinds limits which kinds are listed (None: all)."""

    def __init__(self, kinds=None, parent=None):
        super().__init__(parent)
        self.kinds = kinds
        self.hub = get_hub()
        self.rows = {}
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        body = QtWidgets.QWidget()
        self.column = QtWidgets.QVBoxLayout(body)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.empty = QtWidgets.QLabel("Nothing running. Exports and file transfers show up here.")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet("color: gray; padding: 24px;")
        self.column.addWidget(self.empty)
        self.column.addStretch(1)
        self.setWidget(body)
        self.hub.changed.connect(self._changed)
        self.rebuild()

    def _wanted(self, task):
        return self.kinds is None or task.kind in self.kinds

    def rebuild(self):
        for row in self.rows.values():
            row.setParent(None)
            row.deleteLater()
        self.rows = {}
        for task in reversed(self.hub.tasks):
            if self._wanted(task):
                self._add_row(task)
        self.empty.setVisible(not self.rows)

    def _add_row(self, task):
        row = TaskRow(task, self.hub)
        self.rows[task.id] = row
        self.column.insertWidget(len(self.rows) - 1, row)

    def _changed(self, task):
        if task is None:
            self.rebuild()
            return
        if not self._wanted(task):
            return
        row = self.rows.get(task.id)
        if row is None:
            # newest first: put the new row at the top
            row = TaskRow(task, self.hub)
            self.rows[task.id] = row
            self.column.insertWidget(0, row)
            self.empty.setVisible(False)
        else:
            row.refresh()


class TaskCenter(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tasks")
        self.setModal(False)
        self.resize(560, 460)
        col = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel("Exports and file transfers keep going in the background. "
                                "Use Open to bring a task's window back.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        col.addWidget(note)
        self.list = TaskList()
        col.addWidget(self.list, 1)
        row = QtWidgets.QHBoxLayout()
        clear = QtWidgets.QPushButton("Clear finished")
        clear.clicked.connect(get_hub().clear_finished)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.hide)
        row.addWidget(clear)
        row.addStretch(1)
        row.addWidget(close)
        col.addLayout(row)
