"""
 @file
 @brief Audio helpers built on ffmpeg: clean-up, loudness, silence and beat detection, speech to text

 Everything here works on a media file and a time range, runs ffmpeg as a separate process and needs no Qt,
 so it can run in a background thread. Callers turn the results (new audio files, time ranges, beat times,
 caption phrases) into timeline edits.
"""

import array
import math
import os
import re
import subprocess
import tempfile

from classes.fast_thumbs import find_ffmpeg
from classes.logger import log

NOISE_FILTER = "highpass=f=70,afftdn=nr=14:nf=-28,anlmdn=s=7:p=0.002:r=0.002"
VOICE_FILTER = ("highpass=f=80,afftdn=nr=10:nf=-30,deesser=i=0.2,"
                "acompressor=threshold=-21dB:ratio=3:attack=15:release=250:makeup=3,speechnorm=e=6:r=0.0005:l=1")
LOUDNESS_FILTER = "loudnorm=I=-14:TP=-1.5:LRA=11"

_SILENCE_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*(-?[\d.]+)")


def available():
    return bool(find_ffmpeg())


def _run(args, timeout=1800):
    flags = 0x08000000 if os.name == "nt" else 0
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, creationflags=flags)


def _range_args(start, length):
    args = []
    if start and start > 0:
        args += ["-ss", "%.3f" % start]
    if length and length > 0:
        args += ["-t", "%.3f" % length]
    return args


def filter_audio(source, output, audio_filter, start=0.0, length=0.0):
    """Write the audio of `source` (a time range) through an ffmpeg audio filter to `output` (.wav / .m4a)."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return False
    os.makedirs(os.path.dirname(output), exist_ok=True)
    codec = ["-c:a", "aac", "-b:a", "192k"] if output.lower().endswith(".m4a") else ["-c:a", "pcm_s16le"]
    args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"] + _range_args(start, length) + [
        "-i", source, "-vn", "-af", audio_filter, "-ar", "48000"] + codec + [output]
    result = _run(args)
    if result.returncode != 0 or not os.path.isfile(output):
        log.warning("Audio filter failed: %s", result.stderr.decode("utf-8", "replace")[-300:])
        return False
    return True


def silences(source, start=0.0, length=0.0, noise_db=-35.0, min_length=0.4):
    """[(start, end)] of the silent parts, in seconds from the start of the range."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return []
    args = [ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-y"] + _range_args(start, length) + [
        "-i", source, "-vn", "-af", "silencedetect=noise=%.0fdB:d=%.2f" % (noise_db, min_length), "-f", "null", "-"]
    text = _run(args).stderr.decode("utf-8", "replace")
    starts = [float(m.group(1)) for m in _SILENCE_START.finditer(text)]
    ends = [float(m.group(1)) for m in _SILENCE_END.finditer(text)]
    if len(starts) > len(ends):    # silent until the end of the range
        ends.append(length if length > 0 else float("inf"))
    return [(max(0.0, s), e) for s, e in zip(starts, ends)]


def speech_ranges(source, total, start=0.0, noise_db=-35.0, min_silence=0.4):
    """[(start, end)] of the parts with sound, from the silence list, for a range of `total` seconds."""
    quiet = silences(source, start, total, noise_db, min_silence)
    ranges, cursor = [], 0.0
    for s, e in quiet:
        if s - cursor > 0.05:
            ranges.append((cursor, s))
        cursor = max(cursor, e)
    if total - cursor > 0.05:
        ranges.append((cursor, total))
    return ranges


