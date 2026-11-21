"""
 @file
 @brief "LocalSend" window: receive files from, and send exported videos to, other devices running LocalSend

 The LocalSend service runs on its own threads. LocalSendManager turns its callbacks into Qt signals so widgets
 and the project are only touched from the UI thread. Receiving is off until the user switches it on here.
"""

import json
import os
import threading

from qt_api import QtCore, QtWidgets, QAction, QObject, pyqtSignal

from classes import info
from classes.app import get_app
from classes.localsend import DECISION_TIMEOUT, LocalSendService
from classes.localsend_client import LocalSendClient
from classes.logger import log

Qt = QtCore.Qt
CONFIG_FILE = os.path.join(info.USER_PATH, "localsend.json")


def _size(num):
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return "%d %s" % (num, unit) if unit == "B" else "%.1f %s" % (num, unit)
        num /= 1024.0


def _rate(bytes_per_second):
    return _size(bytes_per_second) + "/s"


class LocalSendManager(QObject):
    """Owns the service for the main window and the (single) LocalSend dialog."""

    request = pyqtSignal(object, object)     # transfer, decision holder
    updated = pyqtSignal(object)             # a transfer was added, changed state or moved forward
    received = pyqtSignal(str)
    finished = pyqtSignal(object, str)
    devices = pyqtSignal(list)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.config = {"receive_dir": os.path.join(os.path.expanduser("~"), "Downloads", "OpenShot LocalSend"),
                       "alias": "", "import": True}
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as handle:
                self.config.update(json.load(handle))
        except (OSError, ValueError):
            pass
        # The network work runs in a worker process; if that cannot start, it runs on threads in this process.
        self.in_process = False
        self.service = None
        self._use_service(LocalSendClient(self.config["alias"] or None, self.config["receive_dir"]))
        self.transfers = []                  # newest first; kept while the window is closed
        self.request.connect(self._ask)
        self.updated.connect(self._track)
        self.finished.connect(self._report)
        self.dialog = None
        get_app().aboutToQuit.connect(self.shutdown)

    def _use_service(self, service):
        service.on_request = self._on_request
        service.on_update = self.updated.emit
        service.on_file = lambda transfer, path: self.received.emit(path)
        service.on_finished = lambda transfer, error: self.finished.emit(transfer, error or "")
        service.on_devices = self.devices.emit
        self.service = service

    def _fall_back(self, reason):
        """The worker process could not be used: carry on with the service inside this process."""
        log.warning("LocalSend worker unavailable (%s); using threads in the main process", reason)
        old = self.service
        fresh = LocalSendService(old.alias or None, old.receive_dir)
        self.in_process = True
        self._use_service(fresh)

    def shutdown(self):
        if hasattr(self.service, "shutdown"):
            self.service.shutdown()
        else:
            self.service.stop()

    def apply_options(self):
        """Settings that can change while the app runs."""
        try:
            count = int(get_app().get_settings().get("localsend-parallel-files") or 2)
        except (TypeError, ValueError):
            count = 2
        self.service.parallel_files = max(1, count)
        if hasattr(self.service, "set_options"):
            self.service.set_options()

    # ---------- menu ----------

    def add_menu_action(self, menu, anchor=None):
        _ = get_app()._tr
        self.action = QAction(_("LocalSend (Receive / Send Files)..."), self)
        self.action.setObjectName("actionLocalSend")
        self.action.setToolTip(_("Transfer files to and from other devices running LocalSend"))
        self.action.triggered.connect(lambda checked=False: self.show_dialog())
        if anchor is not None:
            menu.insertAction(anchor, self.action)
        else:
            menu.addAction(self.action)

    def save_config(self):
        try:
            os.makedirs(info.USER_PATH, exist_ok=True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as handle:
                json.dump(self.config, handle)
        except OSError as ex:
            log.warning("Could not save LocalSend settings: %s", ex)

    # ---------- receiving ----------

    def _on_request(self, transfer):
        """Service thread: ask on the UI thread and wait for the answer."""
        holder = {"event": threading.Event(), "accepted": False}
        self.request.emit(transfer, holder)
        holder["event"].wait(DECISION_TIMEOUT + 5)
        return holder["accepted"]

    def _ask(self, transfer, holder):
        _ = get_app()._tr
        names = [f["fileName"] for f in transfer.files.values()]
        shown = "\n".join(names[:8]) + ("\n..." if len(names) > 8 else "")
        box = QtWidgets.QMessageBox(self.window)
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setWindowTitle(_("Incoming files"))
        box.setText(_("%(device)s wants to send you %(count)d file(s) (%(size)s):") % {
            "device": transfer.peer.get("alias", "?"), "count": len(names), "size": _size(transfer.total)})
        box.setInformativeText(shown)
        box.setStandardButtons(QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
        box.setDefaultButton(QtWidgets.QMessageBox.No)
        QtCore.QTimer.singleShot(DECISION_TIMEOUT * 1000, box.reject)
        holder["accepted"] = box.exec_() == QtWidgets.QMessageBox.Yes
        holder["event"].set()

    def _import(self, transfer):
        """Add a received batch to the project. Only called once the whole transfer has succeeded."""
        if not self.config.get("import", True):
            return
        paths = [transfer.paths[fid] for fid in transfer.files if fid in transfer.done and fid in transfer.paths]
        paths = [path for path in paths if os.path.isfile(path)]
        if not paths:
            return
        try:
            self.window.files_model.process_urls([QtCore.QUrl.fromLocalFile(path) for path in paths],
                                                 background=True)
            self.window.refreshFilesSignal.emit()
        except Exception:    # pylint: disable=broad-except
            log.warning("Could not add received files to the project", exc_info=True)

    # ---------- transfers ----------

    def _track(self, transfer):
        if transfer not in self.transfers:
            self.transfers.insert(0, transfer)
            del self.transfers[50:]
        self._sync_task(transfer)

    def _sync_task(self, transfer):
        """Mirror the transfer in the Task Center so it can be followed (and its window reopened) from anywhere."""
        from classes.task_hub import get_hub
        hub = get_hub()
        task = hub.find(transfer.direction, id(transfer))
        peer = transfer.peer.get("alias", "?")
        if task is None:
            names = [f.get("fileName", "") for f in transfer.files.values()]
            label = names[0] if len(names) == 1 else "%d files" % len(names)
            title = ("Sending %s to %s" if transfer.direction == "send" else "Receiving %s from %s") % (label, peer)
            task = hub.add(transfer.direction, title, key=id(transfer), on_open=lambda: self.show_dialog(),
                           on_cancel=lambda t=transfer: self.cancel(t))
            if transfer.direction == "send":
                task.on_retry = lambda t=transfer: self.retry_safely(t)
        state = {"waiting": "queued", "active": "running", "done": "done", "failed": "failed",
                 "cancelled": "cancelled"}.get(transfer.state, "running")
        detail = "%s of %s" % (_size(transfer.sent), _size(transfer.total)) if transfer.total else ""
        if transfer.speed and state == "running":
            detail += "  (%s)" % _rate(transfer.speed)
        if transfer.error:
            detail = transfer.error
        hub.update(task, state=state, progress=(transfer.sent / float(transfer.total)) if transfer.total else -1.0,
                   detail=detail)

    def _report(self, transfer, error):
        """A transfer ended. Failures are shown even when the LocalSend window is closed."""
        _ = get_app()._tr
        if not error:
            message = _("LocalSend: transfer with %s complete") % transfer.peer.get("alias", "?")
            if transfer.direction == "receive":
                self._import(transfer)
        elif transfer.state == "cancelled":
            message = _("LocalSend: transfer with %s cancelled") % transfer.peer.get("alias", "?")
        else:
            message = _("LocalSend: transfer with %(device)s failed: %(error)s") % {
                "device": transfer.peer.get("alias", "?"), "error": error}
        try:
            self.window.statusBar().showMessage(message, 15000)
        except Exception:    # pylint: disable=broad-except
            pass
        if error and transfer.state == "failed" and (self.dialog is None or not self.dialog.isVisible()):
            self.show_dialog()

    def cancel(self, transfer):
        self.service.cancel(transfer)

    def send(self, device, paths):
        """Start sending; returns the Transfer. Raises OSError when it cannot even be started."""
        self.apply_options()
        try:
            return self.service.start_send(device, paths)
        except OSError as ex:
            if self.in_process:
                raise
            self._fall_back(ex)
            self.apply_options()
            return self.service.start_send(device, paths)

    def retry(self, transfer):
        self.apply_options()
        try:
            return self.service.retry(transfer)
        except OSError as ex:
            if "no longer" in str(ex) or self.in_process:
                raise
            self._fall_back(ex)
            return self.service.retry(transfer)

    def retry_safely(self, transfer):
        try:
            self.retry(transfer)
        except OSError as ex:
            QtWidgets.QMessageBox.warning(self.window, "LocalSend", get_app()._tr("Could not try again: %s") % ex)

    def clear_finished(self):
        self.transfers[:] = [t for t in self.transfers if not t.finished]

    def start_receiving(self):
        self.service.alias = self.config["alias"] or self.service.alias
        self.service.receive_dir = self.config["receive_dir"]
        self.apply_options()
        try:
            self.service.start()
        except OSError as ex:
            if self.in_process or "Address already in use" in str(ex) or "10048" in str(ex):
                raise
            self._fall_back(ex)
            self.service.start()

    def stop_receiving(self):
        self.service.stop()

    # ---------- window ----------

    def show_dialog(self, files=None):
        if self.dialog is None:
            self.dialog = LocalSendDialog(self, self.window)
        if files:
            self.dialog.add_files(files)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        if self.service.running:
            self.service.discover()


class LocalSendDialog(QtWidgets.QDialog):
    sent_done = pyqtSignal(str)

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        _ = get_app()._tr
        self.manager = manager
        self.setWindowTitle(_("LocalSend"))
        self.setMinimumWidth(560)
        col = QtWidgets.QVBoxLayout(self)

        # --- receive ---
        recv_box = QtWidgets.QGroupBox(_("Receive from other devices"))
        recv = QtWidgets.QVBoxLayout(recv_box)
        self.receive_check = QtWidgets.QCheckBox(_("Visible to other devices (receive files)"))
        self.receive_check.toggled.connect(self._toggle_receive)
        recv.addWidget(self.receive_check)
        self.receive_status = QtWidgets.QLabel("")
        self.receive_status.setWordWrap(True)
        recv.addWidget(self.receive_status)
        folder_row = QtWidgets.QHBoxLayout()
        self.folder_edit = QtWidgets.QLineEdit(manager.config["receive_dir"])
        self.folder_edit.setReadOnly(True)
        browse = QtWidgets.QPushButton(_("Change..."))
        browse.clicked.connect(self._choose_folder)
        folder_row.addWidget(QtWidgets.QLabel(_("Save to:")))
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(browse)
        recv.addLayout(folder_row)
        self.import_check = QtWidgets.QCheckBox(_("Add received files to the project"))
        self.import_check.setChecked(manager.config.get("import", True))
        self.import_check.toggled.connect(self._toggle_import)
        recv.addWidget(self.import_check)
        col.addWidget(recv_box)

        # --- send ---
        send_box = QtWidgets.QGroupBox(_("Send to another device"))
        send = QtWidgets.QVBoxLayout(send_box)
        send.addWidget(QtWidgets.QLabel(_("Files to send:")))
        self.file_list = QtWidgets.QListWidget()
        self.file_list.setMaximumHeight(90)
        send.addWidget(self.file_list)
        file_row = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton(_("Add Files..."))
        add.clicked.connect(self._pick_files)
        clear = QtWidgets.QPushButton(_("Clear"))
        clear.clicked.connect(self.file_list.clear)
        file_row.addWidget(add)
        file_row.addWidget(clear)
        file_row.addStretch(1)
        send.addLayout(file_row)
        send.addWidget(QtWidgets.QLabel(_("Nearby devices:")))
        self.device_list = QtWidgets.QListWidget()
        self.device_list.setMinimumHeight(110)
        send.addWidget(self.device_list)
        send_row = QtWidgets.QHBoxLayout()
        self.scan_button = QtWidgets.QPushButton(_("Scan Network"))
        self.scan_button.clicked.connect(self._scan)
        manual = QtWidgets.QPushButton(_("Add by IP..."))
        manual.clicked.connect(self._add_by_ip)
        self.send_button = QtWidgets.QPushButton(_("Send"))
        self.send_button.setProperty("dialogRole", "primary")
        self.send_button.clicked.connect(self._send)
        send_row.addWidget(self.scan_button)
        send_row.addWidget(manual)
        send_row.addStretch(1)
        send_row.addWidget(self.send_button)
        send.addLayout(send_row)
        col.addWidget(send_box)

        xfer_box = QtWidgets.QGroupBox(_("Transfers"))
        xfer = QtWidgets.QVBoxLayout(xfer_box)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels([_("Device"), _("Files"), _("Progress"), _("Speed"), _("Status")])
        self.tree.setMinimumHeight(130)
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.tree.header().setStretchLastSection(True)
        self.tree.setColumnWidth(0, 170)
        self.tree.setColumnWidth(1, 120)
        self.tree.setColumnWidth(2, 130)
        self.tree.setColumnWidth(3, 90)
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        xfer.addWidget(self.tree)
        xfer_row = QtWidgets.QHBoxLayout()
        self.cancel_button = QtWidgets.QPushButton(_("Cancel Transfer"))
        self.cancel_button.clicked.connect(self._cancel_selected)
        self.retry_button = QtWidgets.QPushButton(_("Retry"))
        self.retry_button.setToolTip(_("Send the same files to the same device again"))
        self.retry_button.clicked.connect(self._retry_selected)
        self.clear_button = QtWidgets.QPushButton(_("Clear Finished"))
        self.clear_button.clicked.connect(self._clear_finished)
        xfer_row.addWidget(self.cancel_button)
        xfer_row.addWidget(self.retry_button)
        xfer_row.addWidget(self.clear_button)
        xfer_row.addStretch(1)
        xfer.addLayout(xfer_row)
        col.addWidget(xfer_box)
        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        col.addWidget(self.status)

        self.rows = {}                       # id(transfer) -> (item, progress bar)
        manager.devices.connect(self._fill_devices)
        manager.updated.connect(self._refresh)
        manager.received.connect(lambda path: self.status.setText(_("Received %s") % os.path.basename(path)))
        for transfer in reversed(manager.transfers):
            self._refresh(transfer)
        self._update_buttons()
        self._fill_devices(manager.service.device_list())
        self.receive_check.setChecked(manager.service.running)
        self._update_receive_status()

    # ---------- receive controls ----------

    def _toggle_receive(self, on):
        manager = self.manager
        if on and not manager.service.running:
            try:
                manager.start_receiving()
            except Exception as ex:    # pylint: disable=broad-except
                log.warning("LocalSend could not start: %s", ex, exc_info=True)
                self.receive_check.blockSignals(True)
                self.receive_check.setChecked(False)
                self.receive_check.blockSignals(False)
                QtWidgets.QMessageBox.warning(self, "LocalSend", get_app()._tr(
                    "LocalSend could not start. Port 53317 may be in use by the LocalSend app, or the "
                    "'cryptography' Python package is missing.\n\n%s") % ex)
        elif not on and manager.service.running:
            manager.stop_receiving()
        self._update_receive_status()

    def _update_receive_status(self):
        _ = get_app()._tr
        service = self.manager.service
        if service.running:
            from classes.localsend import local_addresses
            self.receive_status.setText(_("Visible as \"%(alias)s\" at %(ip)s. Every transfer asks you first.") % {
                "alias": service.alias, "ip": ", ".join(local_addresses()) or "?"})
        else:
            self.receive_status.setText(_("Off. Other devices cannot see this computer."))

    def _choose_folder(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, get_app()._tr("Save received files to"),
                                                            self.manager.config["receive_dir"])
        if folder:
            self.manager.config["receive_dir"] = folder
            self.manager.service.receive_dir = folder
            self.folder_edit.setText(folder)
            self.manager.save_config()

    def _toggle_import(self, on):
        self.manager.config["import"] = on
        self.manager.save_config()

    # ---------- send controls ----------

    def add_files(self, paths):
        existing = {self.file_list.item(i).data(Qt.UserRole) for i in range(self.file_list.count())}
        for path in paths:
            if path not in existing and os.path.isfile(path):
                item = QtWidgets.QListWidgetItem("%s  (%s)" % (os.path.basename(path), _size(os.path.getsize(path))))
                item.setData(Qt.UserRole, path)
                self.file_list.addItem(item)

    def _pick_files(self):
        paths, _filter = QtWidgets.QFileDialog.getOpenFileNames(self, get_app()._tr("Choose files to send"))
        self.add_files(paths)

    def _fill_devices(self, devices):
        selected = self._selected_device()
        self.device_list.clear()
        for device in devices:
            item = QtWidgets.QListWidgetItem("%s  (%s)" % (device["alias"], device["ip"]))
            item.setData(Qt.UserRole, device)
            self.device_list.addItem(item)
            if selected and selected["fingerprint"] == device["fingerprint"]:
                self.device_list.setCurrentItem(item)

    def _selected_device(self):
        item = self.device_list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def _scan(self):
        service = self.manager.service
        if not service.running:
            # Scanning needs our identity; start receiving so others can reply and see us too.
            self.receive_check.setChecked(True)
            return
        self.status.setText(get_app()._tr("Scanning the network..."))
        service.discover()

    def _add_by_ip(self):
        ip, ok = QtWidgets.QInputDialog.getText(self, "LocalSend", get_app()._tr("IP address of the other device:"))
        ip = ip.strip()
        if not (ok and ip):
            return
        if not self.manager.service.running:
            self.receive_check.setChecked(True)
        threading.Thread(target=self.manager.service.probe, args=(ip,), daemon=True).start()

    def _send(self):
        _ = get_app()._tr
        device = self._selected_device()
        paths = [self.file_list.item(i).data(Qt.UserRole) for i in range(self.file_list.count())]
        if not paths:
            self.status.setText(_("Add at least one file to send."))
            return
        if not device:
            self.status.setText(_("Choose a device to send to."))
            return
        service = self.manager.service
        if not service.fingerprint and self.manager.in_process:
            # Sending needs a device identity even when receiving is off.
            from classes.localsend import certificate_fingerprint, ensure_certificate
            try:
                ensure_certificate()
                service.fingerprint = certificate_fingerprint()
            except Exception as ex:    # pylint: disable=broad-except
                self.status.setText(_("Could not create the device certificate: %s") % ex)
                return
        self.status.setText("")
        try:
            self.manager.send(device, paths)
        except OSError as ex:
            self.status.setText(_("Could not start sending: %s") % ex)

    # ---------- transfers list ----------

    def _refresh(self, transfer):
        _ = get_app()._tr
        row = self.rows.get(id(transfer))
        if row is None:
            item = QtWidgets.QTreeWidgetItem()
            item.setData(0, Qt.UserRole, transfer)
            bar = QtWidgets.QProgressBar()
            bar.setRange(0, 100)
            bar.setTextVisible(True)
            self.tree.insertTopLevelItem(0, item)
            self.tree.setItemWidget(item, 2, bar)
            self.rows[id(transfer)] = row = (item, bar)
        item, bar = row
        alias = transfer.peer.get("alias", "?")
        sending = transfer.direction == "send"
        item.setText(0, (_("To %s") if sending else _("From %s")) % alias)
        item.setText(1, "%d (%s)" % (len(transfer.files), _size(transfer.total)))
        # 99% at most until the other device has confirmed every file
        percent = 100 if transfer.state == "done" else (min(99, int(100 * transfer.sent / transfer.total)) if transfer.total else 0)
        bar.setValue(percent)
        # Green when the transfer worked, red when it failed, grey when cancelled
        from windows.task_center import color_bar
        color_bar(bar, transfer.state)
        bar.setFormat({"failed": _("Failed"), "cancelled": _("Cancelled")}.get(transfer.state, "%p%"))
        attempt = _(" (attempt %d)") % transfer.attempt if transfer.attempt > 1 else ""
        if transfer.state == "waiting":
            text = _("Waiting for %s to accept...") % alias
        elif transfer.state == "active":
            text = _("Sending...") if sending else _("Receiving...")
        elif transfer.state == "done":
            text = _("Complete")
        elif transfer.state == "cancelled":
            text = _("Cancelled")
        else:
            text = _("Failed: %s") % transfer.error
        text += attempt
        item.setText(4, text)
        item.setToolTip(4, text)
        item.setText(3, _rate(transfer.speed) if transfer.speed and transfer.state in ("active", "done") else "")
        self._update_buttons()

    def _selected_transfer(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    def _update_buttons(self):
        transfer = self._selected_transfer()
        self.cancel_button.setEnabled(bool(transfer and not transfer.finished))
        self.retry_button.setEnabled(bool(transfer and transfer.direction == "send"
                                          and transfer.state in ("failed", "cancelled")))
        self.clear_button.setEnabled(any(t.finished for t in self.manager.transfers))

    def _retry_selected(self):
        transfer = self._selected_transfer()
        if transfer is not None:
            self.manager.retry_safely(transfer)

    def _cancel_selected(self):
        transfer = self._selected_transfer()
        if transfer and not transfer.finished:
            self.manager.cancel(transfer)

    def _clear_finished(self):
        self.manager.clear_finished()
        for key, (item, _bar) in list(self.rows.items()):
            if item.data(0, Qt.UserRole).finished:
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(item))
                del self.rows[key]
        self._update_buttons()
