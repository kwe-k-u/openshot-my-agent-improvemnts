"""
 @file
 @brief One Export window for the video timeline, photo editor pages and thumbnails, with the status of every export

 Tick what to export: the video timeline (the usual video export settings are shown below), and/or the pages of the
 photo editor you pick, as images or as one PDF. One Export button starts everything that is ticked. Pictures render
 one page per event-loop turn so the editor stays usable and the Task Center shows the progress. Each export shows in
 the list at the bottom, and when one finishes you can carry on by sending it with LocalSend.
"""

import os

from qt_api import QtCore, QtGui, QtWidgets, isdeleted

from classes.app import get_app
from classes.task_hub import get_hub
from windows.task_center import TaskList

Qt = QtCore.Qt
EVERY_SET = -1     # "Every set" in the page set list


class PicturesPart(QtWidgets.QWidget):
    """Which pages, in what form, and where to."""

    def __init__(self, center):
        super().__init__()
        self.center = center
        col = QtWidgets.QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        col.addWidget(self.note)
        # Which page set (the photo editor can hold several, e.g. one per city)
        set_row = QtWidgets.QHBoxLayout()
        self.set_label = QtWidgets.QLabel("Page set")
        self.set_pick = QtWidgets.QComboBox()
        self.set_pick.currentIndexChanged.connect(lambda _i: self._set_changed())
        set_row.addWidget(self.set_label)
        set_row.addWidget(self.set_pick, 1)
        col.addLayout(set_row)
        pages_row = QtWidgets.QHBoxLayout()
        self.pages = QtWidgets.QListWidget()
        self.pages.setViewMode(QtWidgets.QListView.IconMode)
        self.pages.setFlow(QtWidgets.QListView.LeftToRight)
        self.pages.setWrapping(True)
        self.pages.setResizeMode(QtWidgets.QListView.Adjust)
        self.pages.setMovement(QtWidgets.QListView.Static)
        self.pages.setIconSize(QtCore.QSize(56, 56))
        self.pages.setMinimumHeight(96)
        self.pages.setMaximumHeight(130)
        pages_row.addWidget(self.pages, 1)
        side = QtWidgets.QVBoxLayout()
        for text, slot in (("All pages", lambda: self.check_all(True)), ("No pages", lambda: self.check_all(False)),
                           ("This page", self.check_current)):
            button = QtWidgets.QPushButton(text)
            button.clicked.connect(slot)
            side.addWidget(button)
        side.addStretch(1)
        pages_row.addLayout(side)
        col.addLayout(pages_row)
        form = QtWidgets.QFormLayout()
        self.how = QtWidgets.QComboBox()
        self.how.addItem("A picture for each page", "images")
        self.how.addItem("One PDF with the pages in order", "pdf")
        self.how.currentIndexChanged.connect(self._sync)
        form.addRow("Save as", self.how)
        self.fmt = QtWidgets.QComboBox()
        self.fmt.addItems(["png", "jpg"])
        self.fmt_label = QtWidgets.QLabel("Format")
        form.addRow(self.fmt_label, self.fmt)
        self.name = QtWidgets.QLineEdit("page")
        form.addRow("File name", self.name)
        folder_row = QtWidgets.QHBoxLayout()
        self.folder = QtWidgets.QLineEdit(os.path.join(os.path.expanduser("~"), "Pictures"))
        browse = QtWidgets.QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)
        form.addRow("Save in", folder_row)
        col.addLayout(form)
        self._sync()

    def editor(self):
        return getattr(get_app().window, "thumbnail_editor", None)

    def chosen_set(self):
        """Index of the page set to export, or EVERY_SET for all of them."""
        data = self.set_pick.currentData()
        return EVERY_SET if data is None else int(data)

    def _fill_sets(self, editor):
        names = editor.set_names() if hasattr(editor, "set_names") else ["Main"]
        current = self.set_pick.currentData()
        self.set_pick.blockSignals(True)
        self.set_pick.clear()
        for index, name in enumerate(names):
            self.set_pick.addItem(name + (" (open)" if index == getattr(editor, "set_index", 0) else ""), index)
        if len(names) > 1:
            self.set_pick.addItem("Every set (a folder for each)", EVERY_SET)
        wanted = current if current is not None else getattr(editor, "set_index", 0)
        found = self.set_pick.findData(wanted)
        self.set_pick.setCurrentIndex(found if found >= 0 else 0)
        self.set_pick.blockSignals(False)
        many = len(names) > 1
        self.set_label.setVisible(many)
        self.set_pick.setVisible(many)

    def _set_changed(self):
        self._filling = True
        try:
            self._list_pages()
        finally:
            self._filling = False

    def refresh(self):
        """List the pages of the photo editor design, keeping what was ticked."""
        editor = self.editor()
        if editor is None:
            self.pages.clear()
            self.note.setText("The photo editor has not been opened yet, so there are no pages to export.")
            self.pages.setEnabled(False)
            self.set_label.setVisible(False)
            self.set_pick.setVisible(False)
            return
        editor.snapshot_page()
        self._fill_sets(editor)
        self._list_pages()

    def _list_pages(self):
        editor = self.editor()
        if editor is None:
            return
        ticked = {self.pages.item(row).data(Qt.UserRole) for row in range(self.pages.count())
                  if self.pages.item(row).checkState() == Qt.Checked}
        first = self.pages.count() == 0
        self.pages.clear()
        chosen = self.chosen_set()
        if chosen == EVERY_SET:
            total = sum(len(editor.set_pages(i)) for i in range(len(editor.sets)))
            self.note.setText("Every page of every set (%d pages in %d sets). Each set gets its own folder, "
                              "named after the set." % (total, len(editor.sets)))
            self.pages.setEnabled(False)
            return
        self.pages.setEnabled(True)
        open_set = chosen == getattr(editor, "set_index", 0)
        pages = editor.set_pages(chosen) if hasattr(editor, "set_pages") else editor.pages
        self.note.setText("Tick the pages to export (%d in this set)." % len(pages))
        for index in range(len(pages)):
            uid = editor._page_uid(index) if open_set else (pages[index].get("uid") or "p%d" % index)
            item = QtWidgets.QListWidgetItem("Page %d" % (index + 1))
            item.setData(Qt.UserRole, uid)
            try:
                if open_set:
                    image = editor._page_image(index, 56)
                else:
                    full = editor.render_set_page(chosen, index)
                    image = full.scaled(56, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                item.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(image)))
            except Exception:    # pylint: disable=broad-except
                pass
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if (uid in ticked or (first and open_set and index == editor.current))
                               else Qt.Unchecked)
            self.pages.addItem(item)

    def check_all(self, on):
        for row in range(self.pages.count()):
            self.pages.item(row).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def check_current(self):
        editor = self.editor()
        for row in range(self.pages.count()):
            self.pages.item(row).setCheckState(Qt.Checked if editor is not None and row == editor.current else Qt.Unchecked)

    def selected_indexes(self):
        return [row for row in range(self.pages.count()) if self.pages.item(row).checkState() == Qt.Checked]

    def _sync(self):
        pdf = self.how.currentData() == "pdf"
        self.fmt.setVisible(not pdf)
        self.fmt_label.setVisible(not pdf)
        self.name.setText("catalog" if pdf else "page")

    def _browse(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Save pictures in", self.folder.text())
        if folder:
            self.folder.setText(folder)

    def start(self):
        """Begin the picture export. Returns False when there is nothing to do or it cannot start."""
        editor = self.editor()
        if editor is not None and self.chosen_set() == EVERY_SET:
            folder = self.folder.text().strip()
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as ex:
                QtWidgets.QMessageBox.warning(self, "Export", "Cannot use that folder: %s" % ex)
                return False
            name = self.name.text().strip() or "page"
            batch = {"paths": [], "left": len(editor.set_names())}
            for set_index, set_name in enumerate(editor.set_names()):
                safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in set_name).strip() or "set"
                pages = list(range(len(editor.set_pages(set_index))))
                if self.how.currentData() == "pdf":
                    self.center.export_pictures(editor, pages, "pdf", folder, "%s-%s" % (name, safe),
                                                self.fmt.currentText(), set_index=set_index, batch=batch)
                else:
                    target = os.path.join(folder, safe)
                    os.makedirs(target, exist_ok=True)
                    self.center.export_pictures(editor, pages, "images", target, name, self.fmt.currentText(),
                                                set_index=set_index, batch=batch)
            return True
        indexes = self.selected_indexes()
        if editor is None or not indexes:
            QtWidgets.QMessageBox.information(self, "Export", "Tick at least one page to export.")
            return False
        folder = self.folder.text().strip()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as ex:
            QtWidgets.QMessageBox.warning(self, "Export", "Cannot use that folder: %s" % ex)
            return False
        self.center.export_pictures(editor, indexes, self.how.currentData(), folder,
                                    self.name.text().strip() or "page", self.fmt.currentText(),
                                    set_index=self.chosen_set())
        return True


