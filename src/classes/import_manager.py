"""
 @file
 @brief Runs media imports in a separate worker process, with progress reporting

 The heavy part of an import (opening each file with FFmpeg to read its metadata) runs
 in a worker process (classes/import_worker.py), using a thread pool for speed. The UI
 process never blocks on it: a QTimer drains the worker's results, hands them (in the
 original file order) to the caller's `on_result` callback on the UI thread, and emits
 progress signals. If the worker cannot start or dies, the remaining files are
 inspected in-process one per timer tick, so an import always completes.
"""

import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from multiprocessing.connection import Listener

from qt_api import QObject, QTimer, pyqtSignal

from classes import import_worker, info
from classes.logger import log
from classes.media_inspect import IMPORT_READER_MAX_SIZE

POLL_INTERVAL_MS = 40
COMMIT_BUDGET_SECONDS = 0.03    # max UI-thread time spent committing results per tick
WORKER_CONNECT_TIMEOUT = 60.0   # seconds to wait for the worker to connect back


class _Batch:
    """State for one queued import request."""

    def __init__(self, paths, on_result, on_finished, max_size):
        self.paths = list(paths)
        self.total = len(self.paths)
        self.on_result = on_result
        self.on_finished = on_finished
        self.max_size = max_size

        self.received = 0           # results received (from worker or fallback)
        self.next_commit = 0        # index of the next result to hand to on_result
        self.buffer = {}            # index -> (path, file_data, duration, error)
        self.messages = queue.Queue()
        self.connected = threading.Event()
        self.proc = None
        self.listener = None
        self.worker_done = False
        self.worker_error = None
        self.fallback = False
        self.cancelled = False
        self.started = time.monotonic()
        self.last_name = ""


