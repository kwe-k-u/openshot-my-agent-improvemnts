"""
 @file
 @brief Fast optimized-preview (proxy) videos made with ffmpeg (about 1.9x faster than libopenshot's writer here)

 The file can be split into CHUNKS pieces converted by separate processes and joined without re-encoding.
 Measured on this machine it gives no gain (x264 already keeps all 8 cores busy), so CHUNKS is 1; raise it on a
 machine where a single conversion leaves cores idle. The proxy has a keyframe every 15 frames so scrubbing it is quick.
"""

import os
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from classes.fast_thumbs import _duration, chunk_ranges, find_ffmpeg
from classes.logger import log

CHUNKS = 1
MIN_CHUNK_SECONDS = 30


def available():
    return bool(find_ffmpeg())


def _chunk_args(ffmpeg, source, output, start, length, width, height):
    args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y"]
    if length > 0:
        args += ["-ss", "%.3f" % start, "-t", "%.3f" % length]
    args += ["-i", source, "-sn", "-dn", "-map", "0:v:0", "-map", "0:a:0?",
             "-vf", "scale=%d:%d,format=yuv420p" % (width, height),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "15",
             "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", output]
    return args


def build(source, output, width, height, progress=None, cancelled=None):
    """Write the proxy of `source` to `output` (an .mp4). `progress(percent)` and `cancelled()` are optional
    callbacks; `cancelled()` should raise to stop. Returns True on success, False if ffmpeg could not do it."""
    ffmpeg = find_ffmpeg()
    duration = _duration(source) if ffmpeg else 0.0
    if not ffmpeg or duration <= 0:
        return False
    ranges = chunk_ranges(duration, CHUNKS, MIN_CHUNK_SECONDS)
    work = tempfile.mkdtemp(prefix="openshot-proxy-")
    flags = 0x08000000 | 0x00004000 if os.name == "nt" else 0
    parts = [os.path.join(work, "part%d.mp4" % n) for n in range(len(ranges))]
    done = [0.0] * len(ranges)
    procs = []
    lock = threading.Lock()

    def convert(n):
        start, length = ranges[n]
        span = length if length > 0 else duration
        proc = subprocess.Popen(_chunk_args(ffmpeg, source, parts[n], start, length, width, height),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=flags, text=True)
        with lock:
            procs.append(proc)
        for line in proc.stdout:
            if line.startswith("out_time_us="):
                try:
                    done[n] = min(1.0, max(0.0, int(line.split("=")[1]) / 1e6 / span))
                except ValueError:
                    pass
        return proc.wait() == 0

    try:
        with ThreadPoolExecutor(max_workers=len(ranges), thread_name_prefix="proxy-chunk") as pool:
            jobs = [pool.submit(convert, n) for n in range(len(ranges))]
            while not all(job.done() for job in jobs):
                time.sleep(0.25)
                if cancelled:
                    cancelled()
                if progress:
                    progress(int(sum(done) / len(done) * 97))
            if not all(job.result() for job in jobs):
                log.warning("ffmpeg could not convert part of %s", source)
                return False
        listing = os.path.join(work, "parts.txt")
        with open(listing, "w", encoding="utf-8") as handle:
            for part in parts:
                handle.write("file '%s'\n" % part.replace("\\", "/").replace("'", "'\''"))
        joined = subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat",
                                 "-safe", "0", "-i", listing, "-c", "copy", "-movflags", "+faststart", output],
                                stdin=subprocess.DEVNULL, capture_output=True, creationflags=flags)
        return joined.returncode == 0 and os.path.isfile(output)
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
        shutil.rmtree(work, ignore_errors=True)
