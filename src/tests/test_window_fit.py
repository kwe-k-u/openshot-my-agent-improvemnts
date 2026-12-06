import unittest

from qt_api import QRect
from classes.window_fit import fitted

AVAIL = QRect(0, 0, 1536, 824)          # 1920x1080 at 125 % with the taskbar
MARGINS = (1, 30, 1, 1)                 # left, top (title bar), right, bottom


class WindowFitTests(unittest.TestCase):
    def test_a_window_that_fits_is_left_alone(self):
        geo = QRect(300, 200, 800, 450)
        self.assertEqual(fitted(geo, MARGINS, AVAIL, (0, 0)), geo)

    def test_a_too_tall_window_is_shrunk_with_its_title_bar_on_screen(self):
        out = fitted(QRect(338, 30, 860, 820), MARGINS, AVAIL, (400, 300))
        self.assertEqual(out.top() - MARGINS[1], 0)
        self.assertEqual(out.height(), 824 - 31)

    def test_a_title_bar_above_the_screen_comes_down(self):
        out = fitted(QRect(200, -170, 500, 300), MARGINS, AVAIL, (0, 0))
        self.assertEqual(out.topLeft().y(), 30)
        self.assertEqual(out.size(), QRect(0, 0, 500, 300).size())

    def test_a_window_off_the_bottom_right_moves_back(self):
        out = fitted(QRect(1400, 700, 500, 300), MARGINS, AVAIL, (0, 0))
        self.assertLessEqual(out.right() + MARGINS[2], AVAIL.right())
        self.assertLessEqual(out.bottom() + MARGINS[3], AVAIL.bottom())

    def test_content_bigger_than_the_screen_keeps_the_title_bar_first(self):
        out = fitted(QRect(100, 100, 600, 900), MARGINS, AVAIL, (600, 900))
        self.assertGreaterEqual(out.top() - MARGINS[1], 0)


if __name__ == "__main__":
    unittest.main()
