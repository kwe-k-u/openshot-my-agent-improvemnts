"""
 @file
 @brief The top bar: project name and save state, the menus, the workspace switch, action search,
        the AI / task status, Save and Export - all in one 44 px row (built into the menu bar's corners).
"""

import os

from qt_api import (QAction, QActionGroup, QEvent, QFrame, QHBoxLayout, QLabel, QObject, QSizePolicy,
                    QTimer, QToolButton, QWidget, Qt, QSize)

from classes.app import get_app
from themes.cosmic.tokens import t
from . import icons

WORKSPACES = (("edit", "Edit"), ("colour", "Colour"), ("audio", "Audio"), ("captions", "Captions"),
              ("thumbnail", "Thumbnail"))


class _RightCorner(QWidget):
    """Right corner widget that takes all the width the menus leave, so the workspace switch can sit centred."""

    def __init__(self, menubar, left):
        super().__init__(menubar)
        self.menubar, self.left = menubar, left

    def _menus_width(self):
        # Measured from the text (actionGeometry() would ask the menu bar to lay out again, which asks us again)
        metrics = self.menubar.fontMetrics()
        width = 0
        for action in self.menubar.actions():
            if action.isVisible():
                text = action.text().replace("&", "")
                width += metrics.horizontalAdvance(text) + 30
        return width

    def sizeHint(self):
        natural = super().sizeHint()
        free = self.menubar.width() - self.left.sizeHint().width() - self._menus_width() - 60
        return QSize(max(natural.width(), free), max(natural.height(), 44))

    def minimumSizeHint(self):
        return super().sizeHint()


