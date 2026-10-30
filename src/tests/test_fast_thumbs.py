"""Unit tests for keyframe-based thumbnails (the lookup logic; ffmpeg itself is not needed)."""

import os
import tempfile
import unittest

from classes import fast_thumbs


class KeyframeLookupTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.index = {"times": [0.0, 1.0, 2.0, 10.0]}
        for number in range(1, 5):
            open(os.path.join(self.folder, "k%05d.jpg" % number), "wb").close()

    def name(self, seconds):
        path = fast_thumbs.keyframe_for_time(self.index, self.folder, seconds)
        return os.path.basename(path) if path else None

    def test_uses_last_keyframe_at_or_before_time(self):
        self.assertEqual(self.name(0.0), "k00001.jpg")
        self.assertEqual(self.name(1.5), "k00002.jpg")
        self.assertEqual(self.name(2.0), "k00003.jpg")

    def test_far_from_any_keyframe_falls_back(self):
        self.assertIsNone(self.name(8.0))    # next keyframe is 8 s back: decode the exact frame instead

    def test_after_last_keyframe_within_gap(self):
        self.assertEqual(self.name(10.5), "k00004.jpg")


if __name__ == "__main__":
    unittest.main()
