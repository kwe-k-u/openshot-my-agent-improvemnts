"""
 @file
 @brief Caption styles: named looks for auto captions, saved for every project.

 A caption style holds the font, colours, outline, background box, size, capitals and where the captions sit on
 the picture. Sizes are kept relative to the picture (font size as a percentage of the short side, outline and
 corners in pixels of a 1080 px picture) so one style works for vertical and landscape projects alike.

 Styles come from three places, in this order:
   - built-in caption styles (read-only),
   - styles you saved (stored in USER_PATH/caption_styles.json, editable),
   - the text styles of the picture editor (read-only; converted the way captions always used them).
"""

import copy
import json
import os

from classes.logger import log

DEFAULT_ID = "builtin:tt-classic"

# Every caption style has all of these keys.
DEFAULT = {
    "font_family": "Manrope ExtraBold", "font_bold": False, "font_italic": False,
    "size": 7.0,                 # % of the picture's short side
    "letter_spacing": 0,
    "color": "#ffffffff",
    "stroke": "#ff000000", "stroke_width": 0.0,   # outline, px on a 1080 px picture
    "background": "#00000000", "background_padding": 12, "background_corner": 0,
    "alignment": "center",
    "uppercase": False,
    "position": "bottom",        # bottom | middle | top
    "offset": 28.0,              # % of the picture height from that edge (middle: + moves down)
    "width": 86.0,               # % of the picture width the lines may use
}

BUILTIN = [
    {"id": "caption:clean", "name": "Clean White",
     "style": {"font_family": "Manrope ExtraBold", "stroke_width": 5, "stroke": "#ff000000"}},
    {"id": "caption:bold-yellow", "name": "Bold Yellow",
     "style": {"font_family": "Manrope ExtraBold", "color": "#ffffe600", "stroke_width": 8, "uppercase": True,
               "size": 7.5}},
    {"id": "caption:big-pop", "name": "Big Pop",
     "style": {"font_family": "Manrope ExtraBold", "size": 9.5, "uppercase": True, "stroke_width": 10,
               "letter_spacing": 1, "offset": 34}},
    {"id": "caption:black-box", "name": "Black Box",
     "style": {"font_family": "Manrope ExtraBold", "background": "#d9000000", "background_corner": 14,
               "background_padding": 16, "size": 6}},
    {"id": "caption:white-box", "name": "White Box",
     "style": {"font_family": "Manrope ExtraBold", "color": "#ff111111", "background": "#ffffffff",
               "background_corner": 18, "background_padding": 16, "size": 6}},
    {"id": "caption:subtitle", "name": "Film Subtitle",
     "style": {"font_family": "", "font_bold": True, "size": 4.6, "stroke_width": 3, "offset": 7, "width": 90}},
    {"id": "caption:top", "name": "Top Banner",
     "style": {"font_family": "Manrope ExtraBold", "position": "top", "offset": 12, "uppercase": True,
               "background": "#ffe5252a", "background_corner": 10, "background_padding": 14, "size": 6}},
]


def _path():
    from classes import info
    return os.path.join(info.USER_PATH, "caption_styles.json")


def _load():
    try:
        with open(_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("styles"), list):
            return data
    except OSError:
        pass
    except ValueError:
        log.warning("caption_styles.json could not be read; keeping it aside", exc_info=True)
        try:
            os.replace(_path(), _path() + ".corrupt")
        except OSError:
            pass
    return {"styles": [], "selected": DEFAULT_ID}


def _save(data):
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        temp = _path() + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=1)
        os.replace(temp, _path())
    except OSError:
        log.warning("Could not save caption styles", exc_info=True)


def complete(style):
    """A full caption style (every key present) from a partial one."""
    full = copy.deepcopy(DEFAULT)
    full.update({k: v for k, v in (style or {}).items() if k in DEFAULT})
    return full


def from_text_style(text_style):
    """Caption style from a picture-editor text style (the way captions used them before styles existed)."""
    s = text_style or {}
    style = {"font_family": s.get("family") or "", "font_bold": bool(s.get("bold")),
             "font_italic": bool(s.get("italic")), "color": s.get("color", "#ffffffff"),
             "stroke": s.get("outline_color", "#ff000000"),
             "stroke_width": min(12.0, float(s.get("outline_width", 0) or 0) * 0.6),
             "letter_spacing": s.get("spacing", 0) or 0}
    if s.get("box"):
        style.update(background=s.get("box_color", "#ff000000"), background_corner=s.get("box_radius", 0))
    return complete(style)


def _text_styles():
    """The picture editor's text styles (built-in and saved), as read-only caption styles."""
    entries = []
    try:
        from windows.thumbnail_editor import TEXT_PRESETS, TemplateStore
        for preset in TEXT_PRESETS:
            entries.append({"id": preset["id"], "name": preset["name"], "group": "text", "builtin": True,
                            "style": from_text_style(preset["style"])})
        for entry in TemplateStore().entries("text"):
            entries.append({"id": entry["id"], "name": entry.get("name", "Text style") + " *", "group": "text",
                            "builtin": True, "style": from_text_style(entry.get("style"))})
    except Exception:    # pylint: disable=broad-except
        log.debug("Text styles unavailable for captions", exc_info=True)
    return entries


