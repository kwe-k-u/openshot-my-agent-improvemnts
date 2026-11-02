"""
 @file
 @brief Proxy worker: makes the smaller "optimized preview" copy of a video

 Uses ffmpeg when it is there (fast); otherwise libopenshot's own writer. Progress goes back to the editor as
 percent; cancel() stops the work and removes the partial file.
"""

import json
import os

THREADS = 4


class Cancelled(RuntimeError):
    pass


def _reader_json(path):
    import openshot
    clip = openshot.Clip(str(path))
    try:
        clip.Open()
        return json.loads(clip.Reader().Json())
    finally:
        try:
            clip.Close()
        except Exception:    # pylint: disable=broad-except
            pass


def proxy_build(job, source, output, target_width, target_height, max_width, max_height):
    """Convert `source` to a proxy video at `output`. Returns the new file's reader JSON (a dict)."""
    import openshot
    from classes import fast_proxy

    def check():
        if job.cancelled.is_set():
            raise Cancelled("canceled")

    try:
        if fast_proxy.available() and target_width > 0 and target_height > 0:
            try:
                ok = fast_proxy.build(source, output, target_width, target_height,
                                      progress=lambda percent: job.progress(percent), cancelled=check)
                if ok:
                    check()
                    return _reader_json(output)
            except Cancelled:
                raise
            except Exception:    # pylint: disable=broad-except
                pass            # ffmpeg failed: use the built-in converter below
        check()
        clip = openshot.Clip(source)
        timeline = openshot.Timeline(max_width, max_height, openshot.Fraction(30, 1), 48000, 2, openshot.LAYOUT_STEREO)
        timeline.preview_width, timeline.preview_height = max_width, max_height
        clip.ParentTimeline(timeline)
        clip.Open()
        try:
            reader = clip.Reader()
            info = json.loads(reader.Json())
            width, height = int(info.get("width", 0) or 0), int(info.get("height", 0) or 0)
            if width <= 0 or height <= 0:
                raise RuntimeError("invalid source dimensions")
            scale = min(1.0, max_width / float(width), max_height / float(height))
            tw, th = max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)
            fps = info.get("fps", {"num": 30, "den": 1})
            ratio = info.get("pixel_ratio", {"num": 1, "den": 1})
            writer = openshot.FFmpegWriter(output)
            writer.SetVideoOptions(True, "libx264", openshot.Fraction(int(fps.get("num", 30)), int(fps.get("den", 1))),
                                   tw, th, openshot.Fraction(int(ratio.get("num", 1)), int(ratio.get("den", 1))),
                                   False, False, 23)
            writer.PrepareStreams()
            if info.get("has_audio"):
                layout = openshot.LAYOUT_STEREO if int(info.get("channels", 2) or 2) > 1 else openshot.LAYOUT_MONO
                writer.SetAudioOptions(True, "aac", 48000, 2 if layout == openshot.LAYOUT_STEREO else 1, layout, 128000)
                writer.PrepareStreams()
            writer.SetOption(openshot.VIDEO_STREAM, "crf", "23")
            writer.Open()
            try:
                last = int(info.get("video_length", 0) or 0)
                if last <= 0:
                    raise RuntimeError("invalid source frame count")
                step = max(1, min(12, last // 40 or 1))
                for number in range(1, last + 1):
                    check()
                    writer.WriteFrame(reader.GetFrame(number))
                    if number == 1 or number == last or number % step == 0:
                        job.progress(int(number * 100.0 / last))
            finally:
                writer.Close()
        finally:
            clip.Close()
            clip.ParentTimeline(None)
        check()
        return _reader_json(output)
    except BaseException:
        try:
            if os.path.exists(output):
                os.remove(output)
        except OSError:
            pass
        raise


HANDLERS = {"proxy_build": proxy_build}
