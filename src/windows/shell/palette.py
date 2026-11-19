"""
 @file
 @brief Command palette (Ctrl+Shift+P): type part of an action's name, press Enter to run it.
"""

from qt_api import (QAction, QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, Qt,
                    QVBoxLayout, QEvent)

from classes.app import get_app


def _clean(text):
    return text.replace("&", "").replace("...", "").replace("…", "").split("\t")[0].strip()


def collect_actions(window):
    """Every enabled menu action, with the menu path it lives in, plus a few shell actions."""
    found, seen = [], set()

    def walk(menu, path):
        for action in menu.actions():
            if action.isSeparator() or not action.isVisible():
                continue
            sub = action.menu()
            name = _clean(action.text())
            if sub is not None:
                walk(sub, path + [name])
                continue
            if not name or id(action) in seen:
                continue
            seen.add(id(action))
            found.append((name, " › ".join(path), action))

    for top in window.menuBar().actions():
        if top.menu() is not None:
            walk(top.menu(), [_clean(top.text())])
    for extra in getattr(window, "shell_palette_extras", []):
        if id(extra[2]) not in seen:
            found.append(extra)
    return found


def _score(query, name, path):
    q = query.lower().strip()
    if not q:
        return 1
    hay = name.lower()
    if hay.startswith(q):
        return 100 - len(hay)
    if q in hay:
        return 60 - hay.index(q)
    words = q.split()
    if all(w in hay or w in path.lower() for w in words):
        return 30
    # letters in order
    pos = 0
    for ch in q:
        pos = hay.find(ch, pos)
        if pos < 0:
            return 0
        pos += 1
    return 10


class CommandPalette(QDialog):
    def __init__(self, window):
        super().__init__(window, Qt.Popup | Qt.FramelessWindowHint)
        self.window = window
        self.setObjectName("shellPalette")
        self.setAttribute(Qt.WA_StyledBackground, True)
        _ = get_app()._tr
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        self.edit = QLineEdit(self)
        self.edit.setPlaceholderText(_("Type an action, e.g. split, export, add track"))
        self.edit.textChanged.connect(self.refresh)
        self.edit.installEventFilter(self)
        layout.addWidget(self.edit)
        self.list = QListWidget(self)
        self.list.itemActivated.connect(self.run)
        layout.addWidget(self.list)
        self.hint = QLabel(_("Enter to run · Esc to close"), self)
        self.hint.setStyleSheet("color: #8794A9;")
        layout.addWidget(self.hint)
        self.resize(560, 420)
        self.actions = []
        self.row_actions = []

    def open(self):
        self.actions = collect_actions(self.window)
        self.edit.clear()
        self.refresh()
        geo = self.window.geometry()
        self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + 70)
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()

    def refresh(self):
        query = self.edit.text()
        ranked = []
        for name, path, action in self.actions:
            score = _score(query, name, path)
            if score > 0:
                ranked.append((-score, name, path, action))
        ranked.sort(key=lambda r: (r[0], r[1]))
        self.list.clear()
        self.row_actions = []
        for _score_value, name, path, action in ranked[:60]:
            shortcut = action.shortcut().toString() if isinstance(action, QAction) else ""
            text = name + ("    —  " + path if path else "") + ("    " + shortcut if shortcut else "")
            item = QListWidgetItem(text)
            self.row_actions.append(action)
            if not action.isEnabled():
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
            self.list.addItem(item)
        for row in range(self.list.count()):
            if self.list.item(row).flags() & Qt.ItemIsEnabled:
                self.list.setCurrentRow(row)
                break

    def eventFilter(self, obj, event):
        if obj is self.edit and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Down, Qt.Key_Up):
                row = self.list.currentRow() + (1 if key == Qt.Key_Down else -1)
                self.list.setCurrentRow(max(0, min(self.list.count() - 1, row)))
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self.run(self.list.currentItem())
                return True
            if key == Qt.Key_Escape:
                self.close()
                return True
        return super().eventFilter(obj, event)

    def run(self, item):
        if item is None:
            return
        row = self.list.row(item)
        action = self.row_actions[row] if 0 <= row < len(self.row_actions) else None
        self.close()
        if action is not None and action.isEnabled():
            action.trigger()