def detect_beats(source, start=0.0, length=0.0):
    """(bpm, [beat times in seconds from the start of the range]) by onset energy and tempo autocorrelation.
    Written without numpy: audio is decoded to 8 kHz mono and measured in short hops."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return 0.0, []
    rate, hop = 8000, 256
    args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error"] + _range_args(start, length) + [
        "-i", source, "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"]
    raw = _run(args).stdout
    samples = array.array("h")
    samples.frombytes(raw[:len(raw) - len(raw) % 2])
    frames = len(samples) // hop
    if frames < 64:
        return 0.0, []
    energy = [math.sqrt(sum(v * v for v in samples[i * hop:(i + 1) * hop]) / hop) for i in range(frames)]
    # onset strength: rise of (log) energy, smoothed against a moving average
    logs = [math.log1p(e) for e in energy]
    onset = [max(0.0, logs[i] - logs[i - 1]) for i in range(1, frames)]
    onset.insert(0, 0.0)
    window = 16
    flux = []
    for i, value in enumerate(onset):
        lo, hi = max(0, i - window), min(frames, i + window + 1)
        flux.append(max(0.0, value - sum(onset[lo:hi]) / (hi - lo)))
    frame_rate = rate / hop
    low, high = int(frame_rate * 60 / 180), int(frame_rate * 60 / 70)    # 70-180 bpm
    best_lag, best_score = low, -1.0
    for lag in range(low, high + 1):
        score = sum(flux[i] * flux[i + lag] for i in range(0, frames - lag)) / (frames - lag)
        if score > best_score:
            best_lag, best_score = lag, score
    period = best_lag
    # beat phase: the offset whose grid collects the most onset strength
    best_phase, best_total = 0, -1.0
    for phase in range(period):
        total = sum(flux[i] for i in range(phase, frames, period))
        if total > best_total:
            best_phase, best_total = phase, total
    beats = [(best_phase + k * period) / frame_rate for k in range(int((frames - best_phase) / period) + 1)]
    return 60.0 * frame_rate / period, [b for b in beats if b < frames / frame_rate]


MODEL_FOLDER = os.path.join(os.path.expanduser("~"), ".openshot_qt", "models")


def whisper_models():
    """Speech model files (ggml-*.bin) that are available."""
    try:
        return sorted(n for n in os.listdir(MODEL_FOLDER) if n.startswith("ggml-") and n.endswith(".bin"))
    except OSError:
        return []


def _srt_time(text):
    h, m, rest = text.split(":")
    s, ms = rest.replace(",", ".").split(".")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000.0


def parse_srt(text):
    """[(start, end, text)] from SRT text."""
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()):
        lines = [l for l in block.split("\n") if l.strip()]
        for i, line in enumerate(lines):
            if "-->" in line:
                try:
                    a, b = [part.strip() for part in line.split("-->")]
                    words = " ".join(lines[i + 1:]).strip()
                    if words:
                        cues.append((_srt_time(a), _srt_time(b), words))
                except ValueError:
                    pass
                break
    return cues


def transcribe(source, model="ggml-base.bin", language="auto", start=0.0, length=0.0):
    """[(start, end, text)] spoken in a time range of `source` (times from the start of the range), by the
    whisper filter of ffmpeg. Returns None when ffmpeg or the speech model is missing.
    Runs in the captions worker process; in this process only if that cannot be started."""
    from classes.worker_process import WorkerError, get_worker
    try:
        return get_worker("captions").call("transcribe", source, model, language, start, length, timeout=3700)
    except WorkerError as ex:
        if not ex.unavailable:
            raise
        log.warning("Captions worker unavailable (%s); transcribing in the editor process", ex)
    return transcribe_here(source, model, language, start, length)


def transcribe_here(source, model="ggml-base.bin", language="auto", start=0.0, length=0.0):
    """transcribe(), in the calling process."""
    ffmpeg = find_ffmpeg()
    model_path = os.path.join(MODEL_FOLDER, model)
    if not ffmpeg or not os.path.isfile(model_path):
        return None
    work = tempfile.mkdtemp(prefix="openshot-caption-")
    try:
        # Filter options use ":" as a separator, so the drive letter is escaped and the output name kept relative
        destination = os.path.join(work, "out.srt")
        flags = 0x08000000 if os.name == "nt" else 0
        escaped_model = model_path.replace(chr(92), "/").replace(":", chr(92) + ":")
        arg_filter = "whisper=model='%s':language=%s:queue=10:destination=out.srt:format=srt" % (escaped_model, language)
        args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"] + _range_args(start, length) + [
            "-i", source, "-vn", "-ac", "1", "-ar", "16000", "-af", arg_filter, "-f", "null", "-"]
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=3600,
                                cwd=work, creationflags=flags)
        if not os.path.isfile(destination):
            log.warning("Captions failed: %s", result.stderr.decode("utf-8", "replace")[-400:])
            return None
        with open(destination, encoding="utf-8", errors="replace") as handle:
            return parse_srt(handle.read())
    finally:
        for name in os.listdir(work):
            try:
                os.remove(os.path.join(work, name))
            except OSError:
                pass
        try:
            os.rmdir(work)
        except OSError:
            pass


def split_caption(cue, max_words=5, max_chars=34):
    """Break one cue into shorter on-screen phrases, sharing its time by word count: [(start, end, text)]."""
    start, end, text = cue
    words = text.split()
    groups, current = [], []
    for word in words:
        if current and (len(current) >= max_words or len(" ".join(current + [word])) > max_chars):
            groups.append(current)
            current = []
        current.append(word)
    if current:
        groups.append(current)
    if len(groups) > 1 and len(groups[-1]) == 1:    # no one-word leftover line
        leftover = groups.pop()
        groups[-1] = groups[-1] + leftover
    if len(groups) <= 1:
        return [(start, end, text.strip())]
    total, spent, out = len(words), 0, []
    for group in groups:
        a = start + (end - start) * spent / total
        spent += len(group)
        out.append((a, start + (end - start) * spent / total, " ".join(group)))
    return out
