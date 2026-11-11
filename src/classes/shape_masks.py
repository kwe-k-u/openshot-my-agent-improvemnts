"""
 @file
 @brief Shape masks (circle, rectangle, heart, star, linear, mirror) drawn as grayscale pictures

 White is "inside": an effect with this picture as its mask changes the clip only there. The picture is cached in the
 user folder under a name made from its settings, so the same mask is never drawn twice.
"""

import hashlib
import json
import math
import os

from qt_api import QtCore, QtGui

from classes import info

SHAPES = [("linear", "Linear"), ("mirror", "Mirror"), ("circle", "Circle"), ("rectangle", "Rectangle"),
          ("heart", "Heart"), ("star", "Star")]

DEFAULTS = {"shape": "circle", "feather": 15, "width": 60, "height": 60, "rotation": 0, "x": 0, "y": 0,
            "corner": 0, "invert": False}
MAX_SIDE = 640


def folder():
    return os.path.join(info.USER_PATH, "masks")


def _heart(w, h):
    path = QtGui.QPainterPath()
    path.moveTo(0, h * 0.30)
    path.cubicTo(-w * 0.05, -h * 0.20, -w * 0.50, -h * 0.10, -w * 0.50, h * 0.18)
    path.cubicTo(-w * 0.50, h * 0.45, -w * 0.10, h * 0.62, 0, h * 0.80)
    path.cubicTo(w * 0.10, h * 0.62, w * 0.50, h * 0.45, w * 0.50, h * 0.18)
    path.cubicTo(w * 0.50, -h * 0.10, w * 0.05, -h * 0.20, 0, h * 0.30)
    path.translate(0, -h * 0.30)
    return path


def _star(w, h):
    polygon = QtGui.QPolygonF()
    for point in range(10):
        radius = 0.5 if point % 2 == 0 else 0.21
        angle = -math.pi / 2 + point * math.pi / 5
        polygon.append(QtCore.QPointF(math.cos(angle) * radius * w * 1.05, math.sin(angle) * radius * h * 1.05))
    path = QtGui.QPainterPath()
    path.addPolygon(polygon)
    path.closeSubpath()
    return path


def mask_image(params, width, height):
    """The mask as a grayscale picture of the given proportions (at most MAX_SIDE wide)."""
    settings = dict(DEFAULTS)
    settings.update(params or {})
    scale = min(1.0, MAX_SIDE / float(max(width, 1)))
    w, h = max(16, int(width * scale)), max(16, int(height * scale))
    image = QtGui.QImage(w, h, QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor("black"))
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(QtGui.QColor("white"))
    centre_x = w / 2.0 + settings["x"] / 200.0 * w
    centre_y = h / 2.0 + settings["y"] / 200.0 * h
    painter.translate(centre_x, centre_y)
    painter.rotate(settings["rotation"])
    shape = settings["shape"]
    reach = math.hypot(w, h)
    feather = max(0, min(100, settings["feather"]))
    if shape == "linear":
        # everything on one side of a line; the feather is a gradient across the line
        soft = max(1.0, reach * feather / 200.0)
        gradient = QtGui.QLinearGradient(-soft, 0, soft, 0)
        gradient.setColorAt(0, QtGui.QColor("white"))
        gradient.setColorAt(1, QtGui.QColor("black"))
        painter.fillRect(QtCore.QRectF(-reach, -reach, reach - soft, 2 * reach), QtGui.QColor("white"))
        painter.fillRect(QtCore.QRectF(-soft, -reach, 2 * soft, 2 * reach), gradient)
    elif shape == "mirror":
        band = max(2.0, h * settings["height"] / 100.0)
        soft = max(1.0, band * feather / 100.0 / 1.0)
        gradient = QtGui.QLinearGradient(0, -band / 2 - soft, 0, band / 2 + soft)
        edge = soft / (band + 2 * soft)
        gradient.setColorAt(0, QtGui.QColor("black"))
        gradient.setColorAt(min(0.49, edge), QtGui.QColor("white"))
        gradient.setColorAt(max(0.51, 1 - edge), QtGui.QColor("white"))
        gradient.setColorAt(1, QtGui.QColor("black"))
        painter.fillRect(QtCore.QRectF(-reach, -band / 2 - soft, 2 * reach, band + 2 * soft), gradient)
    else:
        base = min(w, h)
        shape_w, shape_h = base * settings["width"] / 100.0, base * settings["height"] / 100.0
        if shape == "circle":
            painter.drawEllipse(QtCore.QRectF(-shape_w / 2, -shape_h / 2, shape_w, shape_h))
        elif shape == "rectangle":
            radius = min(shape_w, shape_h) / 2.0 * settings["corner"] / 100.0
            painter.drawRoundedRect(QtCore.QRectF(-shape_w / 2, -shape_h / 2, shape_w, shape_h), radius, radius)
        elif shape == "heart":
            painter.drawPath(_heart(shape_w, shape_h))
        elif shape == "star":
            painter.drawPath(_star(shape_w, shape_h))
    painter.end()
    if shape not in ("linear", "mirror") and feather > 0:
        image = _soften(image, feather * min(w, h) / 400.0)
    return image


def _soften(image, radius):
    """Blur by shrinking and growing, which is cheap and smooth enough for a mask edge."""
    w, h = image.width(), image.height()
    steps = max(1, int(radius))
    result = image
    for _ in range(2):
        factor = 1.0 + steps / 2.0
        result = result.scaled(max(4, int(w / factor)), max(4, int(h / factor)), QtCore.Qt.IgnoreAspectRatio,
                               QtCore.Qt.SmoothTransformation)
        result = result.scaled(w, h, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
    return result


def mask_path(params, width, height, negative=False):
    """Path of the mask picture for these settings (drawn and saved the first time). `negative` swaps black and
    white, which is what the Mask effect needs to display a mask."""
    key = json.dumps({k: params.get(k) for k in sorted(DEFAULTS) if k != "invert"}, sort_keys=True)
    key += "%dx%d%s" % (width, height, "n" if negative else "")
    path = os.path.join(folder(), hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".png")
    if not os.path.exists(path):
        os.makedirs(folder(), exist_ok=True)
        image = mask_image(params, width, height)
        if negative:
            image.invertPixels()
        image.save(path, "PNG")
    return path


def reader_json(path):
    """The mask reader record the effects expect for a picture file."""
    import openshot
    return json.loads(openshot.Clip(path).Json())["reader"]
