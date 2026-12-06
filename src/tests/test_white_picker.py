"""The white-balance eyedropper: sampling the preview and turning a click into Temperature / Tint."""
import os
import sys
import unittest

PATH = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if PATH not in sys.path:
    sys.path.append(PATH)

from qt_api import QApplication, QImage, QColor, QPoint, QRect  # noqa: E402

from classes import grade_math  # noqa: E402
from windows.white_picker import WhitePicker  # noqa: E402

APP = QApplication.instance() or QApplication([])


class FakePreview:
    """Just enough of the video widget: a frame drawn in a letterboxed viewport."""

    def __init__(self, image, viewport=QRect(0, 50, 400, 225), size=(400, 325)):
        self.current_image = image
        self._viewport = viewport
        self._size = size
        self.cursor = None

    def width(self):
        return self._size[0]

    def height(self):
        return self._size[1]

    def centeredViewport(self, _w, _h):
        return self._viewport

    def setCursor(self, cursor):
        self.cursor = cursor

    def unsetCursor(self):
        self.cursor = None


class FakeClick:
    def __init__(self, x, y, button=1):
        self._pos = QPoint(x, y)
        self._button = button

    def pos(self):
        return self._pos

    def button(self):
        return self._button


class WhitePickerTests(unittest.TestCase):
    def setUp(self):
        self.image = QImage(160, 90, QImage.Format_RGB32)
        self.image.fill(QColor(120, 130, 160))     # a bluish picture
        self.preview = FakePreview(self.image)
        self.picker = WhitePicker.__new__(WhitePicker)    # no Qt parent needed for the fake
        WhitePicker.__init__(self.picker, None)
        self.picker.vw = self.preview

    def test_samples_the_colour_under_the_click(self):
        r, g, b = self.picker.sample(QPoint(200, 150))
        self.assertAlmostEqual(r, 120 / 255, places=2)
        self.assertAlmostEqual(g, 130 / 255, places=2)
        self.assertAlmostEqual(b, 160 / 255, places=2)

    def test_a_click_outside_the_picture_picks_nothing(self):
        self.assertIsNone(self.picker.sample(QPoint(200, 10)))     # in the letterbox bar above the frame

    def test_picking_ends_the_pick_and_reports_the_colour(self):
        got = []
        self.picker.picked.connect(got.append)
        self.picker.arm()
        self.assertIsNotNone(self.preview.cursor)
        self.assertTrue(self.picker.handle_press(FakeClick(200, 150)))
        self.assertEqual(len(got), 1)
        self.assertIsNone(self.preview.cursor)
        self.assertFalse(self.picker.handle_press(FakeClick(200, 150)))    # no longer armed: click passes through

    def test_right_click_cancels(self):
        got, cancelled = [], []
        self.picker.picked.connect(got.append)
        self.picker.cancelled.connect(lambda: cancelled.append(1))
        self.picker.arm()
        self.assertTrue(self.picker.handle_press(FakeClick(200, 150, button=2)))
        self.assertEqual((got, cancelled), ([], [1]))

    def test_a_bluish_pick_asks_for_a_warmer_balance(self):
        rgb = self.picker.sample(QPoint(200, 150))
        t, n, _ = grade_math.solve_white_balance(grade_math.estimate_source(rgb, {}))
        self.assertGreater(t, 0.0)    # the light was cool, so the correction warms the picture
        fixed = grade_math.grade(rgb, {"temperature": t, "tint": n})
        self.assertLess(max(fixed) - min(fixed), 0.01)


if __name__ == "__main__":
    unittest.main()


class PanelFlowTests(unittest.TestCase):
    """What the Color panel writes after a pick (without building the whole window)."""

    def make_panel(self, clip_data):
        from unittest import mock
        from windows.color_panel import ColorPanel
        panel = ColorPanel.__new__(ColorPanel)
        clip = mock.Mock(data=clip_data)
        panel.targets = lambda: [clip]
        panel._pending = {}
        panel.written = None
        panel.pick_white_button = mock.Mock()
        panel._begin_drag = lambda: None
        panel._commit = lambda: setattr(panel, "written", dict(panel._pending))
        panel.refresh = lambda: None
        return panel

    def test_pick_writes_temperature_and_tint_in_slider_units(self):
        panel = self.make_panel({})
        panel._white_picked((120 / 255, 130 / 255, 160 / 255))    # bluish
        self.assertGreater(panel.written["temperature"], 5)           # warms it
        self.assertTrue(-100 <= panel.written["tint"] <= 100)
        self.assertEqual(set(panel.written), {"temperature", "tint"})    # one undo step for both

    def test_a_grey_pick_resets_to_neutral(self):
        panel = self.make_panel({})
        panel._white_picked((0.5, 0.5, 0.5))
        self.assertEqual(panel.written, {"temperature": 0, "tint": 0})

    def test_a_black_pick_changes_nothing(self):
        from unittest import mock
        panel = self.make_panel({})
        with mock.patch("windows.color_panel.get_app") as get_app:
            panel._white_picked((0.0, 0.0, 0.0))
            get_app.return_value.window.statusBar.showMessage.assert_called_once()
        self.assertIsNone(panel.written)
