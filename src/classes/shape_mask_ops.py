"""
 @file
 @brief Masks drawn on a clip or on one of its effects (squares and pen shapes)

 A mask is a list of shapes (in 0..1 picture coordinates) with a feather and an invert switch, kept on the effect it
 limits as `effect["shape_mask"]`.  The shapes are drawn into a grayscale picture (see shape_masks.py) which is handed
 to the effect as its mask: the effect only changes the picture where the mask is white.

 * On an effect: `mask_reader` of that effect is the picture, so a Blur (say) only blurs inside the shapes.
 * On the video itself ("cut out"): a Mask effect is added to the clip; the clip is only visible inside the shapes.
"""

import copy
import json

import openshot

from classes.app import get_app
from classes.logger import log
from classes.query import Clip
from classes import shape_masks

MARK = "shape-mask"      # "ui-menu" value of the Mask effect that cuts a clip out


def empty_mask():
    return {"shapes": [], "feather": 8, "invert": False}


def mask_size(data):
    """Pixel size of the clip's source picture (the masks are drawn with the same proportions)."""
    reader = (data or {}).get("reader") or {}
    return int(reader.get("width") or 1920), int(reader.get("height") or 1080)


def find_effect(data, effect_id):
    for effect in (data or {}).get("effects") or []:
        if isinstance(effect, dict) and effect.get("id") == effect_id:
            return effect
    return None


def find_cutout(data):
    for effect in (data or {}).get("effects") or []:
        if isinstance(effect, dict) and effect.get("ui-menu") == MARK:
            return effect
    return None


def get_mask(clip_id, effect_id=None):
    """A copy of the mask on the effect (or the clip's cut-out mask when `effect_id` is None), else None."""
    clip = Clip.get(id=clip_id)
    if not clip:
        return None
    target = find_effect(clip.data, effect_id) if effect_id else find_cutout(clip.data)
    mask = (target or {}).get("shape_mask")
    if mask and mask.get("shapes"):
        return copy.deepcopy(mask)
    return None


def valid_shape(shape):
    if not isinstance(shape, dict):
        return False
    if shape.get("type") == "rect":
        return float(shape.get("w", 0.0)) > 0.002 and float(shape.get("h", 0.0)) > 0.002
    if shape.get("type") == "pen":
        return len(shape.get("points") or []) >= 3
    if shape.get("type") == "curve":
        nodes = shape.get("nodes") or []
        return len(nodes) >= 2 and all(isinstance(n, dict) and "p" in n for n in nodes)
    return False


SETTINGS_KEY = "cutout_mask_settings"    # a clip's cut-out Soft edge / Invert, kept while it has no shapes


def get_settings(clip_id, effect_id=None):
    """Soft edge and Invert of a mask, also when it has no shapes (they are kept when the shapes are removed)."""
    settings = {"feather": 8.0, "invert": False}
    clip = Clip.get(id=clip_id)
    if not clip or not isinstance(clip.data, dict):
        return settings
    if effect_id:
        saved = (find_effect(clip.data, effect_id) or {}).get("shape_mask") or {}
    else:
        saved = (find_cutout(clip.data) or {}).get("shape_mask") or clip.data.get(SETTINGS_KEY) or {}
    if isinstance(saved, dict):
        if saved.get("feather") is not None:
            settings["feather"] = float(saved.get("feather") or 0)
        settings["invert"] = bool(saved.get("invert", False))
    return settings


def mask_or_settings(clip_id, effect_id=None):
    """The mask to edit: the saved shapes, or none yet with the saved Soft edge / Invert."""
    mask = get_mask(clip_id, effect_id)
    if mask:
        return mask
    mask = empty_mask()
    mask.update(get_settings(clip_id, effect_id))
    return mask


def _next_order(effects):
    orders = [int(e.get("order", 0) or 0) for e in effects if isinstance(e, dict)]
    return (max(orders) + 1) if orders else 1


def apply_mask(clip_id, effect_id, mask):
    """Write the mask to the clip (adding or removing the cut-out Mask effect as needed).  Returns True on change."""
    clip = Clip.get(id=clip_id)
    if not clip or not isinstance(clip.data, dict):
        return False
    data = clip.data
    effects = data.get("effects")
    if not isinstance(effects, list):
        effects = list(effects) if effects else []
        data["effects"] = effects
    width, height = mask_size(data)
    shapes = [copy.deepcopy(s) for s in (mask or {}).get("shapes", []) if valid_shape(s)]
    feather = float((mask or {}).get("feather", 8) or 0)
    invert = bool((mask or {}).get("invert", False))

    target = find_effect(data, effect_id) if effect_id else find_cutout(data)
    cutout = effect_id is None or bool(target and target.get("ui-menu") == MARK)

    settings = {"feather": feather, "invert": invert}
    if not shapes:
        # The shapes go, but the Soft edge / Invert chosen for this mask stay for the next one drawn
        if cutout:
            changed = data.get(SETTINGS_KEY) != settings
            data[SETTINGS_KEY] = settings
            if target is not None:
                effects.remove(target)
            elif not changed:
                return False
        else:
            if target is None:
                return False
            target["mask_reader"] = {}
            target["shape_mask"] = {"shapes": [], "feather": feather, "invert": invert}
    else:
        if cutout:
            data[SETTINGS_KEY] = settings
        if target is None:
            effect = openshot.EffectInfo().CreateEffect("Mask")
            effect.Id(get_app().project.generate_id())
            target = json.loads(effect.Json())
            target["order"] = _next_order(effects)
            target["brightness"] = json.loads(openshot.Keyframe(0.0).Json())
            target["contrast"] = json.loads(openshot.Keyframe(0.0).Json())
            effects.append(target)
        path = shape_masks.shapes_path(shapes, feather, invert, width, height)
        target["mask_reader"] = shape_masks.reader_json(path)
        if cutout:
            target["mask_invert"] = True      # the Mask effect shows the clip where the picture is white
            target["ui-menu"] = MARK
            target["apply_before_clip"] = True
        else:
            target["mask_invert"] = False
        target["shape_mask"] = {"shapes": shapes, "feather": feather, "invert": invert}

    data.pop("reader", None)
    clip.save()
    try:
        get_app().window.refreshFrameSignal.emit()
    except Exception:
        log.debug("Could not refresh the preview after a mask change", exc_info=True)
    return True


def refresh_all():
    """Re-draw every mask picture that is missing or lives somewhere else (a project opened on another computer)."""
    changed = 0
    for clip in Clip.filter():
        data = clip.data if isinstance(clip.data, dict) else {}
        dirty = False
        for effect in data.get("effects") or []:
            mask = effect.get("shape_mask") if isinstance(effect, dict) else None
            if not mask or not mask.get("shapes"):
                continue
            try:
                width, height = mask_size(data)
                path = shape_masks.shapes_path(mask["shapes"], mask.get("feather", 0), mask.get("invert", False),
                                               width, height)
                current = (effect.get("mask_reader") or {}).get("path")
                if current != path:
                    effect["mask_reader"] = shape_masks.reader_json(path)
                    dirty = True
            except Exception:
                log.warning("Could not restore a mask picture", exc_info=True)
        if dirty:
            data.pop("reader", None)
            clip.save()
            changed += 1
    return changed
