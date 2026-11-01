"""
 @file
 @brief Design / brand guides: the user describes what a project (or a template) should look like, and agents read it

 A project guide is saved inside the project file. Template guides are kept in the user's folder, keyed by template
 id, so they work for built-in and custom templates, video and photo alike, and are not lost when a project is
 replaced. A guide is a handful of free-text fields; empty ones are left out when an agent reads it.
"""

import json
import os

from classes import info

FIELDS = [
    ("overview", "What this is for", "Describe the project in detail: the audience, the goal, the feeling it should give, and what the finished video or pictures should look like."),
    ("colors", "Colours", "Brand colours with hex codes and how to use them, e.g. #FF5A1F for highlights, dark #101820 backgrounds, never pure white text."),
    ("fonts", "Fonts and text", "Fonts, sizes, where text goes, capital letters, how long a title may be, caption style."),
    ("style", "Style and mood", "Look and feel: bright or moody, clean or busy, effects and transitions to use, pacing and cut length, music feel."),
    ("layout", "Layout and framing", "Safe zones, where the logo goes, aspect ratio, how much empty space, how photos are cropped."),
    ("dos", "Always do", "Rules that must be followed."),
    ("donts", "Never do", "Things to avoid."),
    ("notes", "Anything else", "Extra instructions for whoever edits this: people, names, spellings, links, reference examples."),
]
FIELD_IDS = [f[0] for f in FIELDS]
TEMPLATE_FILE = os.path.join(info.USER_PATH, "template_guides.json")


def clean(guide):
    """Keep only the known fields, as stripped text."""
    return {key: str(guide.get(key, "")).strip() for key in FIELD_IDS if str(guide.get(key, "")).strip()}


def is_empty(guide):
    return not clean(guide or {})


# ---- project (inside the .osp)
def project_guide(app):
    value = app.project.get("brand_guide")
    return clean(value) if isinstance(value, dict) else {}


def set_project_guide(app, guide):
    app.updates.update(["brand_guide"], clean(guide))


# ---- templates (user folder)
def _read():
    try:
        with open(TEMPLATE_FILE, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def template_guides():
    return _read()


def template_guide(template_id):
    return clean(_read().get(template_id, {}))


def set_template_guide(template_id, guide, name=""):
    data = _read()
    guide = clean(guide)
    if guide:
        data[template_id] = dict(guide, _name=name or data.get(template_id, {}).get("_name", template_id))
    else:
        data.pop(template_id, None)
    os.makedirs(os.path.dirname(TEMPLATE_FILE), exist_ok=True)
    temp = TEMPLATE_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=1)
    os.replace(temp, TEMPLATE_FILE)


def for_agent(app, scope="all"):
    """What an agent should read before editing."""
    result = {"how_to_use": "Follow these instructions when you edit. Project rules come first; a template's guide applies "
                            "whenever you use that template. Say so if a request conflicts with the guide."}
    if scope in ("all", "project"):
        guide = project_guide(app)
        result["project"] = guide or None
    if scope in ("all", "template"):
        result["templates"] = [
            {"template_id": key, "name": value.get("_name", key), "guide": clean(value)}
            for key, value in template_guides().items() if clean(value)]
    return result
