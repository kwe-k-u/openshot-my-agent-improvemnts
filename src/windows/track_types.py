"""
 @file
 @brief Track types: a track can be limited to one kind of clip

 A track is "any" (the default, everything goes), "video" (video with or without sound, and photos), "audio"
 (sound only) or "text" (titles and captions). A clip dropped on a track of another type is moved to the nearest
 track that suits it. Templates and captions lay themselves out on specific tracks and are not rerouted.
"""

from classes.logger import log

TYPES = (("any", "Any clip", ""),
         ("video", "Video (with or without sound)", "Video"),
         ("audio", "Audio only", "Audio"),
         ("text", "Text and captions", "Text"))


def tag(track_type):
    """The short label shown next to the track name (nothing for 'any')."""
    for key, _name, short in TYPES:
        if key == track_type:
            return short
    return ""


def clip_kind(clip):
    """'text', 'audio' or 'video' for a clip dictionary (photos count as video)."""
    reader = clip.get("reader") if isinstance(clip.get("reader"), dict) else {}
    if clip.get("direct_text") or reader.get("type") == "QtTextReader" or reader.get("direct_text"):
        return "text"
    has_video = reader.get("has_video")
    has_audio = reader.get("has_audio")
    has_video = True if has_video is None else bool(has_video)
    if has_audio and not has_video:
        return "audio"
    return "video"


def fits(track_type, kind):
    return track_type in (None, "", "any") or track_type == kind


def layer_types():
    """{layer number: track type} for the project's tracks."""
    from classes.app import get_app
    return {int(layer.get("number", 0)): layer.get("track_type") or "any"
            for layer in (get_app().project.get("layers") or [])}


def route(clip, layer):
    """The layer a clip should go on: its own when the track suits it, else the nearest track that does."""
    types = layer_types()
    kind = clip_kind(clip)
    try:
        layer = int(layer)
    except (TypeError, ValueError):
        return layer
    if fits(types.get(layer), kind):
        return layer
    candidates = sorted((n for n, t in types.items() if fits(t, kind)), key=lambda n: (abs(n - layer), -n))
    if candidates:
        log.info("Track %s only takes %s clips; placing the %s clip on track %s", layer, types.get(layer), kind, candidates[0])
        return candidates[0]
    return layer


def set_type(track, track_type):
    track.data["track_type"] = track_type if track_type in [t[0] for t in TYPES] else "any"
    track.save()
