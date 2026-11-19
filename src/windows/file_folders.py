"""
 @file
 @brief Folders for the Project Files panel

 A file belongs to a folder by a "folder" path on its project record ("Intros/Clips"; empty is the top level), so
 moving files is saved with the project and can be undone. Folders that hold nothing yet are kept in the project's
 "file_folders" list. The bar above the file list shows the path you are in, the folders inside it, and takes files
 dragged onto a folder. Nothing here changes the files on disk.
"""

import json

from qt_api import QtCore, QtGui, QtWidgets

from classes.app import get_app
from classes.logger import log
from classes.query import File

Qt = QtCore.Qt
SEP = "/"
FILE_IDS_HTML = "clip"


def join(parent, name):
    return (parent + SEP + name) if parent else name


def parent_of(path):
    return path.rsplit(SEP, 1)[0] if SEP in path else ""


def leaf(path):
    return path.rsplit(SEP, 1)[-1]


def clean_name(name):
    return name.replace(SEP, "-").replace("\\", "-").strip()


def all_folders(app):
    """Every folder path: the stored (maybe empty) ones plus the ones files sit in, with their parents."""
    found = set()
    stored = app.project.get("file_folders")
    for path in (stored if isinstance(stored, list) else []):
        found.add(path)
    for file in File.filter():
        found.add(file.data.get("folder", "") or "")
    found.discard("")
    for path in list(found):
        while SEP in path:
            path = parent_of(path)
            found.add(path)
    return sorted(found, key=str.lower)


def children(folders, current):
    return [f for f in folders if parent_of(f) == current]


def store_folders(app, folders):
    app.updates.update(["file_folders"], sorted(set(f for f in folders if f), key=str.lower))


def move_files(file_ids, folder):
    app = get_app()
    moved = 0
    for file_id in file_ids:
        file = File.get(id=file_id)
        if file is None or (file.data.get("folder", "") or "") == folder:
            continue
        file.data["folder"] = folder
        file.save()
        moved += 1
    return moved