def all_styles():
    """Every caption style: built-in, yours, then the picture editor's text styles."""
    result = [{"id": b["id"], "name": b["name"], "group": "caption", "builtin": True, "style": complete(b["style"])}
              for b in BUILTIN]
    for entry in _load()["styles"]:
        if entry.get("id"):
            result.append({"id": entry["id"], "name": entry.get("name") or "My style", "group": "yours",
                           "builtin": False, "style": complete(entry.get("style"))})
    result += _text_styles()
    return result


def get(style_id):
    """The style with this id, or the default one."""
    styles = all_styles()
    found = next((s for s in styles if s["id"] == style_id), None)
    return found or next((s for s in styles if s["id"] == DEFAULT_ID), styles[0])


def selected_id():
    return _load().get("selected") or DEFAULT_ID


def set_selected(style_id):
    data = _load()
    if data.get("selected") != style_id:
        data["selected"] = style_id
        _save(data)


def save_user(name, style, style_id=None):
    """Save one of your styles (a new one when style_id is None). Returns its id."""
    import uuid
    data = _load()
    entry = next((e for e in data["styles"] if e.get("id") == style_id), None) if style_id else None
    if entry is None:
        entry = {"id": "mine:" + uuid.uuid4().hex[:10]}
        data["styles"].append(entry)
    entry["name"] = (name or "My style").strip() or "My style"
    entry["style"] = complete(style)
    _save(data)
    return entry["id"]


def delete_user(style_id):
    data = _load()
    data["styles"] = [e for e in data["styles"] if e.get("id") != style_id]
    if data.get("selected") == style_id:
        data["selected"] = DEFAULT_ID
    _save(data)


def unique_name(base):
    names = {s["name"] for s in all_styles()}
    if base not in names:
        return base
    number = 2
    while "%s %d" % (base, number) in names:
        number += 1
    return "%s %d" % (base, number)


# ---------------------------------------------------------------- applying a style
def caption_words(text_style):
    """The words of an existing caption, as transcribed (undoing capitals a style added)."""
    text = text_style.get("text", "")
    original = text_style.get("caption_text")
    if original and text in (original, original.upper()):
        return original
    return text


def native_style(style, width, height, words=""):
    """A native text-clip style (classes/direct_text.py) for one caption."""
    from classes.direct_text import default_font_family, default_text
    s = complete(style)
    short = float(min(width, height))
    scale = short / 1080.0
    native = default_text(width, height)
    text = words or "Caption"
    native.update(
        text=text.upper() if s["uppercase"] else text, caption_text=text,
        font_family=s["font_family"] or default_font_family(),
        font_bold=bool(s["font_bold"]), font_italic=bool(s["font_italic"]),
        font_size=max(12, round(short * float(s["size"]) / 100.0)),
        letter_spacing=float(s["letter_spacing"] or 0) * scale,
        alignment=s["alignment"] if s["alignment"] in ("left", "center", "right") else "center",
        color=s["color"], stroke=s["stroke"],
        stroke_width=round(float(s["stroke_width"] or 0) * scale, 1),
        background=s["background"],
        background_padding=round(float(s["background_padding"] or 0) * scale),
        background_corner=round(float(s["background_corner"] or 0) * scale),
        width=max(64, round(width * float(s["width"]) / 100.0)), height=max(64, round(height / 8)))
    return native


# style keys copied onto an existing caption when it is restyled (its words stay)
RESTYLE_KEYS = ("font_family", "font_bold", "font_italic", "font_size", "letter_spacing", "alignment", "color",
                "stroke", "stroke_width", "background", "background_padding", "background_corner", "width")


def place(clip_data, style):
    """Put a caption clip where the style says (gravity + vertical offset), replacing any position keyframes."""
    import openshot
    s = complete(style)
    offset = float(s["offset"] or 0) / 100.0
    gravity, y = {"top": (openshot.GRAVITY_TOP, offset),
                  "middle": (openshot.GRAVITY_CENTER, offset)}.get(s["position"], (openshot.GRAVITY_BOTTOM, -offset))
    clip_data["gravity"] = gravity
    points = (clip_data.get("location_y") or {}).get("Points") or []
    first = copy.deepcopy(points[0]) if points else {"co": {"X": 1.0, "Y": 0.0}, "interpolation": 2}
    first["co"]["Y"] = y
    clip_data["location_y"] = {"Points": [first]}
    location_x = (clip_data.get("location_x") or {}).get("Points") or []
    if location_x:
        x_point = copy.deepcopy(location_x[0])
        x_point["co"]["Y"] = 0.0
        clip_data["location_x"] = {"Points": [x_point]}
    return clip_data


def box_rect(style, width, height, box_width, box_height):
    """Where a caption box of this size sits on a width x height picture (for previews)."""
    s = complete(style)
    offset = float(s["offset"] or 0) / 100.0 * height
    x = (width - box_width) / 2.0
    if s["position"] == "top":
        y = offset
    elif s["position"] == "middle":
        y = (height - box_height) / 2.0 + offset
    else:
        y = height - box_height - offset
    return x, y
