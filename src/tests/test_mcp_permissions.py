"""Unit tests for the MCP access rules (no editor needed)."""

import os
import tempfile
import unittest

from classes.mcp import permissions as p


class PermissionTests(unittest.TestCase):
    def setUp(self):
        self.store = p.AgentStore(os.path.join(tempfile.mkdtemp(), "agents.json"))

    def test_token_is_hashed_and_authenticates(self):
        agent, token = self.store.add_agent("A", "editor")
        self.assertNotIn(token, open(self.store.path).read())
        self.assertEqual(self.store.authenticate(token)["id"], agent["id"])
        self.assertIsNone(self.store.authenticate("osmcp_wrong"))
        self.assertIsNone(self.store.authenticate(""))

    def test_new_token_cancels_the_old_one(self):
        agent, old = self.store.add_agent("A")
        new = self.store.new_token(agent["id"])
        self.assertIsNone(self.store.authenticate(old))
        self.assertIsNotNone(self.store.authenticate(new))

    def test_levels(self):
        observer, _ = self.store.add_agent("o", "observer")
        producer, _ = self.store.add_agent("p", "producer")
        self.assertEqual(self.store.mode(observer, "edit"), "deny")
        self.assertEqual(self.store.mode(producer, "export"), "ask")
        self.assertEqual(self.store.mode(producer, "raw"), "deny")

    def test_folder_scope_blocks_escape(self):
        root = tempfile.mkdtemp()
        self.assertTrue(p.within(os.path.join(root, "a.mp4"), [root]))
        self.assertFalse(p.within(os.path.join(root, "..", "x.mp4"), [root]))
        self.assertFalse(p.within(root + "-other", [root]))
        self.assertFalse(p.within(os.path.join(root, "a.mp4"), []))

    def test_classify(self):
        self.assertEqual(p.classify_method("clip.list"), "observe")
        self.assertEqual(p.classify_method("clip.set"), "edit")
        self.assertEqual(p.classify_method("file.import"), "import")
        self.assertEqual(p.classify_method("export.start"), "export")
        self.assertEqual(p.classify_method("export.status"), "observe")
        self.assertEqual(p.classify_method("project.open"), "project")

    def test_batches_need_every_inner_category(self):
        needs = p.command_needs("edit.apply", {"commands": [{"method": "clip.set", "params": {}},
                                                              {"method": "project.save", "params": {}}]})
        self.assertEqual(needs, {"edit", "export"})

    def test_nested_paths_are_found(self):
        found = p.command_paths("edit.apply", {"commands": [{"method": "file.import", "params": {"path": "/a/b.mp4"}}]})
        self.assertEqual(found, ["/a/b.mp4"])

    def test_rate_limit(self):
        agent = {"id": "x", "rate": 2}
        limiter = p.RateLimiter()
        self.assertEqual([limiter.allow(agent) for _ in range(3)], [True, True, False])


if __name__ == "__main__":
    unittest.main()
