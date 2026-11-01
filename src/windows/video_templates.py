"""
 @file
 @brief "Templates" tab of the video side panel: title styles that drop onto the timeline

 Shows the same text styles as the thumbnail editor (the built-in TikTok-style ones and the ones the user saved,
 shared by all projects). Clicking one renders the title text in that style to a transparent picture, imports it
 into the project and puts it on the timeline at the playhead, ready to move and resize in the preview.
"""

import copy
import os
import re
import uuid

from qt_api import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt

from classes import info
from classes.app import get_app
from classes.logger import log
from classes.path_utils import media_paths_equal
from classes.query import File
from windows.thumbnail_editor import (ImageStore, TEXT_PRESETS, TemplateStore, load_brand_fonts,
                                      render_text_overlay, text_thumb_pixmap)


# ---- Video templates (CapCut style): a ready-made edit with empty slots that media is poured into.
# Every template is a list of slots (when, how long, what motion) plus extras: editable text labels, a flash on
# every cut, film bars with a date stamp, photo-card frames. Slots without media become numbered placeholders that
# are filled later by dropping a clip on them. The themes follow what travel creators post on TikTok and Reels.
def _seq(count, length, overlap=0.0, **extra):
    step = length - overlap
    return [dict(at=round(n * step, 3), len=length, **extra) for n in range(count)]


def _numbered(slots, labels, style="builtin:tt-gold", gravity="top_left", size=1.6, caption=None):
    for slot, label in zip(slots, labels):
        slot["label"] = {"text": label, "style": style, "gravity": gravity, "size": size}
    return slots


VIDEO_TEMPLATES = [
    {"id": "where-next", "name": "Where To Next?", "colors": ["#f8973a", "#1204b5"],
     "about": "Trip-announcement hook: whip-pan cuts with a flash on every beat and a big question on top",
     "slots": _seq(6, 1.3, 0.0, effect="whip"), "flash": True,
     "texts": [{"text": "WHERE TO NEXT?", "style": "builtin:eg-gold", "at": 0.0, "len": 1.9, "gravity": "top", "y": -0.18, "size": 1.5, "main": True},
               {"text": "SAVE FOR LATER", "style": "builtin:eg-pill", "at": 6.2, "len": 1.6, "gravity": "bottom", "y": 0.2, "size": 0.8, "track": 2}]},
    {"id": "takeoff", "name": "Takeoff", "colors": ["#1b2735", "#90a4c4"],
     "about": "Cinematic travel intro: letterbox bars, slow drifting shots and a spaced-out title",
     "slots": _seq(4, 3.4, 0.7, effect="drift", zoom=0.1), "film": {"bars": 0.1, "stamp": False},
     "texts": [{"text": "TAKEOFF", "style": "builtin:eg-tracked", "at": 0.4, "len": 2.8, "gravity": "center", "y": 0.0, "size": 1.5, "main": True},
               {"text": "NEW DESTINATION", "style": "builtin:eg-pill", "at": 0.9, "len": 2.3, "gravity": "center", "y": -0.14, "size": 0.6, "track": 2}]},
    {"id": "passport", "name": "Passport Days", "colors": ["#1204b5", "#fffef0"],
     "about": "Day-by-day trip recap: a DAY 1, DAY 2... badge on every clip with a quick whip between days",
     "slots": _numbered(_seq(5, 2.2, 0.0, effect="whip", zoom=0.07),
                        ["DAY %d" % n for n in range(1, 6)], style="builtin:eg-pill", gravity="top", size=1.2),
     "texts": [{"text": "SAVE FOR LATER", "style": "builtin:eg-blue", "at": 9.4, "len": 1.6, "gravity": "bottom", "y": 0.2, "size": 0.8, "track": 2}]},
    {"id": "film-diary", "name": "Film Diary", "colors": ["#c8892b", "#2b2118"],
     "about": "Disposable-camera look: soft cross-fades, a film date stamp in the corner and thin bars",
     "slots": _seq(5, 2.8, 0.6, effect="drift", zoom=0.06), "film": {"bars": 0.05, "stamp": True},
     "texts": [{"text": "SUMMER MEMORIES", "style": "builtin:eg-tracked", "at": 0.3, "len": 2.4, "gravity": "bottom", "y": 0.22, "size": 1.1, "main": True}]},
    {"id": "top-spots", "name": "Top 5 Spots", "colors": ["#fe2c55", "#ffe07a"],
     "about": "Countdown list: a big 5, 4, 3, 2, 1 on each place with a name tag underneath",
     "slots": _numbered(_seq(5, 2.4, 0.0, effect="zoom_in", zoom=0.1), ["5", "4", "3", "2", "1"],
                        style="builtin:tt-gold", gravity="top_left", size=2.4),
     "names": ["PLACE NAME"] * 5,
     "texts": [{"text": "TOP 5 SPOTS", "style": "builtin:eg-pill", "at": 0.0, "len": 1.4, "gravity": "top", "y": 0.0, "size": 1.0, "main": True, "track": 3}]},
    {"id": "photo-dump", "name": "Photo Dump", "colors": ["#ffffff", "#c13584"],
     "about": "Photo-dump carousel: tilted photo cards pop in one after another",
     "slots": [dict(s, tilt=(-4, 3, -2, 4, -3, 2)[n % 6]) for n, s in
               enumerate(_seq(6, 2.0, 0.4, effect="pop", frame=True))],
     "texts": [{"text": "PHOTO DUMP", "style": "builtin:eg-pill", "at": 0.0, "len": 2.2, "gravity": "top", "y": 0.0, "size": 1.1, "main": True}]},
    {"id": "beat-flash", "name": "Beat Flash", "colors": ["#25f4ee", "#fe2c55"],
     "about": "Ten very quick shots with a white flash on each cut, built to drop on a beat",
     "slots": [dict(s, effect=("zoom_in", "zoom_out")[n % 2]) for n, s in enumerate(_seq(10, 0.6, 0.0, zoom=0.12))],
     "flash": True, "texts": []},
]


