"""
 @file
 @brief Worker processes: heavy jobs run in their own process, so the editor stays responsive

 The editor starts a worker on first use with
     <python or exe> [launch.py] --worker <name> <host> <port>
 and the worker connects back over a local, authenticated multiprocessing connection. A worker is a module in
 classes/workers/ with a HANDLERS dict {method name: function(job, *args, **kwargs)}. Every call runs on its own
 thread inside the worker (up to THREADS at once), so a worker can use as many cores as it needs, and several calls
 can be in flight together.

 Editor side:
     worker = get_worker("media")
     result = worker.call("thumbnail", path, ...)               # waits; use from background threads
     worker.submit("waveform", path, on_done=callback)           # returns at once; callback(result, error) on a thread
     worker.cancel(job_id)
 A job's handler gets `job`: job.progress(data) sends progress to the editor, job.cancelled is set by cancel().
 If a worker dies the calls waiting on it fail with WorkerError and the next call starts a fresh one. Callers fall
 back to doing the work themselves when a worker cannot be started (see WorkerError.unavailable).

 This module must not import Qt, so workers start fast.
"""

import importlib
import itertools
import os
import subprocess
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from multiprocessing.connection import Client, Listener

KEY_ENV = "OPENSHOT_WORKER_KEY"
THREADS = max(4, (os.cpu_count() or 2) * 2)
START_TIMEOUT = 25


class WorkerError(Exception):
    def __init__(self, message, unavailable=False):
        super().__init__(message)
        self.unavailable = unavailable      # True: the worker could not be started or died; do the work in-process


class Job:
    """What a handler sees inside the worker."""

    def __init__(self, job_id, post, ask=None):
        self.id, self._post, self._ask = job_id, post, ask
        self.cancelled = threading.Event()

    def progress(self, data):
        self._post(("progress", self.id, data))

    def ask(self, method, *args, timeout=3700):
        """Ask the editor process something and wait for its answer (the editor sets WorkerProcess.on_request)."""
        return self._ask(method, args, timeout)


# ------------------------------------------------------------------ the editor side

