"""
 @file
 @brief Fast video thumbnails from one keyframe-only pass

 Asking libopenshot for a frame in the middle of a video seeks to the previous keyframe and decodes forward
 to the frame, which costs a few hundred milliseconds per thumbnail (a 40-thumbnail timeline strip of a
 1080p clip took ~15 s). Video editors like CapCut avoid that: they decode only the keyframes, once, in the
 background, at a small size, and reuse the result for every thumbnail.

 This module does the same with a single `ffmpeg -skip_frame nokey` run per file (about 0.4 s for the same
 clip). It writes small JPEGs, one per keyframe, plus an index of their timestamps next to the thumbnail
 cache. A thumbnail request then maps to the nearest earlier keyframe. When ffmpeg is not available or the
 keyframes are too far apart for a good thumbnail, callers fall back to the regular libopenshot path.
"""

import bisect
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from classes.logger import log

INDEX_VERSION = 3
KEYFRAME_HEIGHT = 160          # stored keyframe height in pixels (thumbnails are ~65 px high)
MAX_KEYFRAME_GAP = 5.0         # seconds: a thumbnail further than this from a keyframe is decoded exactly
BUILD_TIMEOUT = 900            # seconds allowed for one keyframe pass
MAX_CONCURRENT_BUILDS = 1     # one file at a time: each build already uses CHUNKS processes
CHUNKS = 5                     # pieces a video is split into, decoded by separate ffmpeg processes
MIN_CHUNK_SECONDS = 60         # shorter videos use fewer pieces

_SHOWINFO = re.compile(r"pts_time:\s*(-?[\d.]+)")
_ffmpeg_path = None
_ffmpeg_searched = False
_locks = {}
_locks_guard = threading.Lock()
_build_slots = threading.BoundedSemaphore(MAX_CONCURRENT_BUILDS)
_background = set()


def find_ffmpeg():
    """Path of an ffmpeg executable to use, or None. Looks next to the app, then on PATH and in MSYS2."""
    global _ffmpeg_path, _ffmpeg_searched
    if _ffmpeg_searched:
        return _ffmpeg_path
    _ffmpeg_searched = True
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    candidates = [os.environ.get("OPENSHOT_FFMPEG", ""),
                  os.path.join(exe_dir, name), os.path.join(exe_dir, "bin", name),
                  shutil.which("ffmpeg") or ""]
    if os.name == "nt":
        candidates += [r"C:\msys64\ucrt64\bin\ffmpeg.exe", r"C:\msys64\mingw64\bin\ffmpeg.exe"]
    for path in candidates:
        if path and os.path.isfile(path):
            _ffmpeg_path = path
            break
    return _ffmpeg_path


def _lock_for(key):
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _run(args, timeout):
    flags = 0
    if os.name == "nt":
        flags = 0x08000000 | 0x00004000    # CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
    return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          timeout=timeout, creationflags=flags)


def _source_stamp(path):
    stat = os.stat(path)
    return [stat.st_size, stat.st_mtime_ns]


def _read_index(folder, source):
    try:
        with open(os.path.join(folder, "index.json"), encoding="utf-8") as handle:
            index = json.load(handle)
        if index.get("version") == INDEX_VERSION and index.get("source") == _source_stamp(source):
            return index
    except (OSError, ValueError):
        pass
    return None


def load_index(source, folder):
    """The keyframe index of a file if one has been built, else None (never starts any work)."""
    return _read_index(folder, source)


