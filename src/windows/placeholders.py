"""
 @file
 @brief Placeholder clips: empty slots a template leaves on the timeline, filled later by dropping media on them

 A placeholder is an ordinary picture clip (a numbered "drop here" slate) carrying a "placeholder" record with the
 motion the real media should get. When a clip is added to the timeline on the same track and over a placeholder
 (dragged from Project Files, dropped from the desktop, or filled from a selection), the new clip takes the
 placeholder's position, length and motion, and the placeholder goes away.
"""

import copy
import os

from qt_api import QtCore, QtGui

from classes import info
from classes.app import get_app
from classes.query import Clip

KEY = "placeholder"
MIN_OVERLAP = 0.25    # share of the slot the dropped clip has to cover
suspended = False    # True while a template lays out its own slots, so it does not fill them by accident


def folder():
    return os.path.join(info.USER_PATH, "placeholders")


def slate_path(number, width, height):
    """Path of the numbered "drop here" picture for slot `number` (made on first use)."""
    width, height = max(160, int(width) // 2), max(90, int(height) // 2)
    path = os.path.join(folder(), "slate2-%d-%dx%d.png" % (number, width, height))
    if not os.path.exists(path):
        os.makedirs(folder(), exist_ok=True)
        image = QtGui.QImage(width, height, QtGui.QImage.Format_ARGB32)
        painter = QtGui.QPainter(image)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        gradient = QtGui.QLinearGradient(0, 0, 0, height)
        gradient.setColorAt(0, QtGui.QColor("#343a4a"))
        gradient.setColorAt(1, QtGui.QColor("#1b1e27"))
        painter.fillRect(image.rect(), gradient)
        margin = min(width, height) * 0.05
        pen = QtGui.QPen(QtGui.QColor("#f8973a"), max(2, min(width, height) * 0.008))
        pen.setStyle(QtCore.Qt.DashLine)
        painter.setPen(pen)
        painter.drawRoundedRect(QtCore.QRectF(margin, margin, width - 2 * margin, height - 2 * margin), margin, margin)
        font = QtGui.QFont("Manrope ExtraBold")
        font.setPixelSize(int(min(width, height) * 0.34))
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#ffffff"))
        painter.drawText(QtCore.QRectF(0, 0, width, height * 0.66), QtCore.Qt.AlignCenter, str(number))
        font.setPixelSize(max(8, int(min(width, height) * 0.055)))
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#f8973a"))
        painter.drawText(QtCore.QRectF(margin, height * 0.62, width - 2 * margin, height * 0.2), QtCore.Qt.AlignCenter,
                         "DROP A VIDEO\nOR PHOTO HERE")
        painter.end()
        image.save(path, "PNG")
    return path


def is_placeholder(data):
    return bool(data.get(KEY))


def all_placeholders():
    """Placeholder clips, in timeline order."""
    found = [c for c in Clip.filter() if c.data.get(KEY)]
    return sorted(found, key=lambda c: (float(c.data["position"]), c.data["layer"]))


def count():
    return len(all_placeholders())


def mark(clip, number, props, static=None):
    """Turn a freshly added picture clip into placeholder `number`; `props` is the motion the real media gets."""
    data = clip.data
    data[KEY] = {"slot": number, "props": copy.deepcopy(props)}
    data["title"] = "Slot %d: drop media here" % number
    if static:
        data.update(copy.deepcopy(static))
    clip.save()


def adopt(new_clip):
    """Called with the JSON of a clip about to be added. If it lands on a placeholder, move it into the slot, give
    it the slot's length and motion, and return the placeholder clip for the caller to delete."""
    if suspended or new_clip.get(KEY) or new_clip.get("direct_text") or new_clip.get("caption"):
        return None
    reader = new_clip.get("reader") or {}
    if os.path.normpath(os.path.dirname(str(reader.get("path", "")))) == os.path.normpath(folder()):
        return None
    holders = all_placeholders()
    if not holders:
        return None
    start = float(new_clip["position"])
    span = max(float(new_clip["end"]) - float(new_clip["start"]), 0.01)
    best, best_gap = None, None
    for holder in holders:
        data = holder.data
        if data["layer"] != new_clip["layer"]:
            continue
        slot_start = float(data["position"])
        slot_length = max(float(data["end"]) - float(data["start"]), 0.01)
        share = (min(start + span, slot_start + slot_length) - max(start, slot_start)) / slot_length
        if share < MIN_OVERLAP:
            continue
        # A long clip can cover several slots: the one under its left edge (where it was dropped) wins
        gap = max(slot_start - start, start - (slot_start + slot_length), 0.0)
        if best_gap is None or gap < best_gap - 1e-6:
            best, best_gap = holder, gap
    if best is None:
        return None
    slot = best.data
    slot_length = float(slot["end"]) - float(slot["start"])
    begin = float(new_clip["start"])
    available = float(new_clip["end"]) - begin
    still = reader.get("media_type") == "image"
    new_clip["position"] = float(slot["position"])
    new_clip["end"] = begin + (slot_length if still else min(slot_length, available))
    new_clip["scale"] = 0    # crop to fill the frame
    new_clip.pop("_auto_transition", None)
    new_clip.update(copy.deepcopy(slot[KEY].get("props") or {}))
    return best


def fill(window, files):
    """Pour `files` into the placeholders, first to last. Returns how many were filled."""
    from qt_api import QPointF
    app = get_app()
    filled = 0
    import uuid
    previous = app.updates.transaction_id
    app.updates.transaction_id = str(uuid.uuid4())
    try:
        for holder, file in zip(all_placeholders(), files):
            data = holder.data
            window.timeline.item_ids = []
            if window.timeline.addClip(file.id, QPointF(float(data["position"]), 0), data["layer"], call_manual_move=False):
                filled += 1
    finally:
        app.updates.transaction_id = previous
    if filled:
        window.timeline.geometry.mark_dirty()
        window.timeline.update()
    return filled
