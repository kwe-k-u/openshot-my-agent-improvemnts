"""
 @file
 @brief Tabs above the timeline: one per timeline in the project

 Click a tab to open that timeline, double-click to rename it, drag to reorder, right-click for Duplicate, Rename and
 Delete. The + button adds an empty timeline (or a copy of the open one). See classes/timelines.py.
"""

from qt_api import QtCore, QtWidgets

from classes import timelines
from classes.app import get_app

Qt = QtCore.Qt


class TimelineTabs(QtWidgets.QWidget):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self._filling = False
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 6, 0)
        row.setSpacing(2)
        self.bar = QtWidgets.QTabBar(self)
        self.bar.setObjectName("timelineTabs")
        self.bar.setDocumentMode(True)
        self.bar.setMovable(True)
        self.bar.setExpanding(False)
        self.bar.setDrawBase(False)
        self.bar.setElideMode(Qt.ElideRight)
        self.bar.setContextMenuPolicy(Qt.CustomContextMenu)
        self.bar.setToolTip("Timelines in this project. Double-click to rename, right-click for more.")
        self.bar.currentChanged.connect(self._picked)
        self.bar.tabMoved.connect(self._moved)
        self.bar.tabBarDoubleClicked.connect(self._rename_at)
        self.bar.customContextMenuRequested.connect(self._menu)
        row.addWidget(self.bar, 0, Qt.AlignVCenter)
        self.add_button = QtWidgets.QToolButton(self)
        self.add_button.setObjectName("timelineTabAdd")
        self.add_button.setText("+")
        self.add_button.setToolTip("New timeline: empty, or a copy of the open one")
        self.add_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(self.add_button)
        menu.addAction("New empty timeline", lambda: timelines.add(self.window))
        menu.addAction("Duplicate this timeline", lambda: timelines.add(self.window, duplicate=True))
        self.add_button.setMenu(menu)
        row.addWidget(self.add_button, 0, Qt.AlignVCenter)

        from classes.updates import UpdateInterface

        tabs = self

        class Listener(UpdateInterface):
            def changed(self, action):
                if action.type == "load":
                    QtCore.QTimer.singleShot(0, tabs.refresh)

        self.listener = Listener()
        get_app().updates.add_listener(self.listener)
        self.refresh()

    def refresh(self):
        """Show the project's timelines, the open one selected."""
        self._filling = True
        try:
            while self.bar.count():
                self.bar.removeTab(0)
            current = timelines.active_id()
            for item in timelines.entries():
                index = self.bar.addTab(item.get("name") or "Timeline")
                self.bar.setTabData(index, item.get("id"))
                if item.get("id") == current:
                    self.bar.setCurrentIndex(index)
        finally:
            self._filling = False

    def _picked(self, index):
        if self._filling or index < 0:
            return
        timeline_id = self.bar.tabData(index)
        if timeline_id and timeline_id != timelines.active_id():
            # Pause first, so playback isn't left running on a timeline that is going away
            try:
                self.window.PauseSignal.emit()
            except Exception:    # pylint: disable=broad-except
                pass
            timelines.switch(timeline_id, self.window)
            self.window.statusBar.showMessage("Opened %s" % timelines.name_of(timeline_id), 3000)

    def _moved(self, _from, to):
        if not self._filling:
            timelines.move(self.bar.tabData(to), to)

    def _rename_at(self, index):
        if index < 0:
            return
        timeline_id = self.bar.tabData(index)
        name, ok = QtWidgets.QInputDialog.getText(self, "Rename timeline", "Name:", text=timelines.name_of(timeline_id))
        if ok and timelines.rename(timeline_id, name):
            self.bar.setTabText(index, name.strip())

    def _menu(self, pos):
        index = self.bar.tabAt(pos)
        if index < 0:
            return
        timeline_id = self.bar.tabData(index)
        menu = QtWidgets.QMenu(self)
        menu.addAction("Open", lambda: self.bar.setCurrentIndex(index))
        menu.addAction("Rename...", lambda: self._rename_at(index))

        def duplicate():
            if timeline_id != timelines.active_id():
                timelines.switch(timeline_id, self.window)
            timelines.add(self.window, duplicate=True)
        menu.addAction("Duplicate", duplicate)
        menu.addSeparator()
        remove = menu.addAction("Delete", lambda: self._delete(timeline_id))
        remove.setEnabled(self.bar.count() > 1)
        menu.exec_(self.bar.mapToGlobal(pos))

    def _delete(self, timeline_id):
        answer = QtWidgets.QMessageBox.question(
            self, "Delete timeline",
            "Delete \"%s\"? Its clips are removed from the project (your media files stay)." % timelines.name_of(timeline_id))
        if answer == QtWidgets.QMessageBox.Yes:
            timelines.delete(timeline_id, self.window)
