"""
 @file
 @brief Media worker: thumbnails, waveforms and reading folders off the disk

 Everything here reads media files, which is slow and holds on to the CPU, so it runs away from the editor.
"""

import os
import time

THREADS = max(4, (os.cpu_count() or 2) * 2)


def thumbnail(job, file_path, thumb_path, frame, width, height, mask, overlay, scale, decode_scale,
              proxy_source=None, not_found_path=""):
    """Render one thumbnail PNG. Returns {"frame_ms", "frame", "decode_size", "is_proxy"?} or None when only the
    placeholder could be made (file missing or unreadable)."""
    import openshot
    os.makedirs(os.path.dirname(thumb_path), exist_ok=True)
    thumb_width, thumb_height = round(width * scale), round(height * scale)
    decode_width = max(thumb_width, round(thumb_width * decode_scale))
    decode_height = max(thumb_height, round(thumb_height * decode_scale))

    def render(source_path, source_frame, inspect_reader):
        reader = None
        try:
            reader = openshot.Clip.CreateReader(source_path, inspect_reader)
            if not reader:
                raise RuntimeError("No reader available for thumbnail generation")
            if hasattr(reader, "SetMaxDecodeSize"):
                reader.SetMaxDecodeSize(decode_width, decode_height)
            reader.Open()
            started = time.perf_counter()
            image = reader.GetFrame(source_frame)
            elapsed = (time.perf_counter() - started) * 1000.0
            image.Thumbnail(thumb_path, thumb_width, thumb_height, mask, overlay, "#000", False, "png", 85, 0.0,
                            openshot.SCALE_CROP)
            return {"frame_ms": elapsed, "frame": source_frame, "decode_size": [decode_width, decode_height]}
        finally:
            if reader:
                try:
                    reader.Close()
                except Exception:    # pylint: disable=broad-except
                    pass

    sources = [(file_path, frame)]
    if proxy_source:
        sources.insert(0, tuple(proxy_source))
    for source_path, source_frame in sources:
        for inspect_reader in (False, True):
            try:
                result = render(source_path, source_frame, inspect_reader)
                if proxy_source and source_path == proxy_source[0]:
                    result["is_proxy"] = True
                return result
            except RuntimeError:
                continue
    if not_found_path:
        try:
            render(not_found_path, 1, False)
        except RuntimeError:
            pass
    return None


def waveform(job, path, channel, sample_rate):
    """(peak samples, rms samples) of a file's audio at `sample_rate` per second, or None when it has no audio."""
    import openshot
    clip = openshot.Clip(path)
    if not clip.Reader().info.has_audio:
        return None
    waveformer = openshot.AudioWaveformer(clip.Reader())
    data = waveformer.ExtractSamples(channel, sample_rate, False)
    vectors = data.vectors()
    peaks, rms = list(vectors[0]), list(vectors[1])
    data.clear()
    return peaks, rms


def scan(job, paths):
    """Expand files and folders (recursively) into the list of files to import, keeping the order given.
    Returns (files, project_files, had_folder); project_files holds any .osp that was named directly."""
    files, projects, had_dir = [], [], False
    for path in paths:
        if job.cancelled.is_set():
            break
        if not os.path.exists(path):
            continue
        if os.path.isdir(path):
            had_dir = True
            for root, dirs, names in os.walk(path):
                dirs.sort()
                files.extend(os.path.join(root, n) for n in sorted(names))
        elif os.path.isfile(path):
            (projects if path.endswith(".osp") else files).append(path)
    return files, projects, had_dir


HANDLERS = {"thumbnail": thumbnail, "waveform": waveform, "scan": scan}
