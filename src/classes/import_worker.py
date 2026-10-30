"""
 @file
 @brief Background media-import worker process

 The UI process starts this worker (see classes/import_manager.py) with:
     <python or exe> [launch.py] --import-worker <host> <port>
 and the worker connects back over a local, authenticated multiprocessing
 connection. It inspects the requested media files with a thread pool (libopenshot
 releases the GIL, so the threads run in parallel) and streams each result back as
 soon as it is ready. This keeps all file probing out of the UI process.

 Messages sent by the worker:
     ("result", index, path, file_data_or_None, duration, error_or_None)
     ("done",)
     ("fatal", message)

 This module must not import Qt (or anything that does), so the worker starts fast.
"""

import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

KEY_ENV = "OPENSHOT_IMPORT_KEY"
DLL_DIRS_ENV = "OPENSHOT_DLL_DIRS"


def _register_dll_dirs(extra_dirs=()):
    """Windows (Python 3.8+) ignores PATH when loading native module dependencies,
    so register the folders that hold libopenshot and its dependent DLLs."""
    if not hasattr(os, "add_dll_directory"):
        return

    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    candidates = list(extra_dirs)
    candidates += [p for p in os.environ.get(DLL_DIRS_ENV, "").split(os.pathsep) if p]
    candidates += [exe_dir, os.path.join(exe_dir, "lib")]

    try:
        import importlib.util
        spec = importlib.util.find_spec("openshot")
        if spec and spec.origin:
            module_dir = os.path.dirname(os.path.abspath(spec.origin))
            candidates += [module_dir, os.path.join(module_dir, "..", "bin")]
    except (ImportError, ValueError):
        pass

    seen = set()
    for path in candidates:
        path = os.path.normpath(path)
        if path in seen or not os.path.isdir(path):
            continue
        seen.add(path)
        try:
            os.add_dll_directory(path)
        except OSError:
            pass


def default_thread_count():
    """Number of probe threads: OPENSHOT_IMPORT_THREADS, or CPU count (clamped 2..8)."""
    try:
        return max(1, int(os.environ.get("OPENSHOT_IMPORT_THREADS", "")))
    except ValueError:
        return min(8, max(2, os.cpu_count() or 2))


def run_job(conn, job):
    """Inspect every requested path and stream results back over conn."""
    try:
        from classes.media_inspect import inspect_media
    except Exception as ex:  # pylint: disable=broad-except
        conn.send(("fatal", "Unable to load libopenshot in import worker: %r" % (ex,)))
        return

    max_size = int(job.get("max_size", 0))

    def probe(item):
        index, path = item
        try:
            file_data, duration = inspect_media(path, max_size, max_size)
            return index, path, file_data, duration, None
        except Exception as ex:  # pylint: disable=broad-except
            return index, path, None, 0.0, str(ex) or ex.__class__.__name__

    threads = max(1, int(job.get("threads") or default_thread_count()))
    with ThreadPoolExecutor(max_workers=threads, thread_name_prefix="import-probe") as pool:
        futures = [pool.submit(probe, item) for item in job["paths"]]
        for future in as_completed(futures):
            conn.send(("result",) + future.result())
    conn.send(("done",))


def worker_main(argv):
    """Entry point for `--import-worker <host> <port>`."""
    if len(argv) < 2:
        return 2

    host, port = argv[0], int(argv[1])
    try:
        authkey = bytes.fromhex(os.environ.pop(KEY_ENV, ""))
    except ValueError:
        return 2

    from multiprocessing.connection import Client
    try:
        conn = Client((host, port), authkey=authkey)
    except OSError:
        return 3

    try:
        job = conn.recv()
        # Use the UI process' module search path and DLL folders (it may have set them up
        # at runtime, for example when running from source), then load libopenshot
        for path in job.get("sys_path", []):
            if path not in sys.path:
                sys.path.append(path)
        _register_dll_dirs(job.get("dll_dirs", []))
        run_job(conn, job)
    except (EOFError, OSError):
        pass  # UI process went away (or cancelled by terminating us)
    finally:
        try:
            conn.close()
        except OSError:
            pass
    return 0