class TopBar(QObject):
    def __init__(self, window, shell):
        super().__init__(window)
        self.window, self.shell = window, shell
        _ = get_app()._tr
        menubar = window.menuBar()

        # ---- left corner: logo, project name, save state
        self.left = QWidget(menubar)
        self.left.setObjectName("shellTopLeft")
        row = QHBoxLayout(self.left)
        row.setContentsMargins(10, 0, 8, 0)
        row.setSpacing(8)
        logo = QLabel(self.left)
        logo.setPixmap(self._logo())
        row.addWidget(logo)
        self.project_name = QLabel(_("Untitled Project"), self.left)
        self.project_name.setObjectName("shellProjectName")
        row.addWidget(self.project_name)
        self.save_state = QLabel(self.left)
        self.save_state.setObjectName("shellSaveState")
        row.addWidget(self.save_state)
        menubar.setCornerWidget(self.left, Qt.TopLeftCorner)

        # ---- right corner
        self.right = _RightCorner(menubar, self.left)
        self.right.setObjectName("shellTopRight")
        row = QHBoxLayout(self.right)
        row.setContentsMargins(8, 0, 10, 0)
        row.setSpacing(8)
        row.addStretch(1)

        self.workspaces = QFrame(self.right)
        self.workspaces.setObjectName("shellWorkspaces")
        ws_row = QHBoxLayout(self.workspaces)
        ws_row.setContentsMargins(3, 3, 3, 3)
        ws_row.setSpacing(2)
        self.workspace_group = QActionGroup(self)
        self.workspace_group.setExclusive(True)
        self.workspace_actions = {}
        for key, label in WORKSPACES:
            action = QAction(_(label), self)
            action.setObjectName("actionWorkspace" + label)
            action.setCheckable(True)
            action.setToolTip(_("%s workspace") % _(label))
            action.triggered.connect(lambda checked=False, k=key: shell.set_workspace(k))
            self.workspace_group.addAction(action)
            self.workspace_actions[key] = action
            button = QToolButton(self.workspaces)
            button.setDefaultAction(action)
            button.setToolButtonStyle(Qt.ToolButtonTextOnly)
            button.setFocusPolicy(Qt.TabFocus)
            ws_row.addWidget(button)
        row.addWidget(self.workspaces)
        row.addStretch(1)

        self.search = QToolButton(self.right)
        self.search.setObjectName("shellSearch")
        self.search.setIcon(icons.icon("search", t("text.faint")))
        self.search.setText("  " + _("Search actions") + "      Ctrl+Shift+P")
        self.search.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.search.setToolTip(_("Find any action by name (Ctrl+Shift+P)"))
        self.search.clicked.connect(shell.show_palette)
        row.addWidget(self.search)

        # AI agent and background-task status (moved out of the old toolbar)
        status = getattr(window, "studio_status", None)
        self.status_widgets = list(getattr(status, "toolbar_widgets", []))
        for widget in self.status_widgets:
            if status is not None and widget is getattr(status, "follow", None):
                continue    # "Follow agent" lives in the AI menu now
            row.addWidget(widget)
        if status is not None:
            status.agent_widgets = [w for w in status.agent_widgets if w is not status.follow]
            status.follow.hide()
        if status is not None:
            status.apply_visibility()
            status.task_bar.setVisible(bool(status.hub.active()))

        self.save_button = QToolButton(self.right)
        self.save_button.setObjectName("shellIconButton")
        self.save_button.setIcon(icons.icon("save", t("text.muted"), size=18))
        self.save_button.setIconSize(QSize(18, 18))
        self.save_button.setToolTip(_("Save project (Ctrl+S)"))
        self.save_button.clicked.connect(lambda: window.actionSave.trigger())
        row.addWidget(self.save_button)

        self.export_button = QToolButton(self.right)
        self.export_button.setObjectName("shellExport")
        self.export_button.setIcon(icons.icon("export", "#FFFFFF", "#FFFFFF", size=16, stroke=2))
        self.export_button.setText(_("Export"))
        self.export_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.export_button.setToolTip(_("Export videos and pictures (Ctrl+E)"))
        self.export_button.clicked.connect(lambda: window.actionExportVideo.trigger())
        row.addWidget(self.export_button)
        menubar.setCornerWidget(self.right, Qt.TopRightCorner)

        menubar.installEventFilter(self)
        window.windowTitleChanged.connect(lambda *_a: self.refresh_project())
        self.timer = QTimer(self)
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self.refresh_project)
        self.timer.start()
        self.refresh_project()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show):
            self._adapt(obj.width())
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.LayoutRequest):
            self.right.updateGeometry()
        return False

    def _adapt(self, width):
        """Narrow windows: the search box becomes an icon and the workspace buttons tighten, so the menus fit."""
        _ = get_app()._tr
        wide = width >= 1720
        text = ("  " + _("Search actions") + "      Ctrl+Shift+P") if wide else ""
        if self.search.text() != text:
            self.search.setText(text)
            self.search.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if wide else Qt.ToolButtonIconOnly)
        compact = width < 1500
        if self.workspaces.property("compact") != compact:
            self.workspaces.setProperty("compact", compact)
            self.workspaces.style().unpolish(self.workspaces)
            self.workspaces.style().polish(self.workspaces)
            for button in self.workspaces.findChildren(QToolButton):
                button.style().unpolish(button)
                button.style().polish(button)

    def _logo(self):
        from qt_api import QPixmap, QPainter, QPen, QColor, QPolygonF, QPointF
        ratio = get_app().devicePixelRatio()
        px = QPixmap(int(22 * ratio), int(22 * ratio))
        px.fill(Qt.transparent)
        px.setDevicePixelRatio(ratio)
        p = QPainter(px)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(t("accent")), 2))
        p.drawEllipse(QPointF(11, 11), 9, 9)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t("accent")))
        p.drawPolygon(QPolygonF([QPointF(9, 7.5), QPointF(9, 14.5), QPointF(15, 11)]))
        p.end()
        return px

    def refresh_project(self):
        app = get_app()
        _ = app._tr
        project = getattr(app, "project", None)
        path = getattr(project, "current_filepath", None) if project else None
        name = os.path.splitext(os.path.basename(path))[0] if path else _("Untitled Project")
        if self.project_name.text() != name:
            self.project_name.setText(name)
            self.project_name.setToolTip(path or _("Not saved yet"))
        try:
            dirty = bool(self.window.project_needs_save())
        except Exception:    # pylint: disable=broad-except
            dirty = False
        text = _("Unsaved") if dirty else (_("Saved") if path else _("Not saved"))
        if self.save_state.text() != text:
            self.save_state.setText(text)
            self.save_state.setProperty("dirty", "true" if dirty else "false")
            self.save_state.style().unpolish(self.save_state)
            self.save_state.style().polish(self.save_state)
        self.save_button.setEnabled(True)    # always available (see MainWindow.SetWindowTitle)

    def set_checked(self, key):
        action = self.workspace_actions.get(key)
        if action is not None:
            action.setChecked(True)
