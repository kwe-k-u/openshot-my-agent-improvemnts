"""
 @file
 @brief "AI Changes": everything AI agents changed, with undo for one step, the last step, or all of it
"""

from qt_api import QtCore, QtGui, QtWidgets

from classes.agent_activity import get_activity

Qt = QtCore.Qt


class AgentChangesDialog(QtWidgets.QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window_ref = window
        self.activity = get_activity()
        self.setWindowTitle("AI changes")
        self.setModal(False)
        self.resize(640, 500)
        col = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel("Every change an AI agent made, newest first. Pick a step and choose \"Go back to before this step\" "
                                "to undo it and everything after it. Changes you made by hand after that step are undone too.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        col.addWidget(note)
        self.list = QtWidgets.QListWidget()
        self.list.itemSelectionChanged.connect(self._sync_buttons)
        col.addWidget(self.list, 1)
        row = QtWidgets.QHBoxLayout()
        self.to_step = QtWidgets.QPushButton("Go back to before this step")
        self.to_step.clicked.connect(self.revert_selected)
        self.last = QtWidgets.QPushButton("Undo last AI change")
        self.last.clicked.connect(self.undo_last)
        self.all = QtWidgets.QPushButton("Undo all AI changes")
        self.all.clicked.connect(self.undo_all)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.hide)
        for widget in (self.to_step, self.last, self.all):
            row.addWidget(widget)
        row.addStretch(1)
        row.addWidget(close)
        col.addLayout(row)
        self.activity.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        self.list.clear()
        for step in reversed(self.activity.steps):
            stamp = QtCore.QDateTime.fromSecsSinceEpoch(int(step.time)).toString("HH:mm:ss")
            text = "#%d  %s   %s  -  %s   [%s]" % (step.id, stamp, step.agent, step.summary, step.where)
            item = QtWidgets.QListWidgetItem(text + ("   (undone)" if step.reverted else ""))
            item.setData(Qt.UserRole, step.id)
            if step.reverted:
                font = item.font()
                font.setStrikeOut(True)
                item.setFont(font)
                item.setForeground(QtGui.QBrush(QtGui.QColor("#8a8f98")))
            self.list.addItem(item)
        self._sync_buttons()

    def _sync_buttons(self):
        live = bool(self.activity.active_steps())
        picked = self.list.currentItem()
        step_id = picked.data(Qt.UserRole) if picked is not None else None
        pending = any(s.id == step_id and not s.reverted for s in self.activity.steps)
        self.to_step.setEnabled(pending)
        self.last.setEnabled(live)
        self.all.setEnabled(live)

    def _confirm(self, text):
        return QtWidgets.QMessageBox.question(self, "Undo AI changes", text) == QtWidgets.QMessageBox.Yes

    def _done(self, count):
        self.window_ref.statusBar.showMessage("Undid %d AI change%s." % (count, "" if count == 1 else "s"), 6000)

    def revert_selected(self):
        item = self.list.currentItem()
        if item is None:
            return
        step_id = item.data(Qt.UserRole)
        later = sum(1 for s in self.activity.steps if s.id >= step_id and not s.reverted)
        if self._confirm("Go back to before step #%d? This undoes %d AI change%s, and anything you changed by hand since."
                         % (step_id, later, "" if later == 1 else "s")):
            self._done(self.activity.revert_from(step_id))

    def undo_last(self):
        if self._confirm("Undo the last AI change?"):
            self._done(self.activity.undo_last())

    def undo_all(self):
        count = len(self.activity.active_steps())
        if self._confirm("Undo all %d AI change%s? Anything you changed by hand since the first one is undone too." % (count, "" if count == 1 else "s")):
            self._done(self.activity.undo_all())