class WorkerProcess:
    def __init__(self, name, python_path=None):
        self.name = name
        self._lock = threading.RLock()
        self._ids = itertools.count(1)
        self._calls = {}                    # id -> {"event", "ok", "value", "progress"}
        self._conn = None
        self._proc = None
        self._send = threading.Lock()
        self.on_event = None                # callback(event name, data), on the reader thread
        self.on_request = None              # callback(method, args) -> value, answers Job.ask() from the worker
        self._answers = ThreadPoolExecutor(max_workers=8, thread_name_prefix="worker-answer-" + name)
        self.failed = False                 # could not start: callers should use their in-process path
        self.python_path = python_path

    # ---- process
    @staticmethod
    def _command(name):
        if getattr(sys, "frozen", False):
            return [sys.executable, "--worker", name]
        from classes import info
        return [sys.executable, os.path.join(info.PATH, "launch.py"), "--worker", name]

    @staticmethod
    def _dll_dirs():
        try:
            import openshot
            folder = os.path.dirname(os.path.abspath(openshot.__file__))
            return [folder, os.path.join(folder, "..", "bin"), os.path.join(folder, "..", "lib")]
        except (ImportError, AttributeError, TypeError):
            return []

    def _ensure(self):
        with self._lock:
            if self._conn is not None and self._proc is not None and self._proc.poll() is None:
                return
            if self.failed:
                raise WorkerError("the %s worker could not be started" % self.name, True)
            self._conn = None
            authkey = os.urandom(16)
            listener = Listener(("127.0.0.1", 0), authkey=authkey)
            host, port = listener.address
            env = os.environ.copy()
            env[KEY_ENV] = authkey.hex()
            kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
            try:
                self._proc = subprocess.Popen(  # nosec B603 - fixed argv, no shell
                    self._command(self.name) + [host, str(port)], env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
            except OSError as ex:
                listener.close()
                self.failed = True
                raise WorkerError("could not start the %s worker: %s" % (self.name, ex), True) from ex
            accepted = {}
            ready = threading.Event()

            def accept():
                try:
                    accepted["conn"] = listener.accept()
                except Exception:    # pylint: disable=broad-except
                    pass
                ready.set()

            threading.Thread(target=accept, daemon=True, name="worker-accept-" + self.name).start()
            if not ready.wait(START_TIMEOUT) or "conn" not in accepted:
                try:
                    self._proc.terminate()
                except OSError:
                    pass
                listener.close()
                self.failed = True
                raise WorkerError("the %s worker did not start" % self.name, True)
            listener.close()
            conn = self._conn = accepted["conn"]
            conn.send(("init", [p for p in sys.path if p], self._dll_dirs()))
            threading.Thread(target=self._reader, args=(conn,), daemon=True, name="worker-reader-" + self.name).start()

    def _reader(self, conn):
        try:
            while True:
                message = conn.recv()
                kind = message[0]
                if kind == "result":
                    call = self._calls.get(message[1])
                    if call is not None:
                        call["ok"], call["value"] = message[2], message[3]
                        call["event"].set()
                elif kind == "progress":
                    call = self._calls.get(message[1])
                    if call is not None and call["progress"]:
                        try:
                            call["progress"](message[2])
                        except Exception:    # pylint: disable=broad-except
                            pass
                elif kind == "event" and self.on_event:
                    self.on_event(message[1], message[2])
                elif kind == "ask":
                    self._answers.submit(self._answer, conn, message[1], message[2], message[3])
        except (EOFError, OSError):
            pass
        # the worker is gone: release everything waiting on it
        with self._lock:
            if self._conn is conn:
                self._conn = None
        for call in list(self._calls.values()):
            if not call["event"].is_set():
                call["ok"], call["value"] = False, ("WorkerError", "the %s worker stopped" % self.name)
                call["event"].set()

    def _answer(self, conn, ask_id, method, args):
        try:
            if self.on_request is None:
                raise RuntimeError("no handler for " + method)
            reply = ("answer", ask_id, True, self.on_request(method, args))
        except BaseException as ex:    # pylint: disable=broad-except
            reply = ("answer", ask_id, False, str(ex))
        try:
            with self._send:
                conn.send(reply)
        except (OSError, ValueError):
            pass

    # ---- calls
    def call(self, method, *args, timeout=None, progress=None, job_ids=None, **kwargs):
        """Run `method` in the worker and wait for its result. Raises WorkerError (unavailable=True when the worker
        is not there) or RuntimeError with the handler's message. `progress(data)` receives the job's progress."""
        self._ensure()
        job_id = next(self._ids)
        slot = {"event": threading.Event(), "ok": False, "value": None, "progress": progress}
        self._calls[job_id] = slot
        if job_ids is not None:
            job_ids.append(job_id)
        try:
            with self._send:
                self._conn.send(("call", job_id, method, args, kwargs))
        except (OSError, ValueError, AttributeError) as ex:
            self._calls.pop(job_id, None)
            raise WorkerError("the %s worker is not running" % self.name, True) from ex
        try:
            if not slot["event"].wait(timeout):
                self.cancel(job_id)
                raise WorkerError("the %s worker took too long" % self.name)
        finally:
            self._calls.pop(job_id, None)
        if not slot["ok"]:
            kind, text = slot["value"]
            if kind == "WorkerError":
                raise WorkerError(text, True)
            raise RuntimeError(text)
        return slot["value"]

    def submit(self, method, *args, on_done=None, progress=None, job_ids=None, **kwargs):
        """Like call() on a helper thread. on_done(result, error) runs there when finished."""

        def run():
            result = error = None
            try:
                result = self.call(method, *args, progress=progress, job_ids=job_ids, **kwargs)
            except Exception as ex:    # pylint: disable=broad-except
                error = ex
            if on_done:
                on_done(result, error)

        threading.Thread(target=run, daemon=True, name="worker-call-" + self.name).start()

    def cancel(self, job_id):
        try:
            with self._send:
                if self._conn is not None:
                    self._conn.send(("cancel", job_id))
        except (OSError, ValueError):
            pass

    def shutdown(self):
        with self._lock:
            conn, proc, self._conn = self._conn, self._proc, None
        try:
            if conn is not None:
                conn.send(("bye",))
                conn.close()
        except (OSError, ValueError):
            pass
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                except OSError:
                    pass

    @property
    def pid(self):
        return self._proc.pid if self._proc is not None else None


_workers = {}
_workers_lock = threading.Lock()


def get_worker(name):
    with _workers_lock:
        if name not in _workers:
            _workers[name] = WorkerProcess(name)
        return _workers[name]


def shutdown_all():
    for worker in list(_workers.values()):
        worker.shutdown()


# ------------------------------------------------------------------ the worker side

def serve(argv):
    """Entry point for `--worker <name> <host> <port>`."""
    if len(argv) < 3:
        return 2
    name, host, port = argv[0], argv[1], int(argv[2])
    try:
        authkey = bytes.fromhex(os.environ.pop(KEY_ENV, ""))
    except ValueError:
        return 2
    try:
        conn = Client((host, port), authkey=authkey)
    except OSError:
        return 3
    send_lock = threading.Lock()
    jobs = {}
    asks = {}                                # ask id -> {"event", "ok", "value"}
    ask_ids = itertools.count(1)

    def post(message):
        with send_lock:
            try:
                conn.send(message)
            except (OSError, ValueError):
                os._exit(0)                 # the editor is gone

    try:
        init = conn.recv()
        for path in init[1]:
            if path not in sys.path:
                sys.path.append(path)
        from classes.import_worker import _register_dll_dirs
        _register_dll_dirs(init[2])
        module = importlib.import_module("classes.workers." + name)
        handlers = module.HANDLERS
        if hasattr(module, "start"):
            module.start(lambda event, data: post(("event", event, data)))
    except Exception:    # pylint: disable=broad-except
        traceback.print_exc()
        return 4
    pool = ThreadPoolExecutor(max_workers=getattr(module, "THREADS", THREADS), thread_name_prefix="worker-" + name)

    def ask(method, args, timeout):
        ask_id = next(ask_ids)
        slot = asks[ask_id] = {"event": threading.Event(), "ok": False, "value": None}
        post(("ask", ask_id, method, args))
        try:
            if not slot["event"].wait(timeout):
                raise TimeoutError("the editor did not answer")
        finally:
            asks.pop(ask_id, None)
        if not slot["ok"]:
            raise RuntimeError(slot["value"])
        return slot["value"]

    def run(job_id, method, args, kwargs):
        job = jobs[job_id] = Job(job_id, post, ask)
        try:
            func = handlers[method]
            post(("result", job_id, True, func(job, *args, **kwargs)))
        except BaseException as ex:    # pylint: disable=broad-except
            post(("result", job_id, False, (ex.__class__.__name__, "%s\n%s" % (ex, traceback.format_exc(limit=3)))))
        finally:
            jobs.pop(job_id, None)

    try:
        while True:
            message = conn.recv()
            if message[0] == "call":
                pool.submit(run, *message[1:])
            elif message[0] == "cancel":
                job = jobs.get(message[1])
                if job is not None:
                    job.cancelled.set()
            elif message[0] == "answer":
                slot = asks.get(message[1])
                if slot is not None:
                    slot["ok"], slot["value"] = message[2], message[3]
                    slot["event"].set()
            elif message[0] == "bye":
                break
    except (EOFError, OSError):
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        try:
            conn.close()
        except OSError:
            pass
    return 0
