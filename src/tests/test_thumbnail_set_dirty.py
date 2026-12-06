"""Page sets and the unsaved flag: switching sets must not make unsaved edits look saved."""
import unittest


class ThumbnailSetDirtyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qt_api import QtWidgets
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        from windows.thumbnail_editor import ThumbnailEditor
        self.editor = ThumbnailEditor(None)
        self.editor.add_set(duplicate=False, name="Second")
        self.editor.add_set(duplicate=False, name="Third")
        self.editor.switch_set(0)
        self.editor.mark_saved()

    def edit_open_set(self):
        self.editor.add_text("hello", 60)
        item = self.editor.single_item()
        self.editor._after_change(item, True)

    def test_starts_clean(self):
        self.assertFalse(self.editor.is_dirty())

    def test_edit_is_dirty(self):
        self.edit_open_set()
        self.assertTrue(self.editor.is_dirty())

    def test_switching_set_keeps_unsaved_edit(self):
        self.edit_open_set()
        self.editor.switch_set(2)
        self.assertTrue(self.editor.is_dirty(), "edit in the set that was left must still count as unsaved")
        self.editor.switch_set(1)
        self.assertTrue(self.editor.is_dirty())

    def test_save_clears_it(self):
        self.edit_open_set()
        self.editor.switch_set(1)
        self.editor.mark_saved()
        self.assertFalse(self.editor.is_dirty())
        self.editor.switch_set(0)
        self.assertFalse(self.editor.is_dirty())

    def test_set_changes_count(self):
        self.editor.rename_set(1, "Renamed")
        self.assertTrue(self.editor.is_dirty())
        self.editor.mark_saved()
        self.editor.add_set(duplicate=True, name="Copy")
        self.assertTrue(self.editor.is_dirty())
        self.editor.mark_saved()
        self.editor.delete_set(len(self.editor.sets) - 1)
        self.assertTrue(self.editor.is_dirty())

    def test_loading_a_design_is_clean(self):
        self.edit_open_set()
        self.editor.load_design(self.editor.design_dict())
        self.assertFalse(self.editor.is_dirty())


if __name__ == "__main__":
    unittest.main()
