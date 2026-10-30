"""
 @file
 @brief Social-media "safe zone" overlays

 Shows where the TikTok / Instagram / YouTube Shorts apps draw their own buttons, user name, caption and bars on
 top of a post, so text and faces can be placed clear of them. The areas are approximate (the apps move them a
 little between versions and phones). They are given for a 1080 x 1920 vertical post and scale to any canvas.
 The overlay is for the editor only: it is never part of an exported picture or video.

 The set of switched-on platforms is shared by the picture editor and the video preview.
"""

from qt_api import QtCore, QtGui, QtWidgets

REFERENCE = (1080.0, 1920.0)

# platform -> (colour, [(label, x0, y0, x1, y1), ...]) in 1080 x 1920 pixels
PLATFORMS = {
    "TikTok": ("#fe2c55", [
        ("Search / Following tabs", 0, 0, 1080, 150),
        ("Like, comment, share", 900, 760, 1080, 1500),
        ("User name, caption, sound, bottom bar", 0, 1500, 1080, 1920),
    ]),
    "Instagram Reels": ("#c13584", [
        ("Top bar", 0, 0, 1080, 220),
        ("Like, comment, share", 930, 1020, 1080, 1500),
        ("User name, caption, audio", 0, 1500, 1080, 1920),
    ]),
    "Instagram Stories": ("#f58529", [
        ("Profile and progress bar", 0, 0, 1080, 250),
        ("Message bar", 0, 1670, 1080, 1920),
    ]),
    "YouTube Shorts": ("#ff3030", [
        ("Top bar", 0, 0, 1080, 200),
        ("Like, comment, share", 900, 1000, 1080, 1600),
        ("Channel, title, bottom bar", 0, 1450, 1080, 1920),
    ]),
}
GRID_NAME = "Instagram profile grid (3:4)"
GRID_COLOUR = "#2a82da"
NAMES = list(PLATFORMS) + [GRID_NAME]

_active = []
_listeners = []


def active():
    return list(_active)


def is_active(name):
    return name in _active


def set_active(name, on):
    if on and name not in _active:
        _active.append(name)
    elif not on and name in _active:
        _active.remove(name)
    else:
        return
    _notify()


def clear():
    del _active[:]
    _notify()


def _notify():
    for callback in list(_listeners):
        try:
            callback()
        except RuntimeError:    # the widget behind the callback is gone
            remove_listener(callback)


def add_listener(callback):
    if callback not in _listeners:
        _listeners.append(callback)


def remove_listener(callback):
    if callback in _listeners:
        _listeners.remove(callback)


def build_menu(parent, extra_label="Safe zones"):
    """A menu of check boxes, one per platform, bound to the shared set."""
    menu = QtWidgets.QMenu(extra_label, parent)
    actions = {}

    def toggled(name, checked):
        set_active(name, checked)

    for name in NAMES:
        action = menu.addAction(name)
        action.setCheckable(True)
        action.setChecked(is_active(name))
        action.toggled.connect(lambda checked, n=name: toggled(n, checked))
        actions[name] = action
    menu.addSeparator()
    menu.addAction("Hide all", clear)

    def sync():
        for name, action in actions.items():
            if action.isChecked() != is_active(name):
                action.blockSignals(True)
                action.setChecked(is_active(name))
                action.blockSignals(False)

    add_listener(sync)
    menu.destroyed.connect(lambda *_: remove_listener(sync))
    return menu


def grid_crop(rect):
    """The part of a post that the Instagram profile grid shows (3:4, centred)."""
    width, height = rect.width(), rect.height()
    if width * 4.0 > height * 3.0:    # wider than 3:4: the sides are cut
        crop_w = height * 3.0 / 4.0
        return QtCore.QRectF(rect.left() + (width - crop_w) / 2.0, rect.top(), crop_w, height)
    crop_h = width * 4.0 / 3.0
    return QtCore.QRectF(rect.left(), rect.top() + (height - crop_h) / 2.0, width, crop_h)


def _label(painter, rect, text, colour, unit):
    font = QtGui.QFont()
    font.setBold(True)
    font.setPixelSize(max(8, int(unit * 26)))
    painter.setFont(font)
    painter.setPen(QtGui.QColor("#ffffff"))
    painter.drawText(rect.adjusted(unit * 8, unit * 6, -unit * 8, -unit * 6),
                     QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop | QtCore.Qt.TextWordWrap, text)


def draw(painter, rect, names=None):
    """Paint the shaded no-go areas of the switched-on platforms over `rect` (the post)."""
    names = _active if names is None else names
    if not names:
        return
    rect = QtCore.QRectF(rect)
    painter.save()
    painter.setClipRect(rect)
    unit = rect.width() / REFERENCE[0]
    sx, sy = rect.width() / REFERENCE[0], rect.height() / REFERENCE[1]
    for name in names:
        if name == GRID_NAME:
            crop = grid_crop(rect)
            colour = QtGui.QColor(GRID_COLOUR)
            shade = QtGui.QColor(colour)
            shade.setAlpha(95)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(shade)
            for band in (QtCore.QRectF(rect.left(), rect.top(), rect.width(), crop.top() - rect.top()),
                         QtCore.QRectF(rect.left(), crop.bottom(), rect.width(), rect.bottom() - crop.bottom()),
                         QtCore.QRectF(rect.left(), crop.top(), crop.left() - rect.left(), crop.height()),
                         QtCore.QRectF(crop.right(), crop.top(), rect.right() - crop.right(), crop.height())):
                if band.width() > 0.5 and band.height() > 0.5:
                    painter.drawRect(band)
                    _label(painter, band, "Cut off in the profile grid", colour, unit)
            continue
        if name not in PLATFORMS:
            continue
        colour = QtGui.QColor(PLATFORMS[name][0])
        fill = QtGui.QColor(colour)
        fill.setAlpha(85)
        pen = QtGui.QPen(colour, max(1.0, unit * 3))
        pen.setStyle(QtCore.Qt.DashLine)
        for label, x0, y0, x1, y1 in PLATFORMS[name][1]:
            zone = QtCore.QRectF(rect.left() + x0 * sx, rect.top() + y0 * sy, (x1 - x0) * sx, (y1 - y0) * sy)
            painter.setPen(pen)
            painter.setBrush(fill)
            painter.drawRect(zone)
            _label(painter, zone, name + ": " + label, colour, unit)
    painter.restore()
