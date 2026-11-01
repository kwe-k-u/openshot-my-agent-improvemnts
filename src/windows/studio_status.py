"""
 @file
 @brief Status bar extras: what the AI agent is doing ("Follow agent"), the AI Changes window and the Task Center
"""

import time

from qt_api import QAction, QObject, QtCore, QtWidgets, isdeleted

from classes.agent_activity import get_activity
from classes.app import get_app
from classes.logger import log
from classes.task_hub import get_hub

Qt = QtCore.Qt
IDLE_AFTER = 25    # seconds without a tool call before the agent shows as idle


class StudioStatus(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.activity = get_activity()
        self.hub = get_hub()
        self.changes = None
        self.tasks = None
        bar = window.statusBar
        self.agent_widgets = []

        self.agent_button = QtWidgets.QToolButton()
        self.agent_button.setAutoRaise(True)
        self.agent_button.setText("AI: idle")
        self.agent_button.setToolTip("What AI agents are doing. Click to see their changes and undo them.")
        self.agent_button.clicked.connect(self.show_changes)
        self.follow = QtWidgets.QToolButton()
        self.follow.setCheckable(True)
        self.follow.setAutoRaise(True)
        self.follow.setText("Follow agent")
        self.follow.setStyleSheet("QToolButton:checked { background-color: #0078FF; color: #FFFFFF; border-radius: 4px; padding: 2px 6px; }")
        self.follow.setToolTip("Switch to the page the agent is working on, and stay with it as it moves between pages")
        self.follow.toggled.connect(self._follow_toggled)
        self.agent_widgets = [self.agent_button, self.follow]

        self.task_button = QtWidgets.QToolButton()
        self.task_button.setAutoRaise(True)
        self.task_button.setText("Tasks")
        self.task_button.setToolTip("Exports and file transfers running in the background")
        self.task_button.clicked.connect(self.show_tasks)
        self.task_bar = QtWidgets.QProgressBar()
        self.task_bar.setFixedSize(90, 12)
        self.task_bar.setTextVisible(False)
        self.task_bar.hide()
        self.toolbar_widgets = [self.agent_button, self.follow, self.task_bar, self.task_button]

        self.activity.working.connect(self._working)
        self.activity.changed.connect(self._changed)
        self.hub.changed.connect(self._tasks_changed)
        self.idle_timer = QtCore.QTimer(self)
        self.idle_timer.setInterval(2000)
        self.idle_timer.timeout.connect(self._tick)
        self.idle_timer.start()
        self.apply_visibility()
        self.add_menu_actions()

    def place_in_toolbar(self):
        """The status bar is hidden by the themes, so these live in the top toolbar, just left of Save. The theme
        builds that toolbar from studio_toolbar_settings(), which lists these widgets; build it again now."""
        export = getattr(self.window, "actionExportVideo", None)
        if export is not None:
            export.setText("Export")
            export.setToolTip("Export videos and pictures, and see the progress")
        QtCore.QTimer.singleShot(0, lambda: self.task_bar.setVisible(bool(self.hub.active())))
        theme = get_app().theme_manager.get_current_theme()
        if theme is None:
            return    # the theme has not built the toolbar yet; it will include these widgets when it does
        try:
            theme.set_toolbar_buttons(self.window.toolBar, icon_size=20, settings=self.window.studio_toolbar_settings())
        except Exception:    # pylint: disable=broad-except
            log.warning("Could not place the agent and task buttons in the toolbar", exc_info=True)
            for widget in self.toolbar_widgets:
                self.window.statusBar.addPermanentWidget(widget)

    # ---- menu
    def add_menu_actions(self):
        window, menu = self.window, self.window.menuFile
        anchor = getattr(window, "actionAIAgents", None)
        specs = (("Design / Brand Guide...", self.show_brand_guide, "actionBrandGuide"),
                 ("AI Changes...", self.show_changes, "actionAIChanges"),
                 ("Tasks...", self.show_tasks, "actionTasks"))
        for text, slot, name in specs:
            action = QAction(text, window)
            action.setObjectName(name)
            action.triggered.connect(lambda checked=False, s=slot: s())
            if anchor is not None:
                menu.insertAction(anchor, action)
            else:
                menu.addAction(action)
            setattr(window, name, action)

    def apply_visibility(self):
        try:
            show = bool(get_app().get_settings().get("agent-status-bar"))
        except Exception:    # pylint: disable=broad-except
            show = True
        for widget in self.agent_widgets:
            widget.setVisible(show)

    # ---- windows
    def show_changes(self):
        from windows.agent_changes import AgentChangesDialog
        if self.changes is None or isdeleted(self.changes):
            self.changes = AgentChangesDialog(self.window)
        self.changes.refresh()
        self.changes.show()
        self.changes.raise_()

    def show_tasks(self):
        from windows.task_center import TaskCenter
        if self.tasks is None or isdeleted(self.tasks):
            self.tasks = TaskCenter(self.window)
        self.tasks.show()
        self.tasks.raise_()

    def show_brand_guide(self):
        from windows.brand_guide_dialog import edit_project_guide
        edit_project_guide(self.window)

    # ---- agent
    def _follow_toggled(self, on):
        self.activity.follow = bool(on)
        self.window.statusBar.showMessage("Following the agent: the view moves to the page it works on." if on
                                          else "Stopped following the agent: it works in the background.", 4000)

    def _working(self, info):
        self.apply_visibility()
        text = "AI %s: %s  -  %s" % (info["agent"], info["summary"], info["where"] + (" page %d" % info["page"] if info.get("page") else ""))
        self.agent_button.setText(text if len(text) < 64 else text[:61] + "...")
        self.agent_button.setStyleSheet("font-weight: bold; color: #2a82da;")

    def _changed(self):
        steps = len(self.activity.active_steps())
        if steps and not self.agent_button.text().startswith("AI "):
            self.agent_button.setText("AI: %d change%s" % (steps, "" if steps == 1 else "s"))

    def _tick(self):
        self.task_bar.setVisible(bool(self.hub.active()))
        last = self.activity.last
        if last and time.time() - last["time"] > IDLE_AFTER:
            steps = len(self.activity.active_steps())
            self.agent_button.setText("AI: %d change%s" % (steps, "" if steps == 1 else "s") if steps else "AI: idle")
            self.agent_button.setStyleSheet("")

    # ---- tasks
    def _tasks_changed(self, _task):
        text, progress = self.hub.summary()
        self.task_button.setText(text)
        running = bool(self.hub.active())
        self.task_bar.setVisible(running)
        if running:
            if progress < 0:
                self.task_bar.setRange(0, 0)
            else:
                self.task_bar.setRange(0, 100)
                self.task_bar.setValue(int(progress * 100))


def install(window):
    window.studio_status = StudioStatus(window)
    window.studio_status.place_in_toolbar()
    return window.studio_status