class FolderChip(QtWidgets.QPushButton):
    dropped = QtCore.pyqtSignal(list)

    def __init__(self, text, path, parent=None):
        super().__init__(text, parent)
        self.path = path
        self.setAcceptDrops(True)
        self.setFlat(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def dragEnterEvent(self, event):
        if event.mimeData().hasText():
            event.acceptProposedAction()
            self.setStyleSheet("background: rgba(42,130,218,0.35);")

    def dragLeaveEvent(self, event):
        self.setStyleSheet("")

    def dropEvent(self, event):
        self.setStyleSheet("")
        try:
            ids = json.loads(event.mimeData().text())
        except ValueError:
            return
        if isinstance(ids, list) and all(isinstance(i, str) for i in ids):
            event.acceptProposedAction()
            self.dropped.emit(ids)


class FolderBar(QtWidgets.QFrame):
    """Path, sub-folders and a New folder button. `model` is the FilesModel whose proxy it filters."""

    changed = QtCore.pyqtSignal()

    def __init__(self, window, model):
        super().__init__()
        self.window, self.model = window, model
        self.current = ""
        self.setObjectName("fileFolderBar")
        outer = QtWidgets.QHBoxLayout(self)
        outer.setContentsMargins(4, 2, 4, 2)
        outer.setSpacing(2)
        self.path_row = QtWidgets.QHBoxLayout()
        self.path_row.setSpacing(0)
        outer.addLayout(self.path_row)
        self.chip_row = QtWidgets.QHBoxLayout()
        self.chip_row.setSpacing(2)
        outer.addLayout(self.chip_row)
        outer.addStretch(1)
        self.sort_button = QtWidgets.QToolButton()
        self.sort_button.setText("Sort")
        self.sort_button.setAutoRaise(True)
        self.sort_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.sort_button.setToolTip("Sort the files in this panel")
        self.sort_button.setMenu(self._build_sort_menu())
        outer.addWidget(self.sort_button)
        self.new_button = QtWidgets.QToolButton()
        self.new_button.setText("New folder")
        self.new_button.setAutoRaise(True)
        self.new_button.setToolTip("Make a folder here to organise project files (the files themselves stay where they are)")
        self.new_button.clicked.connect(self.new_folder)
        outer.addWidget(self.new_button)
        self.refresh()

    # ---- sorting
    SORT_CHOICES = (
        ("added", "Date added (import order)"),
        ("name", "Name"),
        ("created", "Date created"),
        ("modified", "Date modified"),
        ("type", "Type"),
        ("duration", "Duration"),
        ("size", "File size"),
    )

    def _build_sort_menu(self):
        menu = QtWidgets.QMenu(self)
        self._sort_group = QtWidgets.QActionGroup(menu)
        self._sort_group.setExclusive(True)
        self._sort_actions = {}
        for mode, label in self.SORT_CHOICES:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setData(mode)
            self._sort_group.addAction(action)
            self._sort_actions[mode] = action
            action.triggered.connect(lambda _=False, m=mode: self.apply_sort(mode=m))
        self._sort_actions["added"].setChecked(True)
        menu.addSeparator()
        self._descending_action = menu.addAction("Descending order")
        self._descending_action.setCheckable(True)
        self._descending_action.triggered.connect(lambda _=False: self.apply_sort())
        menu.aboutToShow.connect(self._sync_sort_menu)
        return menu

    def _sync_sort_menu(self):
        proxy = self.model.proxy_model
        mode = proxy.sort_mode or "added"
        if mode in self._sort_actions:
            self._sort_actions[mode].setChecked(True)
        self._descending_action.setChecked(bool(proxy.sort_descending) and proxy.sort_mode is not None)

    def apply_sort(self, mode=None):
        if mode is None:
            checked = self._sort_group.checkedAction()
            mode = checked.data() if checked is not None else "added"
        descending = self._descending_action.isChecked()
        self.model.proxy_model.set_custom_sort(mode, descending)
        label = dict(self.SORT_CHOICES).get(mode, mode)
        self.sort_button.setText("Sort: " + label.split(" (")[0] + (" \u25BC" if descending else " \u25B2"))
        self.changed.emit()

    # ---- state
    def refresh(self):
        folders = all_folders(get_app())
        if self.current and self.current not in folders:
            self.current = ""
        for layout in (self.path_row, self.chip_row):
            while layout.count():
                item = layout.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
        # breadcrumb: Project > A > B
        parts, path = [""], ""
        for name in (self.current.split(SEP) if self.current else []):
            path = join(path, name)
            parts.append(path)
        for number, target in enumerate(parts):
            label = "Project" if not target else leaf(target)
            chip = FolderChip(label, target)
            chip.setEnabled(target != self.current)
            chip.clicked.connect(lambda _=False, t=target: self.open_folder(t))
            chip.dropped.connect(lambda ids, t=target: self.move_to(ids, t))
            self.path_row.addWidget(chip)
            if number < len(parts) - 1:
                self.path_row.addWidget(QtWidgets.QLabel(">"))
        for folder in children(folders, self.current):
            chip = FolderChip("\U0001F4C1 " + leaf(folder), folder)
            chip.clicked.connect(lambda _=False, t=folder: self.open_folder(t))
            chip.dropped.connect(lambda ids, t=folder: self.move_to(ids, t))
            chip.customContextMenuRequested.connect(lambda pos, c=chip: self.folder_menu(c, pos))
            self.chip_row.addWidget(chip)
        self.model.refresh_folder_cache()
        self.model.proxy_model.invalidateFilter()

    def open_folder(self, path):
        self.current = path
        self.refresh()
        self.changed.emit()

    # ---- actions
    def new_folder(self):
        name, ok = QtWidgets.QInputDialog.getText(self.window, "New folder", "Folder name")
        name = clean_name(name) if ok else ""
        if not name:
            return
        path = join(self.current, name)
        folders = all_folders(get_app())
        if path in folders:
            self.open_folder(path)
            return
        store_folders(get_app(), folders + [path])
        self.refresh()

    def folder_menu(self, chip, pos):
        menu = QtWidgets.QMenu(self)
        rename = menu.addAction("Rename...")
        delete = menu.addAction("Delete folder (files move up)")
        chosen = menu.exec_(chip.mapToGlobal(pos))
        if chosen is rename:
            name, ok = QtWidgets.QInputDialog.getText(self.window, "Rename folder", "Folder name", text=leaf(chip.path))
            if ok and clean_name(name):
                self.rename(chip.path, clean_name(name))
        elif chosen is delete:
            self.delete(chip.path)

    def rename(self, old, name):
        new = join(parent_of(old), name)
        if new == old:
            return
        app = get_app()
        folders = [new + f[len(old):] if (f == old or f.startswith(old + SEP)) else f for f in all_folders(app)]
        for file in File.filter():
            folder = file.data.get("folder", "") or ""
            if folder == old or folder.startswith(old + SEP):
                file.data["folder"] = new + folder[len(old):]
                file.save()
        store_folders(app, folders)
        if self.current == old or self.current.startswith(old + SEP):
            self.current = new + self.current[len(old):]
        self.refresh()

    def delete(self, path):
        app = get_app()
        up = parent_of(path)
        folders = [f for f in all_folders(app) if f != path]
        folders = [(up + f[len(path):] if up else f[len(path) + 1:]) if f.startswith(path + SEP) else f for f in folders]
        for file in File.filter():
            folder = file.data.get("folder", "") or ""
            if folder == path or folder.startswith(path + SEP):
                rest = folder[len(path):].lstrip(SEP)
                file.data["folder"] = join(up, rest) if rest else up
                file.save()
        store_folders(app, folders)
        if self.current == path or self.current.startswith(path + SEP):
            self.current = up
        self.refresh()

    def move_to(self, ids, folder):
        count = move_files(ids, folder)
        self.refresh()
        if count:
            self.window.statusBar.showMessage("Moved %d file%s to %s." % (count, "" if count == 1 else "s", folder or "Project"), 4000)

    def move_selected_menu(self, menu, file_ids):
        """Add 'Move to folder' to a file's context menu."""
        if not file_ids:
            return
        sub = menu.addMenu("Move to folder")
        folders = all_folders(get_app())
        sub.addAction("Project (top level)", lambda: self.move_to(file_ids, ""))
        for folder in folders:
            sub.addAction(folder, lambda f=folder: self.move_to(file_ids, f))
        sub.addSeparator()
        sub.addAction("New folder...", lambda: self._move_to_new(file_ids))

    def _move_to_new(self, file_ids):
        name, ok = QtWidgets.QInputDialog.getText(self.window, "New folder", "Folder name")
        name = clean_name(name) if ok else ""
        if not name:
            return
        path = join(self.current, name)
        store_folders(get_app(), all_folders(get_app()) + [path])
        self.move_to(file_ids, path)


def install(window):
    model = window.files_model
    bar = FolderBar(window, model)
    window.file_folders = bar
    layout = window.tabFiles
    try:
        layout.insertWidget(1, bar)
    except Exception:    # pylint: disable=broad-except
        log.warning("Could not add the folder bar to the Project Files panel", exc_info=True)
    return bar
