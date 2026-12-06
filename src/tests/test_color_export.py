"""Preview and export must show the same picture: the grade is the same code in both, and the exported file has to
be tagged with the colour matrix it was encoded with so that other players decode it the way the editor did."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

PATH = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if PATH not in sys.path:
    sys.path.append(PATH)

import openshot  # noqa: E402
from qt_api import QApplication, QImage, QColor, QPainter  # noqa: E402

APP = QApplication.instance() or QApplication([])

PATCHES = [(128, 128, 128), (200, 200, 200), (60, 60, 60), (224, 172, 140),
           (90, 140, 220), (70, 150, 60), (200, 40, 40), (180, 180, 170)]
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


def constant(value):
    return {"Points": [{"co": {"X": 1.0, "Y": float(value)}, "interpolation": 0}]}


def make_chart(path, width, height):
    image = QImage(width, height, QImage.Format_RGB888)
    painter = QPainter(image)
    step = width // len(PATCHES)
    for index, rgb in enumerate(PATCHES):
        painter.fillRect(index * step, 0, step, height, QColor(*rgb))
    painter.end()
    image.save(path)
    return step


def make_timeline(source, width, height, grade=None):
    timeline = openshot.Timeline(width, height, openshot.Fraction(30, 1), 44100, 2, openshot.LAYOUT_STEREO)
    clip = openshot.Clip(source)
    clip.Layer(1)
    clip.End(2.0)
    effect = None
    if grade:
        effect = openshot.EffectInfo().CreateEffect("ColorGrade")
        effect.SetJson(json.dumps(grade))
        clip.AddEffect(effect)
    timeline.AddClip(clip)
    timeline.Open()
    timeline.keep_alive = (clip, effect)    # the Python wrappers own the clip and effect
    return timeline


def export(timeline, path, width, height, frames=6):
    writer = openshot.FFmpegWriter(path)
    writer.SetVideoOptions(True, "libx264", openshot.Fraction(30, 1), width, height,
                           openshot.Fraction(1, 1), False, False, 20000000)
    writer.PrepareStreams()
    writer.WriteHeader()
    writer.Open()
    writer.WriteFrame(timeline, 1, frames)
    writer.WriteTrailer()
    writer.Close()


def patch_colours(image, step, height):
    return [tuple(c * 255 for c in (image.pixelColor(i * step + step // 2, height // 2).redF(),
                                     image.pixelColor(i * step + step // 2, height // 2).greenF(),
                                     image.pixelColor(i * step + step // 2, height // 2).blueF()))
            for i in range(len(PATCHES))]


GRADE = {"class_name": "ColorGrade", "type": "ColorGrade", "id": "g1", "layer": 0, "position": 0, "start": 0,
         "end": 3, "duration": 3, "temperature": constant(0.5), "contrast": constant(0.2), "saturation": constant(1.2)}


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg / ffprobe not on the path")
class ExportMatchesPreview(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="osh-colour-")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_case(self, width, height, expected_space):
        source = os.path.join(self.dir, "chart.png")
        step = make_chart(source, width, height)
        out = os.path.join(self.dir, "out.mp4")
        timeline = make_timeline(source, width, height, GRADE)
        export(timeline, out, width, height)
        timeline.Close()

        preview_timeline = make_timeline(source, width, height, GRADE)
        preview_png = os.path.join(self.dir, "preview.png")
        preview_timeline.GetFrame(3).Save(preview_png, 1.0)
        preview_timeline.Close()

        tags = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v", "-show_entries",
                               "stream=color_space,color_range,color_primaries,color_transfer", "-of", "json", out],
                              capture_output=True, text=True, check=True)
        stream = json.loads(tags.stdout)["streams"][0]
        self.assertEqual(stream.get("color_space"), expected_space)
        self.assertEqual(stream.get("color_primaries"), expected_space)
        self.assertEqual(stream.get("color_range"), "tv")

        decoded_png = os.path.join(self.dir, "decoded.png")
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", out, "-vf", r"select=eq(n\,3)", "-vframes", "1", decoded_png],
                       check=True)
        preview = patch_colours(QImage(preview_png), step, height)
        decoded = patch_colours(QImage(decoded_png), step, height)
        for patch, (a, b) in enumerate(zip(preview, decoded)):
            for channel in range(3):
                self.assertLessEqual(abs(a[channel] - b[channel]), 5,
                                     "patch %d channel %d: preview %s, export %s" % (patch, channel, a, b))

    def test_hd_export_is_rec709_and_matches_preview(self):
        self.run_case(1280, 720, "bt709")

    def test_sd_export_is_rec601_and_matches_preview(self):
        self.run_case(640, 360, "smpte170m")

    def test_ungraded_export_keeps_the_original_colours(self):
        source = os.path.join(self.dir, "chart.png")
        step = make_chart(source, 1280, 720)
        out = os.path.join(self.dir, "plain.mp4")
        timeline = make_timeline(source, 1280, 720)
        export(timeline, out, 1280, 720)
        timeline.Close()
        decoded_png = os.path.join(self.dir, "plain.png")
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", out, "-vf", r"select=eq(n\,3)", "-vframes", "1", decoded_png],
                       check=True)
        decoded = patch_colours(QImage(decoded_png), step, 720)
        for patch, (expected, got) in enumerate(zip(PATCHES, decoded)):
            for channel in range(3):
                self.assertLessEqual(abs(expected[channel] - got[channel]), 5,
                                     "patch %d: expected %s, got %s" % (patch, expected, got))


if __name__ == "__main__":
    unittest.main()