def template_length(template):
    return max(s["at"] + s["len"] for s in template["slots"])


def template_icon(template, size=QtCore.QSize(100, 54)):
    """A small picture: one block per slot (alternating colours), a bar for the title."""
    pixmap = QtGui.QPixmap(size)
    pixmap.fill(QtGui.QColor("#262a33"))
    painter = QtGui.QPainter(pixmap)
    total, width, height = template_length(template), size.width() - 8, size.height()
    painter.setPen(QtCore.Qt.NoPen)
    for n, slot in enumerate(template["slots"]):
        painter.setBrush(QtGui.QColor(template["colors"][n % 2]))
        painter.drawRect(QtCore.QRectF(4 + width * slot["at"] / total, 10 + (n % 2) * 14, max(2.0, width * slot["len"] / total - 1), 22))
    if template["texts"]:
        painter.setBrush(QtGui.QColor("#ffffff"))
        painter.drawRect(QtCore.QRectF(8, height - 12, width * 0.4, 5))
    painter.end()
    return pixmap


def _curve(points):
    """Keyframes for libopenshot: [(frame, value), ...] joined by straight lines."""
    return {"Points": [{"co": {"X": int(frame), "Y": float(value)}, "interpolation": 1} for frame, value in points]}


def clip_motion(slot, fps, length, index=0, overlap=0.0, base=1.0):
    """Keyframed properties for one slot (fade-in, zoom, drift, whip-pan or pop), as clip-data entries.
    `base` scales everything (a photo inside a card is smaller than the card)."""
    frames = max(2, int(round(length * fps)))
    effect, zoom = slot.get("effect", "zoom_in"), slot.get("zoom", 0.1)
    side = 1.0 if index % 2 == 0 else -1.0
    data = {}
    fade = int(round(overlap * fps))
    if fade > 0 and effect not in ("whip", "slide", "pop"):
        data["alpha"] = _curve([(1, 0.0), (1 + fade, 1.0)])

    def zoomed(a, b):
        data["scale_x"] = _curve([(1, a * base), (frames, b * base)])
        data["scale_y"] = _curve([(1, a * base), (frames, b * base)])

    if effect == "zoom_in":
        zoomed(1.0, 1.0 + zoom)
    elif effect == "zoom_out":
        zoomed(1.0 + zoom, 1.0)
    elif effect == "drift":
        zoomed(1.0 + zoom, 1.0 + zoom)
        data["location_x"] = _curve([(1, 0.03 * side), (frames, -0.03 * side)])
    elif effect == "slide":
        data["location_x"] = _curve([(1, 1.0), (1 + max(2, fade or int(0.4 * fps)), 0.0)])
    elif effect == "whip":
        move = max(2, int(0.22 * fps))
        data["location_x"] = _curve([(1, 1.0 * side), (1 + move, 0.0)])
        data["scale_x"] = _curve([(1, 1.18), (1 + move, 1.0), (frames, 1.0 + zoom)])
        data["scale_y"] = _curve([(1, 1.18), (1 + move, 1.0), (frames, 1.0 + zoom)])
    elif effect == "pop":
        pop = max(3, int(0.3 * fps))
        data["scale_x"] = _curve([(1, 0.5 * base), (pop, 1.0 * base), (frames, 1.04 * base)])
        data["scale_y"] = _curve([(1, 0.5 * base), (pop, 1.0 * base), (frames, 1.04 * base)])
        data["alpha"] = _curve([(1, 0.0), (min(pop, 1 + int(0.15 * fps)), 1.0)])
        tilt = float(slot.get("tilt", 0.0))
        data["rotation"] = _curve([(1, tilt * 2.5), (pop, tilt)])
    elif base != 1.0:
        zoomed(1.0, 1.0)
    return data