def _duration(source):
    """Length of the video in seconds (via ffprobe), or 0.0 when unknown."""
    ffprobe = os.path.join(os.path.dirname(find_ffmpeg()), "ffprobe" + (".exe" if os.name == "nt" else ""))
    if not os.path.isfile(ffprobe):
        return 0.0
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        result = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", source],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=60, creationflags=flags)
        return float(result.stdout.decode().strip() or 0.0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def chunk_ranges(duration, chunks=CHUNKS, minimum=MIN_CHUNK_SECONDS):
    """Split [0, duration) into up to `chunks` equal (start, length) pieces, none shorter than `minimum` seconds."""
    count = max(1, min(int(chunks), int(duration // minimum))) if duration > 0 else 1
    if count == 1:
        return [(0.0, 0.0)]    # length 0 = the whole file
    size = duration / count
    return [(i * size, size if i < count - 1 else duration - i * size + 1.0) for i in range(count)]


def _extract_chunk(ffmpeg, source, folder, start, length):
    """One ffmpeg process: keyframes of one chunk -> (jpeg paths, their timestamps) or None."""
    os.makedirs(folder, exist_ok=True)
    args = [ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info", "-y"]
    if length > 0:
        args += ["-ss", "%.3f" % start, "-t", "%.3f" % length, "-copyts"]    # keep original timestamps
    args += ["-skip_frame", "nokey", "-i", source, "-an", "-sn", "-dn",
             "-vf", "scale=-2:%d,showinfo" % KEYFRAME_HEIGHT, "-fps_mode", "vfr", "-q:v", "5",
             os.path.join(folder, "k%05d.jpg")]
    result = _run(args, BUILD_TIMEOUT)
    times = [float(m.group(1)) for m in _SHOWINFO.finditer(result.stderr.decode("utf-8", "replace"))]
    files = sorted(n for n in os.listdir(folder) if n.endswith(".jpg"))
    if len(times) < len(files):
        return None
    return [os.path.join(folder, n) for n in files], times[:len(files)]


def build_index(source, folder):
    """Decode only the keyframes of `source` into `folder`, the file split into CHUNKS pieces that
    are decoded by separate ffmpeg processes at the same time. Returns the index dict or None."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg or not os.path.isfile(source):
        return None
    with _lock_for(folder):
        index = _read_index(folder, source)
        if index is not None:
            return index
        with _build_slots:
            shutil.rmtree(folder, ignore_errors=True)
            os.makedirs(folder, exist_ok=True)
            ranges = chunk_ranges(_duration(source))
            try:
                with ThreadPoolExecutor(max_workers=len(ranges), thread_name_prefix="keyframe-chunk") as pool:
                    jobs = [pool.submit(_extract_chunk, ffmpeg, source, os.path.join(folder, "chunk%d" % n), start, length)
                            for n, (start, length) in enumerate(ranges)]
                    parts = [job.result() for job in jobs]
            except (OSError, subprocess.SubprocessError) as ex:
                log.warning("Keyframe thumbnails failed for %s: %s", source, ex)
                shutil.rmtree(folder, ignore_errors=True)
                return None
        if any(part is None for part in parts):
            shutil.rmtree(folder, ignore_errors=True)
            return None
        entries = sorted((time, path) for files, times in parts for path, time in zip(files, times))
        times = []
        for number, (time, path) in enumerate((e for i, e in enumerate(entries)
                                               if i == 0 or e[0] - entries[i - 1][0] > 0.001), 1):
            os.replace(path, os.path.join(folder, "k%05d.jpg" % number))
            times.append(time)
        for name in os.listdir(folder):
            if name.startswith("chunk"):
                shutil.rmtree(os.path.join(folder, name), ignore_errors=True)
        if not times:
            shutil.rmtree(folder, ignore_errors=True)
            return None
        index = {"version": INDEX_VERSION, "source": _source_stamp(source), "times": times}
        with open(os.path.join(folder, "index.json"), "w", encoding="utf-8") as handle:
            json.dump(index, handle)
        return index


def build_index_later(source, folder):
    """Start building the keyframe index in a background thread (once per file)."""
    if folder in _background or not find_ffmpeg() or load_index(source, folder) is not None:
        return
    _background.add(folder)

    def work():
        try:
            build_index(source, folder)
        finally:
            _background.discard(folder)

    threading.Thread(target=work, name="keyframe-thumbs", daemon=True).start()


def first_frame(source, folder):
    """Path of a small JPEG of the first frame, made without scanning the file (cached in `folder`)."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg or not os.path.isfile(source):
        return None
    target = os.path.join(folder, "first.jpg")
    stamp = os.path.join(folder, "first.json")
    try:
        with open(stamp, encoding="utf-8") as handle:
            if json.load(handle) == _source_stamp(source) and os.path.isfile(target):
                return target
    except (OSError, ValueError):
        pass
    with _lock_for(folder + "#first"):
        os.makedirs(folder, exist_ok=True)
        args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", source, "-an", "-sn", "-dn",
                "-frames:v", "1", "-vf", "scale=-2:%d" % KEYFRAME_HEIGHT, "-q:v", "5", target]
        try:
            _run(args, 120)
        except (OSError, subprocess.SubprocessError):
            return None
        if not os.path.isfile(target):
            return None
        with open(stamp, "w", encoding="utf-8") as handle:
            json.dump(_source_stamp(source), handle)
        return target


def keyframe_for_time(index, folder, seconds):
    """JPEG path of the last keyframe at or before `seconds`; None if it is too far away to look right."""
    times = index["times"]
    position = bisect.bisect_right(times, seconds + 0.05) - 1
    if position < 0:
        position = 0
    if abs(seconds - times[position]) > MAX_KEYFRAME_GAP:
        return None
    path = os.path.join(folder, "k%05d.jpg" % (position + 1))
    return path if os.path.isfile(path) else None


def compose_thumbnail(jpeg, out_path, width, height, mask_path=""):
    """Cover-crop a keyframe to the thumbnail size, apply the rounded-corner mask and save a PNG."""
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QImage, QPainter
    image = QImage(jpeg)
    if image.isNull():
        return False
    image = image.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x, y = (image.width() - width) // 2, (image.height() - height) // 2
    image = image.copy(x, y, width, height).convertToFormat(QImage.Format_ARGB32_Premultiplied)
    if mask_path and os.path.isfile(mask_path):
        mask = QImage(mask_path)
        if not mask.isNull():
            painter = QPainter(image)
            painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            painter.drawImage(image.rect(), mask)
            painter.end()
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    return image.save(out_path, "PNG")


def make_thumbnail(source, folder, frame, fps, out_path, width, height, mask_path=""):
    """Write the thumbnail of `frame` from keyframes. Returns True when done, False to use the exact decoder."""
    if not find_ffmpeg():
        return False
    fps = float(fps or 0.0) or 30.0
    seconds = max(0.0, (int(frame) - 1) / fps)
    jpeg = None
    keyframes = os.path.join(folder, "keyframes")
    if frame <= 1:
        jpeg = first_frame(source, os.path.join(folder, "first"))
        build_index_later(source, keyframes)
    else:
        index = load_index(source, keyframes) or build_index(source, keyframes)
        if index:
            jpeg = keyframe_for_time(index, keyframes, seconds)
    if not jpeg:
        return False
    try:
        return compose_thumbnail(jpeg, out_path, width, height, mask_path)
    except Exception:  # pylint: disable=broad-except
        log.debug("Keyframe thumbnail compose failed", exc_info=True)
        return False
