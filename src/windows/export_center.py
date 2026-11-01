"""
 @file
 @brief One Export window for videos and pictures, with the status of every export underneath

 The Video tab hosts the normal video export dialog. The Pictures tab exports pages from the photo editor as
 images or one PDF; it renders one page per event-loop turn so the editor stays usable and the Task Center shows
 the progress. Both kinds appear in the list at the bottom.
"""

import os

from qt_api import QtCore, QtGui, QtWidgets, isdeleted

from classes.app import get_app
from classes.task_hub import get_hub
from windows.task_center import TaskList

Qt = QtCore.Qt


class PicturesTab(QtWidgets.QWidget):
    def __init__(self, center):
        super().__init__()
        self.center = center
        col = QtWidgets.QVBoxLayout(self)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        col.addWidget(self.note)
        form = QtWidgets.QFormLayout()
        self.what = QtWidgets.QComboBox()
        self.what.addItem("This page", "page")
        self.what.addItem("All pages", "all")
        self.what.addItem("All pages as one PDF", "pdf")
        self.what.currentIndexChanged.connect(self._sync)
        form.addRow("Export", self.what)
        self.fmt = QtWidgets.QComboBox()
        self.fmt.addItems(["png", "jpg"])
        self.fmt_label = QtWidgets.QLabel("Format")
        form.addRow(self.fmt_label, self.fmt)
        self.name = QtWidgets.QLineEdit("page")
        self.name_label = QtWidgets.QLabel("File name")
        form.addRow(self.name_label, self.name)
        folder_row = QtWidgets.QHBoxLayout()
        self.folder = QtWidgets.QLineEdit(os.path.join(os.path.expanduser("~"), "Pictures"))
        browse = QtWidgets.QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)
        form.addRow("Save in", folder_row)
        col.addLayout(form)
        self.open_editor = QtWidgets.QPushButton("Open the photo editor")
        self.open_editor.clicked.connect(self.center.open_photo_editor)
        col.addWidget(self.open_editor)
        self.go = QtWidgets.QPushButton("Export pictures")
        self.go.setObjectName("acceptButton")
        self.go.clicked.connect(self.start)
        col.addWidget(self.go)
        col.addStretch(1)
        self._sync()

    def editor(self):
        return getattr(get_app().window, "thumbnail_editor", None)

    def refresh(self):
        editor = self.editor()
        ready = editor is not None
        self.open_editor.setVisible(not ready)
        self.go.setEnabled(ready)
        self.note.setText("Export pages of the photo editor design." if ready else
                          "The photo editor has not been opened yet, so there is nothing to export.")

    def _sync(self):
        kind = self.what.currentData()
        self.fmt.setVisible(kind != "pdf")
        self.fmt_label.setVisible(kind != "pdf")
        self.name.setText({"page": "page", "all": "page", "pdf": "catalog"}[kind])

    def _browse(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Save pictures in", self.folder.text())
        if folder:
            self.folder.setText(folder)

    def start(self):
        editor = self.editor()
        if editor is None:
            return
        folder = self.folder.text().strip()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as ex:
            QtWidgets.QMessageBox.warning(self, "Export", "Cannot use that folder: %s" % ex)
            return
        kind, name = self.what.currentData(), (self.name.text().strip() or "page")
        self.center.export_pictures(editor, kind, folder, name, self.fmt.currentText())


class ExportCenter(QtWidgets.QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window_ref = window
        self.setWindowTitle("Export")
        self.setModal(False)
        self.resize(820, 760)
        col = QtWidgets.QVBoxLayout(self)
        self.tabs = QtWidgets.QTabWidget()
        self.video_holder = QtWidgets.QWidget()
        self.video_layout = QtWidgets.QVBoxLayout(self.video_holder)
        self.video_layout.setContentsMargins(0, 0, 0, 0)
        self.pictures = PicturesTab(self)
        self.tabs.addTab(self.video_holder, "Video")
        self.tabs.addTab(self.pictures, "Pictures")
        col.addWidget(self.tabs, 1)
        col.addWidget(QtWidgets.QLabel("Status"))
        self.status = TaskList(kinds=("video", "pictures"))
        self.status.setFixedHeight(150)
        col.addWidget(self.status)
        self.video = None
        self._jobs = []
        self.new_video_dialog()

    # ---- the video export dialog lives in the first tab
    def new_video_dialog(self):
        from windows.export import Export
        if self.video is not None and not isdeleted(self.video):
            self.video.deleteLater()
        dialog = Export(self)
        dialog.setWindowFlags(Qt.Widget)
        dialog.host = self
        dialog.finished.connect(lambda _r, d=dialog: self._video_finished(d))
        self.video_layout.addWidget(dialog)
        dialog.show()
        for button in (dialog.close_button, dialog.background_button):
            button.setVisible(False)
        self.video = dialog

    def _video_finished(self, dialog):
        if dialog is not self.video:
            return
        QtCore.QTimer.singleShot(0, self._rebuild_video)

    def _rebuild_video(self):
        self.new_video_dialog()

    def video_busy(self):
        return self.video is not None and not isdeleted(self.video) and self.video.exporting

    def show_tab(self, which):
        self.tabs.setCurrentIndex(1 if which == "pictures" else 0)
        self.pictures.refresh()
        self.show()
        self.raise_()
        self.activateWindow()

    def open_photo_editor(self):
        window = self.window_ref
        if getattr(window, "thumbnail_editor", None) is None:
            window.actionModeThumbnail.trigger()
        self.pictures.refresh()

    # ---- pictures
    def export_pictures(self, editor, kind, folder, name, fmt):
        editor.snapshot_page()
        if kind == "page":
            indexes = [editor.current]
        else:
            indexes = list(range(len(editor.pages)))
        hub = get_hub()
        target = os.path.join(folder, "%s.pdf" % name) if kind == "pdf" else folder
        title = "%d page%s to %s" % (len(indexes), "" if len(indexes) == 1 else "s", os.path.basename(target) or target)
        task = hub.add("pictures", title, on_open=lambda: self.show_tab("pictures"))
        job = {"task": task, "editor": editor, "indexes": indexes, "kind": kind, "folder": folder, "name": name,
               "fmt": fmt, "images": [], "done": 0, "cancel": False, "target": target}
        task.on_cancel = lambda j=job: j.__setitem__("cancel", True)
        hub.update(task, state="running", progress=0.0, path=target)
        self._jobs.append(job)
        QtCore.QTimer.singleShot(0, lambda: self._step(job))

    def _step(self, job):
        hub, task, editor = get_hub(), job["task"], job["editor"]
        if job["cancel"]:
            hub.update(task, state="cancelled", detail="Cancelled")
            self._jobs.remove(job)
            return
        try:
            total = len(job["indexes"])
            if job["done"] < total:
                index = job["indexes"][job["done"]]
                image = editor.render_page_image(index)
                if job["kind"] == "pdf":
                    job["images"].append(image)
                else:
                    number = index + 1
                    path = os.path.join(job["folder"], "%s-%02d.%s" % (job["name"], number, job["fmt"])) \
                        if job["kind"] == "all" else os.path.join(job["folder"], "%s.%s" % (job["name"], job["fmt"]))
                    if not image.save(path, quality=95):
                        raise OSError("could not write " + path)
                job["done"] += 1
                hub.update(task, progress=job["done"] / float(total + (1 if job["kind"] == "pdf" else 0)),
                           detail="Page %d of %d" % (job["done"], total))
                QtCore.QTimer.singleShot(0, lambda: self._step(job))
                return
            if job["kind"] == "pdf":
                editor.write_pdf_images(job["images"], job["target"])
            hub.update(task, state="done", detail="%d file%s saved" % (1 if job["kind"] == "pdf" else total, "" if total == 1 else "s"))
        except Exception as ex:    # pylint: disable=broad-except
            hub.update(task, state="failed", detail=str(ex))
        self._jobs.remove(job)
        try:
            self.window_ref.statusBar.showMessage("Picture export %s" % task.state, 8000)
        except Exception:    # pylint: disable=broad-except
            pass