class ImportManager(QObject):
    """Queues import batches and runs them one at a time in a worker process."""

    progress_changed = pyqtSignal(int, int, str)  # files done, total files, current file name
    active_changed = pyqtSignal(bool)             # True while any import is running or queued

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pending = deque()
        self._current = None
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)

    @property
    def active(self):
        return self._current is not None or bool(self._pending)

    # ---- public API -----------------------------------------------------------------

    def submit(self, paths, on_result, on_finished=None, max_size=IMPORT_READER_MAX_SIZE):
        """Queue `paths` for import. `on_result(path, file_data, duration, error)` is called
        on the UI thread once per file, in the order given. `on_finished(cancelled, worker_failed)`
        is called after the last file."""
        batch = _Batch(paths, on_result, on_finished, max_size)
        if not batch.total:
            self._notify_finished(batch)
            return batch
        was_active = self.active
        self._pending.append(batch)
        if not was_active:
            self.active_changed.emit(True)
        if self._current is None:
            self._start_next()
        return batch

    def cancel(self):
        """Stop the running import (files already committed stay) and drop queued ones."""
        pending = list(self._pending)
        self._pending.clear()
        if self._current is not None:
            self._current.cancelled = True
            self._finish(self._current)
        for batch in pending:
            batch.cancelled = True
            self._notify_finished(batch)

    def shutdown(self):
        """Terminate any worker without calling back (used when the app is closing)."""
        self._pending.clear()
        batch, self._current = self._current, None
        self._timer.stop()
        if batch is not None:
            self._stop_worker(batch)

    # ---- worker process -------------------------------------------------------------

    @staticmethod
    def _worker_command():
        if getattr(sys, "frozen", False):
            return [sys.executable, "--import-worker"]
        return [sys.executable, os.path.join(info.PATH, "launch.py"), "--import-worker"]

    @staticmethod
    def _native_library_dirs():
        """Folders next to the loaded libopenshot module that may hold its DLLs"""
        try:
            import openshot
            module_dir = os.path.dirname(os.path.abspath(openshot.__file__))
        except (ImportError, AttributeError, TypeError):
            return []
        return [module_dir, os.path.join(module_dir, "..", "bin"), os.path.join(module_dir, "..", "lib")]

    def _spawn_worker(self, batch):
        authkey = os.urandom(16)
        batch.listener = Listener(("127.0.0.1", 0), authkey=authkey)
        host, port = batch.listener.address

        env = os.environ.copy()
        env[import_worker.KEY_ENV] = authkey.hex()
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        batch.proc = subprocess.Popen(  # nosec B603 - fixed argv, no shell
            self._worker_command() + [host, str(port)],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, **kwargs)

        job = {
            "paths": list(enumerate(batch.paths)),
            "threads": import_worker.default_thread_count(),
            "max_size": batch.max_size,
            "sys_path": [p for p in sys.path if p],
            "dll_dirs": self._native_library_dirs(),
        }
        threading.Thread(target=self._reader, args=(batch, job), daemon=True,
                         name="import-reader").start()
        log.info("Import worker started (pid %s) for %d files", batch.proc.pid, batch.total)

    @staticmethod
    def _reader(batch, job):
        """Forward the worker's messages into a queue (never touches Qt or the model)."""
        conn = None
        try:
            conn = batch.listener.accept()
            batch.connected.set()
            conn.send(job)
            while True:
                message = conn.recv()
                batch.messages.put(message)
                if message[0] in ("done", "fatal"):
                    break
        except Exception:  # pylint: disable=broad-except
            batch.messages.put(("eof",))
        finally:
            for closable in (conn, batch.listener):
                try:
                    if closable is not None:
                        closable.close()
                except Exception:  # pylint: disable=broad-except
                    pass

    @staticmethod
    def _stop_worker(batch):
        if batch.proc is not None and batch.proc.poll() is None:
            try:
                batch.proc.terminate()
            except OSError:
                pass
        try:
            if batch.listener is not None:
                batch.listener.close()
        except Exception:  # pylint: disable=broad-except
            pass

    # ---- batch lifecycle ------------------------------------------------------------

    def _start_next(self):
        self._current = batch = self._pending.popleft()
        self.progress_changed.emit(0, batch.total, "")
        try:
            self._spawn_worker(batch)
        except Exception as ex:  # pylint: disable=broad-except
            log.warning("Unable to start import worker, importing in-process: %s", ex)
            batch.worker_error = str(ex)
            batch.fallback = True
        self._timer.start()

    def _finish(self, batch):
        self._stop_worker(batch)
        self._current = None
        self.progress_changed.emit(batch.total, batch.total, "")
        log.info("Import finished: %d files in %.2fs%s", batch.total, time.monotonic() - batch.started,
                 " (in-process fallback used)" if batch.fallback else "")
        self._notify_finished(batch)
        if self._pending:
            self._start_next()
        else:
            self._timer.stop()
            self.active_changed.emit(False)

    @staticmethod
    def _notify_finished(batch):
        if batch.on_finished:
            try:
                batch.on_finished(batch.cancelled, bool(batch.worker_error))
            except Exception:  # pylint: disable=broad-except
                log.error("Import completion callback failed", exc_info=True)

    # ---- UI-thread polling ----------------------------------------------------------

    def _poll(self):
        batch = self._current
        if batch is None:
            self._timer.stop()
            return

        self._drain(batch)
        self._check_worker(batch)
        self._commit(batch)
        self.progress_changed.emit(batch.received, batch.total, batch.last_name)

        if batch.next_commit >= batch.total:
            self._finish(batch)

    @staticmethod
    def _drain(batch):
        while True:
            try:
                message = batch.messages.get_nowait()
            except queue.Empty:
                return
            kind = message[0]
            if kind == "result":
                _, index, path, file_data, duration, error = message
                if index >= batch.next_commit and index not in batch.buffer:
                    batch.buffer[index] = (path, file_data, duration, error)
                    batch.received += 1
            elif kind == "done":
                batch.worker_done = True
            elif kind == "fatal":
                batch.worker_error = batch.worker_error or message[1]
            elif kind == "eof" and not batch.worker_done:
                batch.worker_error = batch.worker_error or "Import worker connection closed unexpectedly"

    def _check_worker(self, batch):
        """Switch to in-process inspection if the worker failed, died, or never connected."""
        if batch.fallback:
            return

        if batch.proc is not None and not batch.connected.is_set():
            exited = batch.proc.poll() is not None
            timed_out = time.monotonic() - batch.started > WORKER_CONNECT_TIMEOUT
            if exited or timed_out:
                # Unblock the reader thread's accept(); it then reports "eof"
                self._stop_worker(batch)
                batch.worker_error = batch.worker_error or (
                    "Import worker exited before connecting" if exited else "Import worker start timed out")

        missing = batch.worker_done and batch.next_commit < batch.total and not self._has_result(batch)
        if batch.worker_error or missing:
            batch.worker_error = batch.worker_error or "Import worker finished without all results"
            log.warning("Import worker problem (%s); inspecting remaining files in-process",
                        batch.worker_error)
            self._stop_worker(batch)
            batch.fallback = True

    @staticmethod
    def _has_result(batch):
        return batch.next_commit in batch.buffer

    def _commit(self, batch):
        """Hand finished results to the caller in order, within a small time budget."""
        deadline = time.monotonic() + COMMIT_BUDGET_SECONDS
        while batch.next_commit < batch.total:
            index = batch.next_commit
            if index not in batch.buffer:
                if not batch.fallback:
                    break
                self._inspect_inline(batch, index)

            path, file_data, duration, error = batch.buffer.pop(index)
            batch.next_commit += 1
            batch.last_name = os.path.basename(path)
            try:
                batch.on_result(path, file_data, duration, error)
            except Exception:  # pylint: disable=broad-except
                log.error("Failed to add imported file %s", path, exc_info=True)
            if time.monotonic() > deadline:
                break

    @staticmethod
    def _inspect_inline(batch, index):
        """Fallback: inspect one file in this process (slow, but always available)."""
        from classes.media_inspect import inspect_media
        path = batch.paths[index]
        try:
            file_data, duration = inspect_media(path, batch.max_size, batch.max_size)
            batch.buffer[index] = (path, file_data, duration, None)
        except Exception as ex:  # pylint: disable=broad-except
            batch.buffer[index] = (path, None, 0.0, str(ex) or ex.__class__.__name__)
        batch.received += 1