class ExportCenter(QtWidgets.QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window_ref = window
        self.setWindowTitle("Export")
        self.setModal(False)
        self.resize(860, 820)
        col = QtWidgets.QVBoxLayout(self)

        self.pictures_group = QtWidgets.QGroupBox("Pictures and thumbnails (pages of the photo editor)")
        self.pictures_group.setCheckable(True)
        self.pictures_group.setChecked(False)
        group_col = QtWidgets.QVBoxLayout(self.pictures_group)
        self.pictures = PicturesPart(self)
        group_col.addWidget(self.pictures)
        self.video_group = QtWidgets.QGroupBox("Video (the timeline)")
        self.video_group.setCheckable(True)
        self.video_group.setChecked(True)
        self.video_layout = QtWidgets.QVBoxLayout(self.video_group)
        self.video_layout.setContentsMargins(0, 6, 0, 0)
        # The settings scroll when the screen is shorter than they are; Export and Status stay in view below
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setObjectName("exportScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        body = QtWidgets.QWidget()
        body_col = QtWidgets.QVBoxLayout(body)
        body_col.setContentsMargins(0, 0, 0, 0)
        body_col.addWidget(self.pictures_group)
        body_col.addWidget(self.video_group, 1)
        self.scroll.setWidget(body)
        col.addWidget(self.scroll, 1)
        self.video_group.toggled.connect(self._video_toggled)
        self.pictures_group.toggled.connect(self._pictures_toggled)

        self.separate = QtWidgets.QCheckBox("Render the video in a separate process (the editor stays responsive)")
        try:
            self.separate.setChecked(bool(get_app().get_settings().get("export-separate-process")))
        except Exception:    # pylint: disable=broad-except
            self.separate.setChecked(True)
        self.separate.toggled.connect(lambda on: get_app().get_settings().set("export-separate-process", bool(on)))
        col.addWidget(self.separate)
        row = QtWidgets.QHBoxLayout()
        self.offer_send = QtWidgets.QCheckBox("Offer to send each export with LocalSend when it finishes")
        self.offer_send.setChecked(True)
        row.addWidget(self.offer_send, 1)
        self.go = QtWidgets.QPushButton("Export")
        self.go.setObjectName("acceptButton")
        self.go.setMinimumWidth(140)
        self.go.clicked.connect(self.start_all)
        self.fresh = QtWidgets.QPushButton("New Export")
        self.fresh.setToolTip("Start a fresh video export: clears the last result and picks up your latest edits "
                              "and timelines (your settings are kept)")
        self.fresh.clicked.connect(self.new_export)
        row.addWidget(self.fresh)
        row.addWidget(self.go)
        col.addLayout(row)

        col.addWidget(QtWidgets.QLabel("Status"))
        self.status = TaskList(kinds=("video", "pictures"))
        self.status.setFixedHeight(130)
        col.addWidget(self.status)
        self.video = None
        self._jobs = []
        self._offer_batch = None
        self.new_video_dialog()
        self._pictures_toggled(False)

    # ---- the video export dialog lives in the video group
    # It takes a copy of the project and borrows the preview's memory while it is open, so it is only kept while this
    # window shows (or an export runs): closing the window gives the memory back, and opening it again starts fresh
    # with the latest edits and timelines.
    def new_video_dialog(self):
        from windows.export import Export
        self.release_video()
        dialog = Export(self)
        dialog.setWindowFlags(Qt.Widget)
        dialog.host = self
        dialog.finished.connect(lambda _r, d=dialog: self._video_finished(d))
        dialog.ExportEnded.connect(lambda _path, d=dialog: QtCore.QTimer.singleShot(0, lambda: self._video_ended(d)))
        self.video_layout.addWidget(dialog)
        dialog.setVisible(self.video_group.isChecked())
        self._tidy_video(dialog)
        self.video = dialog

    def release_video(self):
        """Close the video dialog (saving its settings and giving the preview its memory back), unless it is
        exporting. Returns True when there is no dialog left."""
        dialog, self.video = self.video, None
        if dialog is None or isdeleted(dialog):
            return True
        if dialog.exporting or getattr(dialog, "_batch_active", False):
            self.video = dialog
            return False
        try:
            dialog.reject()       # saves the settings and restores the preview cache; _video_finished ignores it
        except Exception:    # pylint: disable=broad-except
            from classes.logger import log
            log.warning("Could not close the video export settings", exc_info=True)
        self.video_layout.removeWidget(dialog)
        dialog.deleteLater()
        return True

    def ensure_video(self):
        if self.video is None or isdeleted(self.video):
            self.video = None
            self.new_video_dialog()
        return self.video

    def new_export(self):
        """Start over: a fresh video export with the latest edits and timelines, and no result from the last one."""
        if self.video_busy():
            QtWidgets.QMessageBox.information(self, "Export", "Wait for the current video export to finish first.")
            return
        self.new_video_dialog()

    @staticmethod
    def _tidy_video(dialog):
        """The Export button of this window starts the video too, so the dialog's own buttons are not needed."""
        for button in (dialog.close_button, dialog.background_button, dialog.export_button):
            button.setVisible(False)

    def _video_finished(self, dialog):
        if dialog is not self.video:
            return
        QtCore.QTimer.singleShot(0, self._rebuild_video)

    def _video_ended(self, dialog):
        """An export ended: "New Export" replaces the dialog's own Done button, and a closed window lets go."""
        if isdeleted(dialog) or dialog is not self.video:
            return
        self._tidy_video(dialog)
        if not self.isVisible() and not self.video_busy():
            self.release_video()

    def _rebuild_video(self):
        if self.isVisible():
            self.new_video_dialog()
        else:
            self.release_video()

    def _video_toggled(self, on):
        if on and self.isVisible():
            self.ensure_video()
        if self.video is not None and not isdeleted(self.video):
            self.video.setVisible(on)

    def _pictures_toggled(self, on):
        self.pictures.setVisible(on)
        if on:
            self.pictures.refresh()
        self.go.setEnabled(True)

    def video_busy(self):
        video = self.video
        return video is not None and not isdeleted(video) and (
            video.exporting or bool(getattr(video, "_batch_active", False)))

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            self.ensure_video()

    def hideEvent(self, event):
        super().hideEvent(event)
        # (a minimized editor hides this window too: keep everything then)
        if not event.spontaneous():
            QtCore.QTimer.singleShot(0, lambda: (not isdeleted(self)) and (not self.isVisible()) and self.release_video())

    def show_tab(self, which):
        """Open the window with Video or Pictures ticked (the other is left as the user had it)."""
        if which == "pictures":
            self.pictures_group.setChecked(True)
            self.video_group.setChecked(False)
            self.pictures.refresh()
        else:
            self.video_group.setChecked(True)
        self.show()
        self.raise_()
        self.activateWindow()

    def open_photo_editor(self):
        window = self.window_ref
        if getattr(window, "thumbnail_editor", None) is None:
            window.actionModeThumbnail.trigger()
        self.pictures.refresh()

    # ---- start
    def start_all(self):
        want_pictures, want_video = self.pictures_group.isChecked(), self.video_group.isChecked()
        if not (want_pictures or want_video):
            QtWidgets.QMessageBox.information(self, "Export", "Tick Video, Pictures, or both.")
            return
        if want_pictures and not self.pictures.start():
            return
        if want_video and not self.video_busy():
            self.ensure_video().accept()

    # ---- pictures
    def export_pictures(self, editor, indexes, kind, folder, name, fmt, set_index=None, batch=None):
        editor.snapshot_page()
        if set_index is None:
            set_index = getattr(editor, "set_index", 0)
        hub = get_hub()
        target = os.path.join(folder, "%s.pdf" % name) if kind == "pdf" else folder
        title = "%d page%s to %s" % (len(indexes), "" if len(indexes) == 1 else "s", os.path.basename(target) or target)
        task = hub.add("pictures", title, on_open=lambda: self.show_tab("pictures"))
        job = {"task": task, "editor": editor, "indexes": list(indexes), "kind": kind, "folder": folder, "name": name,
               "fmt": fmt, "images": [], "done": 0, "cancel": False, "target": target, "written": [],
               "set_index": set_index, "batch": batch}
        task.on_cancel = lambda j=job: j.__setitem__("cancel", True)
        task.on_retry = lambda: self.export_pictures(editor, indexes, kind, folder, name, fmt, set_index)
        hub.update(task, state="running", progress=0.0, path=target)
        self._jobs.append(job)
        QtCore.QTimer.singleShot(0, lambda: self._step(job))

    def _step(self, job):
        hub, task, editor = get_hub(), job["task"], job["editor"]
        if job["cancel"]:
            hub.update(task, state="cancelled", detail="Cancelled")
            self._jobs.remove(job)
            self._batch_job_ended(job.get("batch"))
            return
        try:
            total = len(job["indexes"])
            if job["done"] < total:
                index = job["indexes"][job["done"]]
                if hasattr(editor, "render_set_page"):
                    image = editor.render_set_page(job.get("set_index", 0), index)
                else:
                    image = editor.render_page_image(index)
                if job["kind"] == "pdf":
                    job["images"].append(image)
                else:
                    number = index + 1
                    path = os.path.join(job["folder"], "%s-%02d.%s" % (job["name"], number, job["fmt"])) \
                        if total > 1 else os.path.join(job["folder"], "%s.%s" % (job["name"], job["fmt"]))
                    if not image.save(path, quality=95):
                        raise OSError("could not write " + path)
                    job["written"].append(path)
                job["done"] += 1
                hub.update(task, progress=job["done"] / float(total + (1 if job["kind"] == "pdf" else 0)),
                           detail="Page %d of %d" % (job["done"], total))
                QtCore.QTimer.singleShot(0, lambda: self._step(job))
                return
            if job["kind"] == "pdf":
                editor.write_pdf_images(job["images"], job["target"])
                job["written"] = [job["target"]]
            hub.update(task, state="done", detail="%d file%s saved" % (len(job["written"]), "" if len(job["written"]) == 1 else "s"))
            task.on_send = lambda files=list(job["written"]): self.send_files(files)
            self._jobs.remove(job)
            self._finished_message(task)
            batch = job.get("batch")
            if batch is not None:
                batch["paths"].extend(job["written"])
                self._batch_job_ended(batch)
            else:
                self.export_done(job["written"])
            return
        except Exception as ex:    # pylint: disable=broad-except
            hub.update(task, state="failed", detail=str(ex))
        self._jobs.remove(job)
        self._finished_message(task)
        self._batch_job_ended(job.get("batch"))

    def _finished_message(self, task):
        try:
            self.window_ref.statusBar.showMessage("Picture export %s" % task.state, 8000)
        except Exception:    # pylint: disable=broad-except
            pass

    # ---- carrying on with LocalSend
    # ---- one LocalSend offer for a whole multi-file export (every timeline / every page set)
    def begin_offer_batch(self, jobs=None):
        """Collect finished files instead of offering each; `jobs` (when known) finishes the batch by itself
        once that many picture jobs have ended."""
        batch = {"paths": [], "left": jobs}
        self._offer_batch = batch
        return batch

    def finish_offer_batch(self, batch):
        if getattr(self, "_offer_batch", None) is batch:
            self._offer_batch = None
        self.export_done(batch["paths"])

    def _batch_job_ended(self, batch):
        if batch is None or batch.get("left") is None:
            return
        batch["left"] -= 1
        if batch["left"] <= 0:
            self.finish_offer_batch(batch)

    def export_done(self, paths):
        """An export finished: offer to send it on (when asked to)."""
        batch = getattr(self, "_offer_batch", None)
        if batch is not None:
            batch["paths"].extend(paths)
            return
        paths = [p for p in paths if p and os.path.isfile(p)]
        if not paths or not self.offer_send.isChecked():
            return
        QtCore.QTimer.singleShot(0, lambda: self._ask_send(paths))

    def _ask_send(self, paths):
        names = "\n".join(os.path.basename(p) for p in paths[:6]) + ("\n..." if len(paths) > 6 else "")
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setWindowTitle("Export finished")
        box.setText("%d file%s saved. Send %s to another device with LocalSend?" % (
            len(paths), "" if len(paths) == 1 else "s", "it" if len(paths) == 1 else "them"))
        box.setInformativeText(names)
        send = box.addButton("Send with LocalSend...", QtWidgets.QMessageBox.AcceptRole)
        box.addButton("Not now", QtWidgets.QMessageBox.RejectRole)
        box.exec_()
        if box.clickedButton() is send:
            self.send_files(paths)

    def send_files(self, paths):
        paths = [p for p in paths if os.path.isfile(p)]
        if paths:
            self.window_ref.localsend.show_dialog(files=paths)
