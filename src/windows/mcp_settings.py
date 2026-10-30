"""
 @file
 @brief "AI Agents" window: turn the MCP server on, manage agents, set what each may do, see what they did
"""

import time

from qt_api import QtCore, QtGui, QtWidgets

from classes.mcp import permissions

Qt = QtCore.Qt


def _when(stamp):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp)) if stamp else "never"


class TokenDialog(QtWidgets.QDialog):
    """Shows a new token once, with ready-to-paste connection settings."""

    def __init__(self, url, token, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Agent token")
        self.setMinimumWidth(620)
        col = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel("Copy this now: the token is not stored and cannot be shown again. "
                                "Anyone with it can use the editor with this agent's permissions. Make a new token to cancel it.")
        note.setWordWrap(True)
        col.addWidget(note)
        snippets = (
            ("Token", token),
            ("Claude Code", 'claude mcp add --transport http openshot %s --header "Authorization: Bearer %s"' % (url, token)),
            ("Generic MCP client (JSON)", '{"mcpServers": {"openshot": {"type": "http", "url": "%s", "headers": {"Authorization": "Bearer %s"}}}}' % (url, token)),
        )
        for title, text in snippets:
            col.addWidget(QtWidgets.QLabel(title))
            row = QtWidgets.QHBoxLayout()
            edit = QtWidgets.QLineEdit(text)
            edit.setReadOnly(True)
            copy = QtWidgets.QPushButton("Copy")
            copy.clicked.connect(lambda _=False, t=text: QtWidgets.QApplication.clipboard().setText(t))
            row.addWidget(edit, 1)
            row.addWidget(copy)
            col.addLayout(row)
        close = QtWidgets.QPushButton("Done")
        close.clicked.connect(self.accept)
        col.addWidget(close, 0, Qt.AlignRight)


class AgentEditDialog(QtWidgets.QDialog):
    def __init__(self, store, agent, parent=None):
        super().__init__(parent)
        self.store, self.agent = store, agent
        self.setWindowTitle("Permissions for %s" % agent["name"])
        self.setMinimumWidth(640)
        col = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.name = QtWidgets.QLineEdit(agent["name"])
        self.level = QtWidgets.QComboBox()
        for key, (title, _cats) in permissions.LEVELS.items():
            self.level.addItem(title, key)
        self.level.addItem("Custom", "custom")
        current = agent["level"] if agent["categories"] == permissions.LEVELS.get(agent["level"], (0, None))[1] else "custom"
        self.level.setCurrentIndex(self.level.findData(current))
        self.level.activated.connect(self._level_chosen)
        form.addRow("Name", self.name)
        form.addRow("Access level", self.level)
        col.addLayout(form)

        self.table = QtWidgets.QTableWidget(len(permissions.CATEGORIES), 3)
        self.table.setHorizontalHeaderLabels(["What", "Can the agent...", "Permission"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 130)
        self.table.setColumnWidth(1, 330)
        self.modes = {}
        for row, (cid, title, about) in enumerate(permissions.CATEGORIES):
            self.table.setItem(row, 0, QtWidgets.QTableWidgetItem(title))
            self.table.setItem(row, 1, QtWidgets.QTableWidgetItem(about))
            self.table.item(row, 1).setToolTip(about)
            combo = QtWidgets.QComboBox()
            combo.addItem("Allowed", "allow")
            combo.addItem("Ask me each time", "ask")
            combo.addItem("Never", "deny")
            combo.setCurrentIndex(combo.findData(agent["categories"].get(cid, "deny")))
            combo.activated.connect(lambda _i: self.level.setCurrentIndex(self.level.findData("custom")))
            self.table.setCellWidget(row, 2, combo)
            self.modes[cid] = combo
        self.table.setMinimumHeight(250)
        col.addWidget(self.table)

        col.addWidget(QtWidgets.QLabel("Folders this agent may read from and write to (imports, exports, saved projects, pictures). "
                                       "With none listed it cannot touch any file."))
        self.folders = QtWidgets.QListWidget()
        self.folders.addItems(agent.get("folders", []))
        self.folders.setMaximumHeight(90)
        col.addWidget(self.folders)
        buttons = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton("Add folder...")
        add.clicked.connect(self._add_folder)
        remove = QtWidgets.QPushButton("Remove")
        remove.clicked.connect(lambda: [self.folders.takeItem(self.folders.row(i)) for i in self.folders.selectedItems()])
        buttons.addWidget(add)
        buttons.addWidget(remove)
        buttons.addStretch(1)
        buttons.addWidget(QtWidgets.QLabel("Calls per minute"))
        self.rate = QtWidgets.QSpinBox()
        self.rate.setRange(1, 6000)
        self.rate.setValue(int(agent.get("rate") or permissions.DEFAULT_RATE))
        buttons.addWidget(self.rate)
        col.addLayout(buttons)

        box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel | QtWidgets.QDialogButtonBox.Ok)
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        col.addWidget(box)

    def _level_chosen(self, _index):
        key = self.level.currentData()
        if key in permissions.LEVELS:
            for cid, combo in self.modes.items():
                combo.setCurrentIndex(combo.findData(permissions.LEVELS[key][1].get(cid, "deny")))

    def _add_folder(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Allow this folder")
        if folder and not self.folders.findItems(folder, Qt.MatchExactly):
            self.folders.addItem(folder)

    def _save(self):
        a = self.agent
        a["name"] = self.name.text().strip() or a["name"]
        a["categories"] = {cid: combo.currentData() for cid, combo in self.modes.items()}
        key = self.level.currentData()
        a["level"] = key if key in permissions.LEVELS else "editor"
        a["folders"] = [self.folders.item(i).text() for i in range(self.folders.count())]
        a["rate"] = self.rate.value()
        self.store.save()
        self.accept()


class McpSettingsDialog(QtWidgets.QDialog):
    entry_added = QtCore.pyqtSignal(object)    # audit entries come from server threads; the signal hops to the UI thread

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager, self.store = manager, manager.store
        self.setWindowTitle("AI Agents (MCP)")
        self.resize(820, 620)
        col = QtWidgets.QVBoxLayout(self)

        intro = QtWidgets.QLabel(
            "Let an AI agent (Claude Code, Claude Desktop or any MCP client) use this editor. Nothing can connect until you turn "
            "the server on and give an agent a token. It only listens on this computer. You decide, per agent, what it may do.")
        intro.setWordWrap(True)
        col.addWidget(intro)

        top = QtWidgets.QHBoxLayout()
        self.enable = QtWidgets.QCheckBox("Turn the agent server on")
        self.enable.setChecked(self.store.data["enabled"])
        self.enable.toggled.connect(self._enable_toggled)
        self.port = QtWidgets.QSpinBox()
        self.port.setRange(1024, 65500)
        self.port.setValue(int(self.store.data["port"]))
        self.port.editingFinished.connect(self._port_changed)
        self.pause = QtWidgets.QCheckBox("Pause all agents")
        self.pause.setToolTip("Refuses every agent request until you untick this. Agents stay set up.")
        self.pause.setChecked(self.store.data["paused"])
        self.pause.toggled.connect(self._pause_toggled)
        top.addWidget(self.enable)
        top.addWidget(QtWidgets.QLabel("Port"))
        top.addWidget(self.port)
        top.addStretch(1)
        top.addWidget(self.pause)
        col.addLayout(top)
        self.status = QtWidgets.QLabel()
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addWidget(self.status)

        tabs = QtWidgets.QTabWidget()
        col.addWidget(tabs, 1)
        agents_page = QtWidgets.QWidget()
        agents_col = QtWidgets.QVBoxLayout(agents_page)
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Agent", "Access level", "Can export / save", "Last used", "Calls"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(lambda _i: self.edit_agent())
        agents_col.addWidget(self.table, 1)
        row = QtWidgets.QHBoxLayout()
        for text, slot in (("Add agent...", self.add_agent), ("Permissions...", self.edit_agent),
                           ("New token...", self.new_token), ("Remove", self.remove_agent)):
            button = QtWidgets.QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        row.addStretch(1)
        agents_col.addLayout(row)
        levels = QtWidgets.QLabel("Levels: Observer = look only. Editor = also edit the timeline, import media, audio tools and thumbnails. "
                                  "Producer = Editor plus exporting and saving (asks you each time). Full access = everything, including raw commands "
                                  "and opening other projects. Each permission can be Allowed, Ask me each time, or Never, and file access is limited to the folders you list.")
        levels.setWordWrap(True)
        agents_col.addWidget(levels)
        tabs.addTab(agents_page, "Agents")

        log_page = QtWidgets.QWidget()
        log_col = QtWidgets.QVBoxLayout(log_page)
        self.log = QtWidgets.QTableWidget(0, 4)
        self.log.setHorizontalHeaderLabels(["Time", "Agent", "Tool", "Result"])
        self.log.verticalHeader().hide()
        self.log.horizontalHeader().setStretchLastSection(True)
        self.log.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.log.setColumnWidth(0, 130)
        self.log.setColumnWidth(1, 120)
        self.log.setColumnWidth(2, 220)
        log_col.addWidget(self.log, 1)
        log_col.addWidget(QtWidgets.QLabel("Every call is also appended to mcp_audit.log in the editor's data folder."))
        tabs.addTab(log_page, "Activity")

        for entry in self.manager.audit.entries:
            self._log_row(entry)
        self.entry_added.connect(self._log_row)
        self._listener = self.entry_added.emit
        self.manager.audit.listeners.append(self._listener)
        self.finished.connect(lambda _r: self.manager.audit.listeners.remove(self._listener)
                              if self._listener in self.manager.audit.listeners else None)
        self.refresh()

    # ---- server settings
    def _enable_toggled(self, on):
        self.store.data["enabled"] = bool(on)
        self.store.save()
        self.manager.apply()
        self.refresh()

    def _port_changed(self):
        if self.port.value() != self.store.data["port"]:
            self.store.data["port"] = self.port.value()
            self.store.save()
            if self.manager.server.running:
                self.manager.server.stop()
            self.manager.apply()
            self.refresh()

    def _pause_toggled(self, on):
        self.store.data["paused"] = bool(on)
        self.store.save()

    def refresh(self):
        server = self.manager.server
        if self.manager.error:
            self.status.setText("The server could not start: %s" % self.manager.error)
        elif server.running:
            self.status.setText("Running at %s (this computer only)" % server.url)
        else:
            self.status.setText("The server is off.")
        keep = self.table.currentRow()
        self.table.setRowCount(0)
        for agent in self.store.agents:
            self.table.insertRow(self.table.rowCount())
            r = self.table.rowCount() - 1
            level = permissions.LEVELS.get(agent["level"], (agent["level"],))[0]
            if agent["categories"] != permissions.LEVELS.get(agent["level"], (0, None))[1]:
                level += " (customised)"
            export = {"allow": "Yes", "ask": "Asks you", "deny": "No"}[self.store.mode(agent, "export")]
            for c, text in enumerate((agent["name"], level, export, _when(agent.get("last_used")), str(agent.get("calls", 0)))):
                self.table.setItem(r, c, QtWidgets.QTableWidgetItem(text))
        if 0 <= keep < self.table.rowCount():
            self.table.selectRow(keep)

    def _current(self):
        row = self.table.currentRow()
        return self.store.agents[row] if 0 <= row < len(self.store.agents) else None

    # ---- agents
    def add_agent(self):
        name, ok = QtWidgets.QInputDialog.getText(self, "Add agent", "Name (for example the app that will connect)", text="Claude Code")
        if not ok:
            return
        levels = [(t, k) for k, (t, _c) in permissions.LEVELS.items()]
        title, ok = QtWidgets.QInputDialog.getItem(self, "Access level", "Start from", [t for t, _k in levels], 0, False)
        if not ok:
            return
        agent, token = self.store.add_agent(name, dict(levels)[title])
        self.refresh()
        TokenDialog(self.manager.server.url or "http://127.0.0.1:%s/mcp" % self.store.data["port"], token, self).exec_()
        if not agent["folders"]:
            self.table.selectRow(self.store.agents.index(agent))
            self.edit_agent()

    def edit_agent(self):
        agent = self._current()
        if agent and AgentEditDialog(self.store, agent, self).exec_():
            self.refresh()

    def new_token(self):
        agent = self._current()
        if agent:
            token = self.store.new_token(agent["id"])
            TokenDialog(self.manager.server.url or "http://127.0.0.1:%s/mcp" % self.store.data["port"], token, self).exec_()

    def remove_agent(self):
        agent = self._current()
        if agent and QtWidgets.QMessageBox.question(self, "Remove agent", "Remove %s? Its token stops working at once." % agent["name"]) == QtWidgets.QMessageBox.Yes:
            self.store.remove_agent(agent["id"])
            self.refresh()

    # ---- activity
    def _log_row(self, entry):
        self.log.insertRow(0)
        for c, text in enumerate((time.strftime("%H:%M:%S", time.localtime(entry["time"])), entry["agent"], entry["tool"], entry["outcome"])):
            item = QtWidgets.QTableWidgetItem(text)
            item.setToolTip(entry["summary"])
            if c == 3 and not entry["outcome"].startswith("ok"):
                item.setForeground(QtGui.QBrush(QtGui.QColor("#e4572e")))
            self.log.setItem(0, c, item)