_GRAVITY = {"top_left": 0, "top": 1, "center": 4, "bottom": 7}


def _text_clip(window, spec, position, layer, length):
    """An editable text clip (the same kind the Text tools make) in one of our styles."""
    import openshot
    from classes.direct_text import new_text_clip, save_text_asset
    from windows.audio_panel import native_caption_style
    app = get_app()
    width, height = int(app.project.get("width") or 1920), int(app.project.get("height") or 1080)
    preset = next((p for p in TEXT_PRESETS if p["id"] == spec["style"]), TEXT_PRESETS[0])
    style = native_caption_style(preset["style"], width, height, spec["text"])
    size = float(spec.get("size", 1.0))
    style["font_size"] = max(16, round(style["font_size"] * size))
    style["height"] = max(64, round(style["height"] * max(size, 1.0)))
    data = new_text_clip(style, info.TITLE_PATH, position, layer, length)
    data["id"] = app.project.generate_id()
    data["gravity"] = getattr(openshot, "GRAVITY_" + spec.get("gravity", "center").upper(), openshot.GRAVITY_CENTER)
    data["title"] = spec["text"].split("\n")[0]
    data["location_y"]["Points"][0]["co"]["Y"] = float(spec.get("y", 0.0))
    asset = save_text_asset(data["direct_text"])
    data["file_id"] = asset.id
    data["reader"] = copy.deepcopy(asset.data)
    window.timeline.update_clip_data(data, only_basic_props=False, ignore_reader=False)
    return data["id"]


