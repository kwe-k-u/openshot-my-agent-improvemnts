"""
 @file
 @brief The UI side of the LocalSend worker process

 LocalSendClient looks like LocalSendService (same callbacks, same methods the window uses) but the real service runs
 in its own process (classes/localsend_worker.py), so network and disk work for transfers never competes with the
 editor. Transfers arrive as snapshots and are mirrored into Transfer objects that the UI can read freely.
"""

import itertools
import os
import subprocess
import sys
import threading
from multiprocessing.connection import Listener

from classes import info
from classes.localsend import LocalSendService, Transfer
from classes.localsend_worker import KEY_ENV
from classes.logger import log

CALL_TIMEOUT = 30


class WorkerError(OSError):
    pass


class LocalSendClient:
    def __init__(self, alias=None, receive_dir=None):
        self.alias = alias or LocalSendService(alias).alias
        self.receive_dir = receive_dir
        self.parallel_files = 2
        self.on_devices = self.on_request = self.on_update = self.on_file = self.on_finished = None
        self.fingerprint = ""
        self.running = False
        self._devices = []
        self._transfers = {}                    # uid -> mirrored Transfer
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._calls = {}                        # call id -> {"event", "ok", "value"}
        self._conn = None
        self._proc = None
        self._send_lock = threading.Lock()

    # ---------- the worker process ----------

    @staticmethod
    def _worker_command():
        if getattr(sys, "frozen", False):
            return [sys.executable, "--localsend-worker"]
        return [sys.executable, os.path.join(info.PATH, "launch.py"), "--localsend-worker"]

    def _ensure_worker(self):
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._conn is not None:
                return
            authkey = os.urandom(16)
            listener = Listener(("127.0.0.1", 0), authkey=authkey)
            host, port = listener.address
            env = os.environ.copy()
            env[KEY_ENV] = authkey.hex()
            kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
            self._proc = subprocess.Popen(  # nosec B603 - fixed argv, no shell
                self._worker_command() + [host, str(port)], env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
            ready = threading.Event()
            result = {}

            def accept():
                try:
                    result["conn"] = listener.accept()
                except Exception as ex:    # pylint: disable=broad-except
                    result["error"] = ex
                ready.set()

            threading.Thread(target=accept, daemon=True, name="localsend-accept").start()
            if not ready.wait(20) or "conn" not in result:
                try:
                    self._proc.terminate()
                except OSError:
                    pass
                listener.close()
                raise WorkerError("The LocalSend worker process did not start")
            listener.close()
            self._conn = result["conn"]
            threading.Thread(target=self._reader, args=(self._conn,), daemon=True, name="localsend-reader").start()
            log.info("LocalSend worker started (pid %s)", self._proc.pid)
        self._call("options", {"parallel_files": self.parallel_files, "receive_dir": self.receive_dir})

    def available(self):
        """True when the worker can be started (the UI falls back to in-process networking otherwise)."""
        try:
            self._ensure_worker()
            return True
        except Exception as ex:    # pylint: disable=broad-except
            log.warning("LocalSend worker unavailable: %s", ex)
            return False

    def _post(self, *message):
        with self._send_lock:
            self._conn.send(message)

    def _call(self, name, *args, timeout=CALL_TIMEOUT):
        cid = next(self._ids)
        slot = {"event": threading.Event(), "ok": False, "value": None}
        self._calls[cid] = slot
        try:
            self._post("cmd", cid, name, args)
        except (OSError, ValueError, AttributeError) as ex:
            self._calls.pop(cid, None)
            raise WorkerError("The LocalSend worker is not running") from ex
        if not slot["event"].wait(timeout):
            self._calls.pop(cid, None)
            raise WorkerError("The LocalSend worker did not answer")
        self._calls.pop(cid, None)
        if not slot["ok"]:
            raise OSError(slot["value"])
        return slot["value"]

    def _reader(self, conn):
        try:
            while True:
                message = conn.recv()
                self._handle(message)
        except (EOFError, OSError):
            pass
        # the worker died: fail what was running so the UI never shows it stuck
        for slot in list(self._calls.values()):
            slot["value"] = "The LocalSend worker stopped"
            slot["event"].set()
        for transfer in list(self._transfers.values()):
            if not transfer.finished:
                transfer.finished, transfer.state, transfer.error = True, "failed", "The LocalSend worker stopped"
                if self.on_update:
                    self.on_update(transfer)
                if self.on_finished:
                    self.on_finished(transfer, transfer.error)
        self.running = False
        self._conn = None

    def _mirror(self, data):
        with self._lock:
            transfer = self._transfers.get(data["uid"])
            if transfer is None:
                transfer = self._transfers[data["uid"]] = Transfer.from_snapshot(data)
            else:
                transfer.apply(data)
        return transfer

    def _handle(self, message):
        kind = message[0]
        if kind == "reply":
            slot = self._calls.get(message[1])
            if slot is not None:
                slot["ok"], slot["value"] = message[2], message[3]
                slot["event"].set()
        elif kind == "devices":
            self._devices = message[1]
            if self.on_devices:
                self.on_devices(self.device_list())
        elif kind == "update":
            transfer = self._mirror(message[1])
            if self.on_update:
                self.on_update(transfer)
        elif kind == "file":
            transfer = self._transfers.get(message[1])
            if transfer is not None and self.on_file:
                self.on_file(transfer, message[2])
        elif kind == "finished":
            transfer = self._mirror(message[1])
            if self.on_update:
                self.on_update(transfer)
            if self.on_finished:
                self.on_finished(transfer, message[2] or None)
        elif kind == "request":
            transfer = self._mirror(message[2])
            threading.Thread(target=self._ask, args=(message[1], transfer), daemon=True, name="localsend-ask").start()

    def _ask(self, request_id, transfer):
        accepted = False
        try:
            accepted = bool(self.on_request and self.on_request(transfer))
        finally:
            try:
                self._post("decision", request_id, accepted)
            except (OSError, ValueError, AttributeError):
                pass

    # ---------- same surface as LocalSendService ----------

    def start(self):
        self._ensure_worker()
        reply = self._call("start", self.alias if self.alias else None, self.receive_dir)
        self.fingerprint, self.alias = reply["fingerprint"], reply["alias"]
        self.running = True

    def stop(self):
        if self._conn is not None:
            try:
                self._call("stop", timeout=10)
            except OSError:
                pass
        self.running = False

    def shutdown(self):
        """The app is closing: stop the worker process."""
        self.stop()
        try:
            if self._conn is not None:
                self._conn.close()
        except OSError:
            pass
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except OSError:
                pass

    def set_options(self):
        if self._conn is not None:
            try:
                self._call("options", {"parallel_files": self.parallel_files, "receive_dir": self.receive_dir})
            except OSError:
                pass

    def discover(self):
        if self._conn is not None:
            threading.Thread(target=lambda: self._safe("discover"), daemon=True).start()

    def probe(self, ip):
        self._ensure_worker()
        self._safe("probe", ip)

    def _safe(self, name, *args):
        try:
            self._call(name, *args)
        except OSError as ex:
            log.debug("LocalSend %s: %s", name, ex)

    def device_list(self):
        return sorted(self._devices, key=lambda d: d["alias"].lower())

    def start_send(self, device, paths):
        self._ensure_worker()
        return self._mirror(self._call("send", device, list(paths)))

    def retry(self, transfer):
        self._ensure_worker()
        data = self._call("retry", transfer.uid)
        if data is None:
            raise OSError("That transfer is no longer known to the worker")
        return self._mirror(data)

    def cancel(self, transfer):
        if self._conn is not None:
            threading.Thread(target=lambda: self._safe("cancel", transfer.uid), daemon=True).start()
