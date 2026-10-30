"""
 @file
 @brief Unit tests for background media import (worker job, manager, folder scan)
 """

import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

PATH = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if PATH not in sys.path:
    sys.path.append(PATH)

from qt_api import QApplication, QEventLoop, QTimer  # noqa: E402
from tests.qt_test_app import get_or_create_app  # noqa: E402

from classes import import_worker  # noqa: E402
from classes.import_manager import ImportManager, _Batch  # noqa: E402
from windows.models.files_model import FilesModel  # noqa: E402


class FakeConnection:
    """Collects what the worker would send to the UI process."""

    def __init__(self):
        self.sent = []

    def send(self, message):
        self.sent.append(message)


class FolderScanTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="osq-folder-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        for rel in ("b.mp4", "a.MOV", "notes.txt", "Thumbs.db", ".hidden.mp4",
                    os.path.join("sub", "song.mp3"), os.path.join("sub", "deeper", "pic.jpg"),
                    os.path.join(".cache", "clip.mp4")):
            full = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            open(full, "w").close()

    def relative(self, paths):
        return [os.path.relpath(p, self.root).replace(os.sep, "/") for p in paths]

    def test_finds_media_in_subfolders_and_skips_other_files(self):
        found = self.relative(FilesModel.find_media_in_folder(self.root))
        # Each folder's own files come before the files in its subfolders
        self.assertEqual(found, ["a.MOV", "b.mp4", "sub/song.mp3", "sub/deeper/pic.jpg"])

    def test_non_recursive_scan_stays_in_top_folder(self):
        found = self.relative(FilesModel.find_media_in_folder(self.root, recursive=False))
        self.assertEqual(found, ["a.MOV", "b.mp4"])


class WorkerJobTests(unittest.TestCase):
    def test_run_job_streams_every_result_then_done(self):
        def fake_inspect(path, _width, _height):
            if path.endswith("bad.mp4"):
                raise RuntimeError("unreadable")
            return {"path": path}, 1.5

        conn = FakeConnection()
        job = {"paths": [(0, "a.mp4"), (1, "bad.mp4"), (2, "c.mp4")], "threads": 3, "max_size": 128}
        with patch("classes.media_inspect.inspect_media", side_effect=fake_inspect):
            import_worker.run_job(conn, job)

        results = {m[1]: m for m in conn.sent if m[0] == "result"}
        self.assertEqual(sorted(results), [0, 1, 2])
        self.assertEqual(results[0][3], {"path": "a.mp4"})
        self.assertIsNone(results[0][5])
        self.assertIsNone(results[1][3])
        self.assertIn("unreadable", results[1][5])
        self.assertEqual(conn.sent[-1], ("done",))

    def test_thread_count_can_be_configured(self):
        with patch.dict(os.environ, {"OPENSHOT_IMPORT_THREADS": "3"}):
            self.assertEqual(import_worker.default_thread_count(), 3)
        with patch.dict(os.environ, {"OPENSHOT_IMPORT_THREADS": "nonsense"}):
            self.assertTrue(2 <= import_worker.default_thread_count() <= 8)


class ImportManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = get_or_create_app(lambda: QApplication([]))

    def wait_until(self, predicate, timeout_ms=10000):
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if predicate() else None)
        timer.start(10)
        QTimer.singleShot(timeout_ms, loop.quit)
        (getattr(loop, "exec_", None) or loop.exec)()
        timer.stop()
        return predicate()

    def test_results_are_committed_in_original_order_even_if_received_out_of_order(self):
        manager = ImportManager()
        committed = []
        batch = _Batch(["a", "b", "c"], lambda path, *_: committed.append(path), None, 128)
        for index in (2, 0, 1):
            batch.messages.put(("result", index, "abc"[index], {"path": "abc"[index]}, 1.0, None))
        batch.messages.put(("done",))

        manager._drain(batch)
        self.assertEqual(batch.received, 3)
        self.assertTrue(batch.worker_done)
        manager._commit(batch)
        self.assertEqual(committed, ["a", "b", "c"])
        self.assertEqual(batch.next_commit, 3)

    def test_imports_in_process_when_worker_cannot_start(self):
        results, finished = [], []
        manager = ImportManager()

        def fake_inspect(path, _width, _height):
            if path == "bad.mp4":
                raise RuntimeError("no reader")
            return {"path": path}, 2.0

        with patch.object(ImportManager, "_spawn_worker", side_effect=OSError("cannot start")), \
                patch("classes.media_inspect.inspect_media", side_effect=fake_inspect):
            manager.submit(["one.mp4", "bad.mp4", "two.mp4"],
                           lambda path, data, duration, error: results.append((path, data, error)),
                           lambda cancelled, worker_failed: finished.append((cancelled, worker_failed)))
            self.assertTrue(self.wait_until(lambda: bool(finished)))

        self.assertEqual([r[0] for r in results], ["one.mp4", "bad.mp4", "two.mp4"])
        self.assertEqual(results[0][1], {"path": "one.mp4"})
        self.assertIsNone(results[1][1])
        self.assertIn("no reader", results[1][2])
        self.assertEqual(finished, [(False, True)])  # finished, not cancelled, worker had failed
        self.assertFalse(manager.active)

    def test_empty_submission_finishes_immediately(self):
        finished = []
        ImportManager().submit([], lambda *_: None, lambda cancelled, failed: finished.append((cancelled, failed)))
        self.assertEqual(finished, [(False, False)])


if __name__ == "__main__":
    unittest.main()