def _overlay_png(name, width, height, paint):
    """A transparent picture in the project's shape, made once and reused. paint(painter, w, h) draws on it."""
    folder = os.path.join(info.USER_PATH, "title_overlays")
    path = os.path.join(folder, "%s-%dx%d.png" % (name, width, height))
    if not os.path.exists(path):
        os.makedirs(folder, exist_ok=True)
        image = QtGui.QImage(width, height, QtGui.QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        painter = QtGui.QPainter(image)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        paint(painter, width, height)
        painter.end()
        image.save(path, "PNG")
    return path


def _paint_card(painter, w, h):
    painter.setPen(Qt.NoPen)
    painter.setBrush(QtGui.QColor("#ffffff"))
    painter.drawRoundedRect(QtCore.QRectF(0, 0, w, h), min(w, h) * 0.02, min(w, h) * 0.02)


def _paint_flash(painter, w, h):
    painter.fillRect(QtCore.QRectF(0, 0, w, h), QtGui.QColor("#ffffff"))


def _film_path(width, height, bars, stamp):
    import datetime
    text = datetime.date.today().strftime("%d %m '%y")

    def paint(painter, w, h):
        painter.fillRect(QtCore.QRectF(0, 0, w, h * bars), QtGui.QColor("#000000"))
        painter.fillRect(QtCore.QRectF(0, h * (1 - bars), w, h * bars), QtGui.QColor("#000000"))
        if stamp:
            font = QtGui.QFont("Courier New")
            font.setBold(True)
            font.setPixelSize(int(min(w, h) * 0.045))
            painter.setFont(font)
            rect = QtCore.QRectF(w * 0.05, h * (1 - bars) - min(w, h) * 0.1, w * 0.9, min(w, h) * 0.07)
            painter.setPen(QtGui.QColor(255, 120, 20, 90))
            painter.drawText(rect.translated(2, 2), Qt.AlignRight | Qt.AlignVCenter, text)
            painter.setPen(QtGui.QColor("#ff9a2e"))
            painter.drawText(rect, Qt.AlignRight | Qt.AlignVCenter, text)
    return _overlay_png("film-%d-%s-%s" % (int(bars * 100), "d" if stamp else "n", text.replace(" ", "").replace("'", "")),
                        width, height, paint)


def apply_video_template(window, template, files, title_text, position=None):
    """Lay `template` out on the timeline at the playhead. Slots get `files` in order; slots with no media
    left become numbered placeholders to drop clips on. One undo step. Returns the number of items created."""
    from qt_api import QPointF
    from classes.query import Clip
    from windows import placeholders
    app = get_app()
    fps_info = app.project.get("fps")
    fps = float(fps_info["num"]) / float(fps_info["den"])
    width, height = int(app.project.get("width") or 1920), int(app.project.get("height") or 1080)
    if position is None:
        position = max(0, window.preview_thread.current_frame - 1) / fps
    slots = template["slots"]
    framed = any(s.get("frame") for s in slots)
    texts = template.get("texts", [])
    names = template.get("names")
    roles = (["frameA", "mediaA", "frameB", "mediaB"] if framed else ["mediaA", "mediaB"])
    if template.get("flash") or template.get("film"):
        roles.append("fx")
    if any(t.get("track", 1) == 1 for t in texts) or any("label" in s for s in slots):
        roles.append("text1")
    if names or any(t.get("track") == 2 for t in texts):
        roles.append("text2")
    if any(t.get("track") == 3 for t in texts):
        roles.append("text3")
    layers = dict(zip(roles, _layers_for(window, len(roles))))
    previous_transaction, previous_ids = app.updates.transaction_id, window.timeline.item_ids
    app.updates.transaction_id = str(uuid.uuid4())
    window.timeline.item_ids = []
    placeholders.suspended = True
    created = []

    def picture(path, at, length, layer):
        item = window.add_picture_to_timeline(path, position + at, layer, length, own_transaction=False)
        if item:
            created.append(item["id"])
        return item

    try:
        files = list(files or [])
        for n, slot in enumerate(slots):
            pair = "A" if n % 2 == 0 else "B"
            layer = layers["media" + pair]
            length = slot["len"]
            overlap = 0.0 if n == 0 else max(0.0, slots[n - 1]["at"] + slots[n - 1]["len"] - slot["at"])
            base = 0.74 if slot.get("frame") else 1.0
            motion = clip_motion(slot, fps, length, n, overlap, base)
            if slot.get("frame"):
                picture(_overlay_png("card", width, height, _paint_card), slot["at"], length, layers["frame" + pair])
                created_card = Clip.get(id=created[-1])
                created_card.data.update(clip_motion(dict(slot), fps, length, n, overlap, 0.82))
                created_card.save()
            if n < len(files):
                item = window.timeline.addClip(files[n].id, QPointF(position + slot["at"], 0), layer, call_manual_move=False)
                if not item:
                    continue
                clip = Clip.get(id=item["id"])
                data = clip.data
                begin = float(data.get("start", 0.0))
                available = float(data.get("end", 0.0)) - begin
                is_still = (data.get("reader") or {}).get("media_type") == "image" or available <= 0
                data["end"] = begin + (length if is_still else min(length, max(available, 1.0 / fps)))
                data["scale"] = 0    # crop to fill the frame
                data.update(motion)
                clip.save()
                created.append(item["id"])
            else:
                item = picture(placeholders.slate_path(n + 1, width, height), slot["at"], length, layer)
                if item:
                    static = ({"scale_x": _curve([(1, base)]), "scale_y": _curve([(1, base)]),
                               "rotation": _curve([(1, float(slot.get("tilt", 0.0)))])} if slot.get("frame") else None)
                    placeholders.mark(Clip.get(id=item["id"]), n + 1, motion, static)
            label = slot.get("label")
            if label:
                created.append(_text_clip(window, dict(label), position + slot["at"], layers["text1"], length))
            if names:
                created.append(_text_clip(window, {"text": names[n % len(names)], "style": "builtin:eg-pill", "gravity": "bottom",
                                                   "y": 0.2, "size": 0.9}, position + slot["at"], layers["text2"], length))
            if template.get("flash") and n > 0:
                flash = picture(_overlay_png("flash", width, height, _paint_flash), slot["at"], 0.25, layers["fx"])
                if flash:
                    flash_clip = Clip.get(id=flash["id"])
                    flash_clip.data["alpha"] = _curve([(1, 0.85), (max(2, int(0.25 * fps)), 0.0)])
                    flash_clip.save()
        film = template.get("film")
        if film:
            picture(_film_path(width, height, film["bars"], film["stamp"]), 0.0, template_length(template), layers["fx"])
        for text in texts:
            spec = dict(text)
            if spec.get("main") and title_text:
                spec["text"] = title_text
            layer = layers[{1: "text1", 2: "text2", 3: "text3"}[spec.get("track", 1)]]
            created.append(_text_clip(window, spec, position + spec["at"], layer, spec["len"]))
        if created:
            window.addSelection(created[0], "clip", clear_existing=True)
            window.timeline.geometry.mark_dirty()
            window.timeline.update()
    finally:
        placeholders.suspended = False
        app.updates.transaction_id = previous_transaction
        window.timeline.item_ids = previous_ids
    return len(created)


# ---- Templates made from the user's own timelines
MOTION_KEYS = ("alpha", "scale_x", "scale_y", "location_x", "location_y", "rotation", "shear_x", "shear_y",
               "volume", "scale", "gravity")


def _is_text(data):
    return bool(data.get("direct_text"))


def save_timeline_template(window, name, clip_ids=None):
    """Store the timing, motion and text of the timeline's clips (the selected ones, if any are given) as a
    template. Media clips become slots that other media is poured into; text clips stay editable text."""
    from classes.query import Clip
    clips = [Clip.get(id=c) for c in clip_ids] if clip_ids else Clip.filter()
    clips = [c for c in clips if c and not c.data.get("caption")]
    if not clips:
        return None
    t0 = min(float(c.data["position"]) for c in clips)
    ranks = {layer: n for n, layer in enumerate(sorted({c.data["layer"] for c in clips}))}
    items, total = [], 0.0
    for clip in sorted(clips, key=lambda c: (c.data["position"], c.data["layer"])):
        data = clip.data
        length = float(data["end"]) - float(data["start"])
        item = {"offset": float(data["position"]) - t0, "length": length, "rank": ranks[data["layer"]],
                "props": {k: copy.deepcopy(data[k]) for k in MOTION_KEYS if k in data}}
        if data.get("placeholder"):    # an empty slot keeps the motion the real media will get
            item["props"] = copy.deepcopy(data["placeholder"].get("props") or {})
        if _is_text(data):
            item.update(kind="text", style=copy.deepcopy(data["direct_text"]))
        else:
            reader = data.get("reader") or {}
            item.update(kind="media", audio_only=bool(reader.get("has_audio")) and not reader.get("has_video", True),
                        still=reader.get("media_type") == "image")
        items.append(item)
        total = max(total, item["offset"] + length)
    return {"name": name, "items": items, "length": total, "ranks": len(ranks)}


def user_template_icon(entry, size=QtCore.QSize(100, 54)):
    pixmap = QtGui.QPixmap(size)
    pixmap.fill(QtGui.QColor("#262a33"))
    painter = QtGui.QPainter(pixmap)
    painter.setPen(QtCore.Qt.NoPen)
    total = max(entry.get("length", 1.0), 0.1)
    ranks = max(entry.get("ranks", 1), 1)
    band = (size.height() - 12) / ranks
    for item in entry["items"]:
        painter.setBrush(QtGui.QColor("#ffffff" if item["kind"] == "text" else ("#29a19c", "#f8973a")[item["rank"] % 2]))
        x = 4 + (size.width() - 8) * item["offset"] / total
        w = max(2.0, (size.width() - 8) * item["length"] / total - 1)
        painter.drawRect(QtCore.QRectF(x, 6 + (ranks - 1 - item["rank"]) * band, w, max(3.0, band - 2)))
    painter.end()
    return pixmap


def _layers_for(window, count):
    """`count` timeline tracks, lowest first: the top unlocked ones, plus new tracks if the timeline has too few."""
    from classes.query import Track
    layers = sorted(window.top_unlocked_layers(count))
    while len(layers) < count:
        number = max([t.data["number"] for t in Track.filter()] + [0]) + 1000000
        track = Track()
        track.data = {"number": number, "y": 0, "label": "", "lock": False}
        track.save()
        layers.append(number)
    return layers


def apply_user_template(window, entry, files, position=None):
    """Recreate a saved timeline: media slots filled with `files` in order (cycled), text clips as editable text."""
    import copy as _copy
    from qt_api import QPointF
    from classes.query import Clip
    from classes.direct_text import new_text_clip, save_text_asset
    app = get_app()
    project = app.project
    fps_info = project.get("fps")
    fps = float(fps_info["num"]) / float(fps_info["den"])
    if position is None:
        position = max(0, window.preview_thread.current_frame - 1) / fps
    layers = _layers_for(window, max(entry.get("ranks", 1), 1))
    from windows import placeholders
    width, height = int(project.get("width") or 1920), int(project.get("height") or 1080)
    files = list(files or [])
    previous_transaction, previous_ids = app.updates.transaction_id, window.timeline.item_ids
    app.updates.transaction_id = str(uuid.uuid4())
    window.timeline.item_ids = []
    placeholders.suspended = True
    created, slot = [], 0
    try:
        for item in entry["items"]:
            layer = layers[min(item["rank"], len(layers) - 1)]
            at = position + item["offset"]
            if item["kind"] == "media" and slot >= len(files):
                slot += 1
                made = window.add_picture_to_timeline(placeholders.slate_path(slot, width, height), at, layer,
                                                      item["length"], own_transaction=False)
                if made:
                    placeholders.mark(Clip.get(id=made["id"]), slot, item["props"])
                    created.append(made["id"])
                continue
            if item["kind"] == "media":
                file = files[slot]
                slot += 1
                made = window.timeline.addClip(file.id, QPointF(at, 0), layer, call_manual_move=False)
                if not made:
                    continue
                clip = Clip.get(id=made["id"])
                data = clip.data
                begin = float(data.get("start", 0.0))
                available = float(data.get("end", 0.0)) - begin
                is_still = (data.get("reader") or {}).get("media_type") == "image" or available <= 0
                data["end"] = begin + (item["length"] if is_still else min(item["length"], max(available, 1.0 / fps)))
                data.update(_copy.deepcopy(item["props"]))
                clip.save()
                created.append(made["id"])
            else:
                data = new_text_clip(_copy.deepcopy(item["style"]), None, at, layer, item["length"])
                data["id"] = project.generate_id()
                data.update(_copy.deepcopy(item["props"]))
                asset = save_text_asset(data["direct_text"])
                data["file_id"] = asset.id
                data["reader"] = _copy.deepcopy(asset.data)
                window.timeline.update_clip_data(data, only_basic_props=False, ignore_reader=False)
                created.append(data["id"])
        if created:
            window.timeline.geometry.mark_dirty()
            window.timeline.update()
    finally:
        placeholders.suspended = False
        app.updates.transaction_id = previous_transaction
        window.timeline.item_ids = previous_ids
    return len(created)


def _hints_path():
    return os.path.join(info.USER_PATH, "dismissed_hints.json")


def hint_dismissed(key):
    import json
    try:
        with open(_hints_path(), "r", encoding="utf-8") as handle:
            return key in json.load(handle)
    except (OSError, ValueError):
        return False


def dismiss_hint(key):
    import json
    try:
        try:
            with open(_hints_path(), "r", encoding="utf-8") as handle:
                keys = json.load(handle)
        except (OSError, ValueError):
            keys = []
        if key not in keys:
            keys.append(key)
        with open(_hints_path(), "w", encoding="utf-8") as handle:
            json.dump(keys, handle)
    except OSError:
        log.warning("Could not save the dismissed hint", exc_info=True)


class HintBar(QtWidgets.QFrame):
    """A line of help text with a close button; once closed it stays closed."""

    def __init__(self, key, text, parent=None):
        super().__init__(parent)
        self.key = key
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(6, 4, 2, 4)
        label = QtWidgets.QLabel(text)
        label.setWordWrap(True)
        row.addWidget(label, 1)
        close = QtWidgets.QToolButton()
        close.setText("×")
        close.setAutoRaise(True)
        close.setToolTip("Hide this tip")
        close.clicked.connect(self.dismiss)
        row.addWidget(close, 0, Qt.AlignTop)
        self.setObjectName("hintBar")
        self.setStyleSheet("QFrame#hintBar { background: rgba(255, 255, 255, 18); border-radius: 4px; }")
        self.setVisible(not hint_dismissed(key))

    def dismiss(self):
        dismiss_hint(self.key)
        self.hide()


class VideoTemplatesPanel(QtWidgets.QWidget):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        load_brand_fonts()
        self.window = window
        self.templates = TemplateStore()
        self.store = ImageStore()
        self.thumbs = {}
        self._built = False
        col = QtWidgets.QVBoxLayout(self)
        col.setContentsMargins(6, 6, 6, 6)
        col.addWidget(HintBar("templates-title-styles",
                              "Click a title style to put it on the timeline at the playhead. "
                              "Move and resize it in the preview. Styles you save in Thumbnail mode show here too."))
        self.text_input = QtWidgets.QLineEdit()
        self.text_input.setPlaceholderText("Title text (optional)")
        self.text_input.setToolTip("The words used on the title you add. Left empty, a template uses its own title; "
                                   "titles are normal text clips, so you can also edit them on the timeline.")
        col.addWidget(self.text_input)
        self.tabs = QtWidgets.QTabWidget()
        col.addWidget(self.tabs, 1)
        self.video_list = QtWidgets.QListWidget()
        self.video_list.setViewMode(QtWidgets.QListView.IconMode)
        self.video_list.setIconSize(QtCore.QSize(100, 54))
        self.video_list.setGridSize(QtCore.QSize(120, 96))
        self.video_list.setResizeMode(QtWidgets.QListView.Adjust)
        self.video_list.setMovement(QtWidgets.QListView.Static)
        self.video_list.setWordWrap(True)
        self.video_list.itemClicked.connect(lambda item: self.use_video_template(item.data(Qt.UserRole)))
        self.video_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.video_list.customContextMenuRequested.connect(self.video_menu)
        video_page = QtWidgets.QWidget()
        video_col = QtWidgets.QVBoxLayout(video_page)
        video_col.setContentsMargins(0, 6, 0, 0)
        video_col.addWidget(HintBar("templates-video",
                                    "Click a template to lay it out at the playhead. Select clips or photos in Project "
                                    "Files first to fill the slots in order; any slot left empty becomes a numbered "
                                    "placeholder you drop a clip onto later. Everything stays editable."))
        video_col.addWidget(self.video_list, 1)
        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(6)
        fill_button = QtWidgets.QPushButton("Fill slots")
        fill_button.setToolTip("Pours the clips selected in Project Files into the empty template placeholders, first to last")
        fill_button.clicked.connect(self.fill_empty_slots)
        save_button = QtWidgets.QPushButton("Save as template...")
        save_button.setToolTip("Saves the selected timeline clips (or all of them) with their timing, motion and text")
        save_button.clicked.connect(self.save_template)
        picture = QtWidgets.QPushButton("Picture templates...")
        picture.setToolTip("Open the picture templates in Thumbnail mode")
        picture.clicked.connect(self.open_picture_templates)
        for button in (fill_button, save_button, picture):
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            buttons.addWidget(button)
        video_col.addLayout(buttons)
        self.tabs.addTab(video_page, "Video templates")
        title_page = QtWidgets.QWidget()
        title_col = QtWidgets.QVBoxLayout(title_page)
        title_col.setContentsMargins(0, 6, 0, 0)
        self.tabs.addTab(title_page, "Title styles")
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Search styles...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.refresh())
        title_col.addWidget(self.search)
        self.filter = QtWidgets.QComboBox()
        self.filter.addItems(["All styles", "Recently used", "My saved styles"])
        self.filter.currentIndexChanged.connect(lambda _i: self.refresh())
        title_col.addWidget(self.filter)
        self.gallery = QtWidgets.QListWidget()
        self.gallery.setViewMode(QtWidgets.QListView.IconMode)
        self.gallery.setIconSize(QtCore.QSize(100, 54))
        self.gallery.setGridSize(QtCore.QSize(114, 82))
        self.gallery.setResizeMode(QtWidgets.QListView.Adjust)
        self.gallery.setMovement(QtWidgets.QListView.Static)
        self.gallery.setWordWrap(True)
        self.gallery.itemClicked.connect(lambda item: self.add_title(item.data(Qt.UserRole)))
        title_col.addWidget(self.gallery, 1)

    def refresh_video_templates(self):
        self.video_list.clear()
        for template in VIDEO_TEMPLATES:
            card = QtWidgets.QListWidgetItem("%s\n%d clips, %.0f s" % (template["name"], len(template["slots"]), template_length(template)))
            card.setIcon(QtGui.QIcon(template_icon(template)))
            card.setToolTip(template["about"])
            card.setData(Qt.UserRole, template["id"])
            self.video_list.addItem(card)
        for entry in self.templates.entries("video"):
            slots = len([i for i in entry["items"] if i["kind"] == "media"])
            card = QtWidgets.QListWidgetItem("%s *\n%d clips, %.0f s" % (entry["name"], slots, entry["length"]))
            card.setIcon(QtGui.QIcon(user_template_icon(entry)))
            card.setToolTip("Saved from your timeline. Right-click to rename or delete.")
            card.setData(Qt.UserRole, entry["id"])
            self.video_list.addItem(card)

    def save_template(self):
        selected = [c for c in self.window.selected_ids("clip")]
        name, ok = QtWidgets.QInputDialog.getText(self, "Save timeline as template", "Template name",
                                                  text="My template %d" % (len(self.templates.entries("video")) + 1))
        if not ok or not name.strip():
            return
        entry = save_timeline_template(self.window, name.strip(), selected or None)
        if entry is None:
            self.window.statusBar.showMessage("There are no clips on the timeline to save.", 5000)
            return
        self.templates.add("video", entry)
        self.refresh_video_templates()
        self.window.statusBar.showMessage("Saved the template '%s' (%d items)." % (name.strip(), len(entry["items"])), 5000)

    def video_menu(self, pos):
        card = self.video_list.itemAt(pos)
        if card is None:
            return
        entry = self.templates.get("video", card.data(Qt.UserRole))
        menu = QtWidgets.QMenu(self)
        guide = menu.addAction("Design / brand guide...")
        rename = delete = None
        if entry is not None:
            rename = menu.addAction("Rename...")
            delete = menu.addAction("Delete")
        chosen = menu.exec_(self.video_list.mapToGlobal(pos))
        if chosen is guide:
            from windows.brand_guide_dialog import edit_template_guide
            edit_template_guide(self, card.data(Qt.UserRole), card.text().rstrip(" *"))
            return
        if entry is None:
            return
        if chosen is rename:
            name, ok = QtWidgets.QInputDialog.getText(self, "Rename template", "Name", text=entry["name"])
            if ok:
                self.templates.rename("video", entry["id"], name)
        elif chosen is delete:
            self.templates.delete("video", entry["id"])
        self.refresh_video_templates()

    def use_video_template(self, tid):
        template = next((t for t in VIDEO_TEMPLATES if t["id"] == tid), None)
        files = self.window.selected_files()
        entry = self.templates.get("video", tid)
        if entry is not None:
            added = apply_user_template(self.window, entry, files)
            self.window.statusBar.showMessage(self.added_message(entry["name"], added, files), 6000)
            return
        if template is None:
            return
        added = apply_video_template(self.window, template, files, self.text_input.text().strip())
        self.window.statusBar.showMessage(
            self.added_message(template["name"], added, files) if added else "Could not add the template.", 6000)

    @staticmethod
    def added_message(name, added, files):
        from windows import placeholders
        empty = placeholders.count()
        message = "Added %s: %d items on the timeline." % (name, added)
        if empty:
            message += " %d empty slot%s: drop a clip on %s, or select media and press Fill empty slots." % (
                empty, "" if empty == 1 else "s", "it" if empty == 1 else "them")
        return message

    def fill_empty_slots(self):
        from windows import placeholders
        files = self.window.selected_files()
        if not placeholders.count():
            self.window.statusBar.showMessage("There are no empty template slots on the timeline.", 5000)
        elif not files:
            self.window.statusBar.showMessage("Select clips or photos in Project Files first, then press Fill empty slots.", 6000)
        else:
            done = placeholders.fill(self.window, files)
            self.window.statusBar.showMessage("Filled %d empty slot%s." % (done, "" if done == 1 else "s"), 5000)

    def showEvent(self, event):
        super().showEvent(event)
        self.templates = TemplateStore()    # pick up styles saved since last time
        self.refresh()
        self.refresh_video_templates()

    def entries(self):
        entries = [(p["id"], p["name"], p["tags"], p["style"], p["sample"], False) for p in TEXT_PRESETS]
        entries += [(e["id"], e["name"], "", e["style"], e.get("sample", "Aa Text"), True)
                    for e in self.templates.entries("text")]
        mode = self.filter.currentIndex()
        if mode == 1:
            order = self.templates.data["recent_text"]
            entries = sorted((e for e in entries if e[0] in order), key=lambda e: order.index(e[0]))
        elif mode == 2:
            entries = [e for e in entries if e[5]]
        query = self.search.text().strip().lower()
        if query:
            entries = [e for e in entries if query in (e[1] + " " + e[2]).lower()]
        return entries

    def refresh(self):
        self.gallery.clear()
        for tid, name, _tags, style, sample, is_user in self.entries():
            card = QtWidgets.QListWidgetItem(name + (" *" if is_user else ""))
            key = (tid, sample)
            if key not in self.thumbs:
                self.thumbs[key] = text_thumb_pixmap(style, sample, self.store)
            card.setIcon(QtGui.QIcon(self.thumbs[key]))
            card.setData(Qt.UserRole, tid)
            self.gallery.addItem(card)

    def find(self, tid):
        for entry in self.entries_all():
            if entry[0] == tid:
                return entry
        return None

    def entries_all(self):
        entries = [(p["id"], p["name"], p["tags"], p["style"], p["sample"], False) for p in TEXT_PRESETS]
        entries += [(e["id"], e["name"], "", e["style"], e.get("sample", "Aa Text"), True)
                    for e in self.templates.entries("text")]
        return entries

    def add_title(self, tid):
        found = self.find(tid)
        if found is None:
            return
        _tid, name, _tags, style, sample, is_user = found
        text = self.text_input.text().strip() or sample
        folder = os.path.join(info.USER_PATH, "title_overlays")
        slug = re.sub(r"[^a-z]+", "-", name.lower()).strip("-") or "title"
        path = os.path.join(folder, "%s-%s.png" % (slug, uuid.uuid4().hex[:8]))
        width = int(get_app().project.get("width") or 1920)
        if not render_text_overlay(style, text, not is_user, width, path):
            self.window.statusBar.showMessage("Could not create the title picture.", 4000)
            return
        self.templates.touch_recent(tid)
        if self.filter.currentIndex() == 1:
            self.refresh()
        self.window.add_picture_to_timeline(path)

    def open_picture_templates(self):
        self.window.set_ui_mode("thumbnail")
        editor = self.window.thumbnail_editor
        if editor is not None:
            editor.rail_group.button(editor._rail_names.index("Templates")).click()


def find_file_for_path(path):
    return next((f for f in File.filter() if media_paths_equal(f.data.get("path"), path)), None)
