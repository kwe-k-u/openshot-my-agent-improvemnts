"""The Python mirror of the Color Grade math: neutrality, direction of white balance and the white-balance picker."""
import unittest

from classes import grade_math as gm


class GradeMathTests(unittest.TestCase):
    def test_neutral_is_identity(self):
        for v in (0.0, 0.1, 0.5, 0.95, 1.0):
            for got in gm.grade((v, v, v), {}):
                self.assertAlmostEqual(got, v, places=9)

    def test_greys_stay_neutral_under_tone_controls(self):
        controls = {"exposure": 0.4, "contrast": 0.3, "shadows": 0.2, "highlights": -0.2, "saturation": 1.3}
        for v in (0.1, 0.4, 0.8):
            r, g, b = gm.grade((v, v, v), controls)
            self.assertAlmostEqual(r, g, places=6)
            self.assertAlmostEqual(g, b, places=6)

    def test_warm_is_warmer_and_cool_is_cooler(self):
        warm = gm.grade((0.5, 0.5, 0.5), {"temperature": 0.5})
        cool = gm.grade((0.5, 0.5, 0.5), {"temperature": -0.5})
        self.assertGreater(warm[0], warm[2])
        self.assertGreater(cool[2], cool[0])

    def test_tint_goes_green_to_magenta(self):
        magenta = gm.grade((0.5, 0.5, 0.5), {"tint": 0.6})
        green = gm.grade((0.5, 0.5, 0.5), {"tint": -0.6})
        self.assertLess(magenta[1], magenta[0])
        self.assertGreater(green[1], green[0])

    def test_warm_stays_modest(self):
        # The old grade turned grey 0.5 into (0.545, 0.492, 0.431) at 0.18; the same slider must stay subtle now.
        r, _g, b = gm.grade((0.5, 0.5, 0.5), {"temperature": 0.18})
        self.assertLess(r - b, 0.06)

    def test_out_of_range_colour_keeps_its_brightness_and_hue_order(self):
        r, g, b = gm.grade((0.9, 0.8, 0.5), {"exposure": 1.0})
        self.assertTrue(0.0 <= min(r, g, b) and max(r, g, b) <= 1.0)
        self.assertGreaterEqual(r, g)
        self.assertGreaterEqual(g, b)

    def test_picker_finds_no_correction_for_a_grey(self):
        t, n, clipped = gm.solve_white_balance((0.5, 0.5, 0.5))
        self.assertAlmostEqual(t, 0.0, places=3)
        self.assertAlmostEqual(n, 0.0, places=3)
        self.assertFalse(clipped)

    def test_picker_undoes_a_cast(self):
        for temperature, tint in ((0.5, 0.0), (-0.4, 0.2), (0.3, -0.3)):
            cast = gm.grade((0.45, 0.45, 0.45), {"temperature": temperature, "tint": tint})
            t, n, _ = gm.solve_white_balance(cast)
            fixed = gm.grade(cast, {"temperature": t, "tint": n})
            # after the picker's correction the pixel is neutral again
            self.assertLess(max(fixed) - min(fixed), 0.01, (temperature, tint, fixed))

    def test_picker_sees_through_the_current_grade(self):
        controls = {"temperature": 0.4, "contrast": 0.2, "saturation": 1.2}
        shown = gm.grade((0.4, 0.4, 0.4), controls)
        source = gm.estimate_source(shown, controls)
        for a, b in zip(source, (0.4, 0.4, 0.4)):
            self.assertAlmostEqual(a, b, places=2)

    def test_picker_ignores_black_and_reports_extreme_colours(self):
        self.assertIsNone(gm.solve_white_balance((0.0, 0.0, 0.0)))
        _t, _n, clipped = gm.solve_white_balance((1.0, 0.0, 0.0))
        self.assertTrue(clipped)


if __name__ == "__main__":
    unittest.main()
