"""
 @file
 @brief Track kinds and the per-track hide / mute switch.

 A track is an audio track when every clip on it is audio-only; otherwise it is a video track. Video tracks
 are numbered V1, V2... and audio tracks A1, A2... from the bottom up (the bottom track is the first layer).
 Hiding a video track turns its clips' video off; muting an audio track turns its clips' audio off. The
 clips' previous settings are kept so showing / unmuting puts them back. One undo step each.
"""

import copy
import uuid

from classes.app import get_app
from classes.logger import log

AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wav", ".wma")


def _clip_is_audio(clip):
    reader = clip.get("reader") if isinstance(clip.get("reader"), dict) else {}
    path = str(reader.get("path") or "").lower()
    if path.endswith(AUDIO_EXTS) or str(reader.get("media_type") or "").lower() == "audio":
        return True
    has_video = reader.get("has_video")
    has_audio = reader.get("has_audio")
    return bool(has_audio) and has_video is False


def _saved_key(kind):
    return "shell_saved_" + ("has_audio" if kind == "audio" else "has_video")


def _prop(kind):
    return "has_audio" if kind == "audio" else "has_video"


def _is_off(value):
    """True when a has_video / has_audio keyframe is switched off for the whole clip."""
    points = value.get("Points") if isinstance(value, dict) else None
    if not points:
        return False
    try:
        return all(float(p["co"]["Y"]) == 0.0 for p in points)
    except (KeyError, TypeError, ValueError):
        return False


def track_kinds():
    """{layer number: ("video"|"audio", "V1"|"A1", off)} - off = the track is hidden (video) or muted (audio).
    The state lives on the clips themselves, so undo / redo always keep it right."""
    project = get_app().project
    layers = sorted(project.get("layers") or [], key=lambda layer: layer.get("number", 0))
    by_layer = {}
    for clip in project.get("clips") or []:
        by_layer.setdefault(clip.get("layer"), []).append(clip)
    result, counts = {}, {"video": 0, "audio": 0}
    for layer in layers:
        number = layer.get("number")
        clips = by_layer.get(number, [])
        kind = "audio" if clips and all(_clip_is_audio(c) for c in clips) else "video"
        counts[kind] += 1
        off = bool(clips) and all(_is_off(c.get(_prop(kind))) for c in clips)
        result[number] = (kind, ("A%d" if kind == "audio" else "V%d") % counts[kind], off)
    return result


def is_muted(layer_number):
    """True when every clip on the track has its sound switched off (works for video tracks too)."""
    clips = [c for c in get_app().project.get("clips") or [] if c.get("layer") == layer_number]
    return bool(clips) and all(_is_off(c.get("has_audio")) for c in clips)


def _off_keyframe():
    return {"Points": [{"co": {"X": 1.0, "Y": 0.0}, "interpolation": 2}]}


def _auto_keyframe():
    return {"Points": [{"co": {"X": 1.0, "Y": -1.0}, "interpolation": 2}]}


def toggle(track_id, kind):
    """Hide / show (video) or mute / unmute (audio) every clip on a track, as one undo step."""
    from classes.query import Clip, Track
    track = Track.get(id=track_id)
    if track is None:
        return
    prop = "has_audio" if kind == "audio" else "has_video"
    saved_key = _saved_key(kind)
    clips = Clip.filter(layer=track.data.get("number"))
    if not clips:
        return
    turning_off = not all(_is_off(clip.data.get(prop)) for clip in clips)
    updates = get_app().updates
    previous = updates.transaction_id
    updates.transaction_id = str(uuid.uuid4())
    try:
        for clip in clips:
            if turning_off:
                if _is_off(clip.data.get(prop)):
                    continue
                clip.data[saved_key] = copy.deepcopy(clip.data.get(prop))
                clip.data[prop] = _off_keyframe()
            else:
                original = clip.data.pop(saved_key, None)
                if original is None or _is_off(original):
                    original = _auto_keyframe()
                clip.data[prop] = original
            clip.save()
    except Exception:    # pylint: disable=broad-except
        log.error("Could not toggle the track", exc_info=True)
    finally:
        updates.transaction_id = previous
