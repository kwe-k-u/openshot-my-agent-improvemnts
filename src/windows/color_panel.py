"""
 @file
 @brief The "Color" tab of the studio side panel: filters, adjustments, curves and masks for the selected clips

 Tabs, in the spirit of the editing apps people already know:
   Filters  - a card per look, drawn on the user's own footage, with an intensity slider and LUT loading
   Adjust   - Light (exposure, contrast, highlights, shadows, fade), Color (temperature, tint, hue, saturation,
              vibrance) and Effects (sharpen, grain), every slider centred on 0 with a colour-coded track
   Curves   - master, red, green and blue curves you drag
   Mask     - a shape (linear, mirror, circle, rectangle, heart, star) with feather, size, rotation, position and
              invert; the adjustments then apply only inside it, or the clip shows only inside it

 Everything is written to the clip's effects (Color Grade, Hue, Sharpen, Film Grain, Mask), so the Properties panel,
 the timeline, undo and export all see the same thing. Dragging is live and records one undo step when let go.
"""

import json

from qt_api import QtCore, QtGui, QtWidgets

from classes import color_looks, shape_masks
from classes.app import get_app
from classes.color_presets import (COLOR_GRADE_CLASS_NAME, _constant_property, _set_curve, _wheel_entry,
                                   default_curve_data, default_wheels_data, is_color_grade_effect)
from classes.look_presets import set_effect_property_value
from classes.query import Clip

Qt = QtCore.Qt
MASKED_EFFECTS = ("ColorGrade", "Hue", "Sharpen", "FilmGrain", "HslAdjust", "Vignette")    # what a mask limits
CURVE_KEYS = (("curve_all", "RGB", "#dddddd"), ("curve_red", "R", "#ff5a5a"), ("curve_green", "G", "#4fd16a"),
              ("curve_blue", "B", "#5a8cff"))

HSL_COLORS = [("red", "Red", "#ff3b30"), ("orange", "Orange", "#ff9500"), ("yellow", "Yellow", "#ffd60a"),
              ("green", "Green", "#34c759"), ("aqua", "Aqua", "#30d5c8"), ("blue", "Blue", "#0a84ff"),
              ("purple", "Purple", "#af52de"), ("magenta", "Magenta", "#ff2d92")]
HSL_WHAT = (("hue", "Hue"), ("saturation", "Saturation"), ("luminance", "Luminance"))
WHEELS = (("shadows", "Shadows"), ("midtones", "Midtones"), ("highlights", "Highlights"), ("global", "Global"))
WHEEL_STRENGTH = 0.3    # how much color the edge of a wheel adds

RAINBOW = ["#ff2d2d", "#ff9a1a", "#ffe11a", "#2fdc4a", "#1ad8ff", "#2f5bff", "#c22fff", "#ff2d2d"]
VIVID = ["#808080"] + RAINBOW[:-1]    # grey on the left, every colour at full strength on the right
# key: (label, low, high, neutral, track colours, tip)
LIGHT = [
    ("exposure", "Exposure", -100, 100, 0, ["#000000", "#5a5a5a", "#ffffff"], "Overall brightness, in stops of light"),
    ("contrast", "Contrast", -100, 100, 0, ["#000000", "#ffffff"], "Separation between darks and lights"),
    ("highlights", "Highlights", -100, 100, 0, ["#6b6b6b", "#d6d6d6", "#ffffff"], "Pull the brightest parts down or push them up"),
    ("shadows", "Shadows", -100, 100, 0, ["#000000", "#3a3a3a", "#9a9a9a"], "Deepen or lift the darkest parts"),
    ("fade", "Fade", 0, 100, 0, ["#000000", "#5e5e5e"], "Lift the blacks for a washed-out, filmic look"),
]
COLOR = [
    ("temperature", "Temperature", -100, 100, 0, ["#0047ff", "#3d8bff", "#bfe0ff", "#ffd9a8", "#ff8c1a", "#ff5a00"],
     "Cooler (blue) to warmer (orange)"),
    ("tint", "Tint", -100, 100, 0, ["#00c43a", "#5fe88a", "#e8ffe8", "#ffd6f5", "#ff4fd8", "#d600b8"], "Green to magenta"),
    ("hue", "Hue", -180, 180, 0, RAINBOW, "Turn all the colors around the color wheel"),
    ("saturation", "Saturation", -100, 100, 0, VIVID, "How strong the colors are"),
    ("vibrance", "Vibrance", -100, 100, 0, VIVID, "Boost dull colors more than strong ones"),
]
EFFECTS = [
    ("sharpen", "Sharpen", 0, 100, 0, ["#4a4a4a", "#ffffff"], "Crisper edges"),
    ("grain", "Grain", 0, 100, 0, ["#4a4a4a", "#d0d0d0"], "Film grain"),
    ("vignette", "Vignette", -100, 100, 0, ["#ffffff", "#808080", "#000000"], "Darken (right) or lighten (left) the edges"),
]
PARAMS = {row[0]: row for row in LIGHT + COLOR + EFFECTS}

# slider value (-100..100) -> Color Grade control
GRADE = {"exposure": ("exposure", lambda u: u / 100.0 * 1.5), "contrast": ("contrast", lambda u: u / 100.0),
         "highlights": ("highlights", lambda u: u / 100.0), "shadows": ("shadows", lambda u: u / 100.0),
         "temperature": ("temperature", lambda u: u / 100.0), "tint": ("tint", lambda u: u / 100.0),
         "saturation": ("saturation", lambda u: 1.0 + u / 100.0), "vibrance": ("vibrance", lambda u: u / 100.0),
         "strength": ("mix", lambda u: u / 100.0)}
GRADE_BACK = {"exposure": lambda v: v / 1.5 * 100.0, "saturation": lambda v: (v - 1.0) * 100.0,
              "strength": lambda v: v * 100.0}
FADE_SPAN = 0.25    # the black point rises this far at Fade 100


# ------------------------------------------------------------------ reading and writing a clip's effects
def effect_value(effect_json, key, fallback):
    """The effect's value for a property (its first keyframe)."""
    prop = effect_json.get(key) if effect_json else None
    points = prop.get("Points") if isinstance(prop, dict) else None
    if points:
        try:
            return float(points[0]["co"]["Y"])
        except (KeyError, TypeError, ValueError):
            pass
    return fallback


def find_effect(data, class_name):
    for effect_json in data.get("effects") or []:
        if isinstance(effect_json, dict) and effect_json.get("class_name") == class_name:
            return effect_json
    return None


def add_effect(data, class_name, create):
    effect_json = create(class_name)
    if class_name != COLOR_GRADE_CLASS_NAME:
        effect_json["ui-menu"] = "adjust"
    effects = data.get("effects")
    if not isinstance(effects, list):
        effects = list(effects) if effects else []
        data["effects"] = effects
    effects.append(effect_json)
    attach_mask(data, effect_json)
    return effect_json


def remove_effect(data, class_name):
    effects = [e for e in data.get("effects") or [] if not (isinstance(e, dict) and e.get("class_name") == class_name)]
    changed = len(effects) != len(data.get("effects") or [])
    data["effects"] = effects
    return changed


def read_ui(data, key):
    """A slider's value for this clip (neutral when the clip has no such adjustment)."""
    if key.startswith("hsl:"):
        _tag, color, what = key.split(":")
        return effect_value(find_effect(data, "HslAdjust"), "%s_%s" % (color, what), 0.0) * 100.0
    if key.startswith("wheel:"):
        _tag, region, _what = key.split(":")
        entry = (((find_effect(data, COLOR_GRADE_CLASS_NAME) or {}).get("wheels") or {}).get(region)) or {}
        return effect_value(entry, "luma_keyframes", 0.0) * 100.0
    if key == "vignette":
        return effect_value(find_effect(data, "Vignette"), "amount", 0.0) * 100.0
    neutral = 100.0 if key == "strength" else PARAMS[key][4]
    if key in GRADE:
        grade = find_effect(data, COLOR_GRADE_CLASS_NAME)
        prop, _fn = GRADE[key]
        engine_neutral = {"saturation": 1.0, "mix": 1.0}.get(prop, 0.0)
        value = effect_value(grade, prop, engine_neutral)
        return GRADE_BACK.get(key, lambda v: v * 100.0)(value) if grade else neutral
    if key == "fade":
        grade = find_effect(data, COLOR_GRADE_CLASS_NAME)
        nodes = ((grade or {}).get("curve_all") or {}).get("nodes") or []
        return effect_value(nodes[0], "y", 0.0) / FADE_SPAN * 100.0 if nodes else 0.0
    if key == "hue":
        value = effect_value(find_effect(data, "Hue"), "hue", 0.0)
        degrees = value * 360.0
        return degrees - 360.0 if degrees > 180.0 else degrees
    if key == "sharpen":
        return effect_value(find_effect(data, "Sharpen"), "amount", 0.0) / 20.0 * 100.0
    if key == "grain":
        return effect_value(find_effect(data, "FilmGrain"), "amount", 0.0) * 100.0 if find_effect(data, "FilmGrain") else 0.0
    return neutral


def hsl_is_neutral(effect_json):
    return all(abs(effect_value(effect_json, "%s_%s" % (color, what), 0.0)) < 0.005
               for color, _n, _c in HSL_COLORS for what, _t in HSL_WHAT)


def write_ui(data, key, ui, create):
    """Set one adjustment on a clip's JSON. Neutral Hue, Sharpen, Grain, Vignette and HSL take their effect off
    the clip again."""
    if key.startswith("hsl:"):
        _tag, color, what = key.split(":")
        effect_json = find_effect(data, "HslAdjust") or add_effect(data, "HslAdjust", create)
        set_effect_property_value(effect_json, "%s_%s" % (color, what), ui / 100.0)
        if hsl_is_neutral(effect_json):
            remove_effect(data, "HslAdjust")
        return
    if key.startswith("wheel:"):
        _tag, region, _what = key.split(":")
        grade = find_effect(data, COLOR_GRADE_CLASS_NAME) or add_effect(data, COLOR_GRADE_CLASS_NAME, create)
        wheels = grade.setdefault("wheels", default_wheels_data())
        entry = wheels.get(region) or _wheel_entry()
        wheels[region] = _wheel_entry(read_wheel_color(entry), effect_value(entry, "amount_keyframes", 0.0), ui / 100.0)
        return
    if key == "vignette":
        if abs(ui) < 0.5:
            remove_effect(data, "Vignette")
            return
        effect_json = find_effect(data, "Vignette") or add_effect(data, "Vignette", create)
        set_effect_property_value(effect_json, "amount", ui / 100.0)
        return
    if key in GRADE or key == "fade":
        grade = find_effect(data, COLOR_GRADE_CLASS_NAME) or add_effect(data, COLOR_GRADE_CLASS_NAME, create)
        if key == "fade":
            curve = grade.get("curve_all") or default_curve_data()
            grade["curve_all"] = curve
            curve["nodes"][0]["y"] = _constant_property(ui / 100.0 * FADE_SPAN)
        else:
            prop, fn = GRADE[key]
            set_effect_property_value(grade, prop, fn(ui))
    elif key == "hue":
        if abs(ui) < 0.5:
            remove_effect(data, "Hue")
            return
        effect_json = find_effect(data, "Hue") or add_effect(data, "Hue", create)
        set_effect_property_value(effect_json, "hue", (ui % 360.0) / 360.0)
    elif key == "sharpen":
        if ui < 0.5:
            remove_effect(data, "Sharpen")
            return
        effect_json = find_effect(data, "Sharpen") or add_effect(data, "Sharpen", create)
        set_effect_property_value(effect_json, "amount", ui / 100.0 * 20.0)
    elif key == "grain":
        if ui < 0.5:
            remove_effect(data, "FilmGrain")
            return
        effect_json = find_effect(data, "FilmGrain") or add_effect(data, "FilmGrain", create)
        set_effect_property_value(effect_json, "amount", ui / 100.0)


# ------------------------------------------------------------------ masks
def read_wheel_color(entry):
    """A wheel's tint as #rrggbb (white when it has none)."""
    keyframes = (entry or {}).get("color_keyframes") or {}
    if not keyframes:
        return "#ffffff"
    return "#%02x%02x%02x" % tuple(int(max(0, min(255, effect_value(keyframes, c, 255.0)))) for c in ("red", "green", "blue"))


def mask_size(data):
    reader = data.get("reader") or {}
    width, height = reader.get("width") or 1920, reader.get("height") or 1080
    return int(width), int(height)


def attach_mask(data, effect_json):
    """Give an adjustment effect the clip's mask (when the mask limits the adjustments)."""
    params = data.get("color_mask")
    if not params or params.get("mode") != "adjust" or effect_json.get("class_name") not in MASKED_EFFECTS:
        return
    width, height = mask_size(data)
    effect_json["mask_reader"] = shape_masks.reader_json(shape_masks.mask_path(params, width, height))
    effect_json["mask_invert"] = bool(params.get("invert"))


def set_mask(data, params, create, preview=False):
    """Put a mask on the clip, or take it off when `params` is None. In "adjust" mode every adjustment effect is
    limited to the shape; in "cutout" mode a Mask effect makes the clip visible only inside it."""
    effects = [e for e in data.get("effects") or [] if not (isinstance(e, dict) and e.get("ui-menu") in ("color-mask", "mask-preview"))]
    data["effects"] = effects
    for effect_json in effects:
        if isinstance(effect_json, dict) and effect_json.get("class_name") in MASKED_EFFECTS:
            effect_json["mask_reader"] = {}
            effect_json["mask_invert"] = False
    if not params or params.get("shape") in (None, "none"):
        data["color_mask"] = {}    # (a removed key would be kept when the project merges the clip back in)
        return
    data["color_mask"] = dict(params)
    width, height = mask_size(data)
    reader = shape_masks.reader_json(shape_masks.mask_path(params, width, height))
    shown_reader = shape_masks.reader_json(shape_masks.mask_path(params, width, height, negative=not params.get("invert")))
    if params.get("mode") == "cutout":
        mask = create("Mask")
        mask["ui-menu"] = "color-mask"
        mask["mask_reader"] = reader
        mask["mask_invert"] = not params.get("invert")
        effects.append(mask)
    else:
        for effect_json in effects:
            if isinstance(effect_json, dict) and effect_json.get("class_name") in MASKED_EFFECTS:
                effect_json["mask_reader"] = reader
                effect_json["mask_invert"] = bool(params.get("invert"))
    if preview:
        shown = create("Mask")
        shown["ui-menu"] = "mask-preview"
        shown["mask_reader"] = shown_reader    # the Mask effect shows white where its picture is black
        shown["replace_image"] = True
        shown["mask_invert"] = bool(params.get("invert"))
        effects.append(shown)


# ------------------------------------------------------------------ widgets
class GradientSlider(QtWidgets.QSlider):
    """A slider whose track shows what it does (blue to orange for temperature, a rainbow for hue...)."""
    reset_asked = QtCore.pyqtSignal()

    def __init__(self, colors, neutral, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.colors, self.neutral = colors, neutral
        self.setFixedHeight(24)
        self.setFocusPolicy(Qt.StrongFocus)

    def _x_range(self):
        return 9, self.width() - 9

    def _colour_at(self, ratio):
        """The track's colour at 0..1 along it."""
        stops = self.colors
        if len(stops) == 1:
            return QtGui.QColor(stops[0])
        pos = min(1.0, max(0.0, ratio)) * (len(stops) - 1)
        index = min(len(stops) - 2, int(pos))
        a, b = QtGui.QColor(stops[index]), QtGui.QColor(stops[index + 1])
        t = pos - index
        return QtGui.QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * t, a.greenF() + (b.greenF() - a.greenF()) * t,
                                     a.blueF() + (b.blueF() - a.blueF()) * t)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        left, right = self._x_range()
        centre_y = self.height() / 2.0
        groove = QtCore.QRectF(left, centre_y - 4, right - left, 8)
        gradient = QtGui.QLinearGradient(left, 0, right, 0)
        for index, colour in enumerate(self.colors):
            gradient.setColorAt(index / float(max(1, len(self.colors) - 1)), QtGui.QColor(colour))
        painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 110), 1))
        painter.setBrush(gradient)
        painter.drawRoundedRect(groove, 4, 4)
        span = float(self.maximum() - self.minimum()) or 1.0
        mid = left + (self.neutral - self.minimum()) / span * (right - left)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QtGui.QColor(255, 255, 255, 170))
        painter.drawRect(QtCore.QRectF(mid - 1, centre_y - 7, 2, 14))
        ratio = (self.value() - self.minimum()) / span
        x = left + ratio * (right - left)
        painter.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2.5 if self.isSliderDown() else 2.0))
        painter.setBrush(self._colour_at(ratio))
        painter.drawEllipse(QtCore.QPointF(x, centre_y), 8.0, 8.0)
        painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 140), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QtCore.QPointF(x, centre_y), 9.2, 9.2)

    def _value_at(self, x):
        left, right = self._x_range()
        ratio = min(1.0, max(0.0, (x - left) / float(max(1, right - left))))
        return int(round(self.minimum() + ratio * (self.maximum() - self.minimum())))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self.setValue(self._value_at(event.x()))
            event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.setValue(self._value_at(event.x()))
            event.accept()

    def mouseReleaseEvent(self, event):
        if self.isSliderDown():
            self.setSliderDown(False)
            event.accept()

    def mouseDoubleClickEvent(self, event):
        self.reset_asked.emit()
        event.accept()

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class ParamRow(QtWidgets.QWidget):
    """Label and value on one line, the slider under it. Double-click the slider or the label to reset."""
    moved = QtCore.pyqtSignal(str, float)
    pressed = QtCore.pyqtSignal()
    released = QtCore.pyqtSignal()

    def __init__(self, key, label, low, high, neutral, colors, tip="", parent=None):
        super().__init__(parent)
        self.key, self.neutral = key, neutral
        self._filling = False
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 2, 0, 2)
        column.setSpacing(0)
        top = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel(label)
        self.spin = QtWidgets.QSpinBox()
        self.spin.setRange(low, high)
        self.spin.setValue(neutral)
        self.spin.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
        self.spin.setAlignment(Qt.AlignRight)
        self.spin.setFixedWidth(52)
        self.spin.setFrame(False)
        top.addWidget(self.title, 1)
        top.addWidget(self.spin)
        column.addLayout(top)
        self.slider = GradientSlider(colors, neutral)
        self.slider.setRange(low, high)
        self.slider.setValue(neutral)
        column.addWidget(self.slider)
        self.setToolTip(tip + ("\n" if tip else "") + "Double-click to reset")
        self.slider.valueChanged.connect(self._slider_moved)
        self.slider.sliderPressed.connect(self.pressed)
        self.slider.sliderReleased.connect(self.released)
        self.slider.reset_asked.connect(self.reset)
        self.spin.valueChanged.connect(self._spin_changed)
        self.title.mouseDoubleClickEvent = lambda _event: self.reset()

    def _tint_value(self, value):
        """Show the number in the colour it gives (orange when warm, blue when cool...) once it moves off neutral."""
        if abs(value - self.neutral) < 0.5:
            self.spin.setStyleSheet("")
            self.title.setStyleSheet("")
            return
        span = float(self.slider.maximum() - self.slider.minimum()) or 1.0
        colour = self.slider._colour_at((value - self.slider.minimum()) / span)
        if colour.lightnessF() < 0.45:    # keep dark ends readable on a dark panel
            colour = colour.lighter(170)
        self.spin.setStyleSheet("color: %s; font-weight: bold;" % colour.name())
        self.title.setStyleSheet("font-weight: bold;")

    def _slider_moved(self, value):
        self.spin.blockSignals(True)
        self.spin.setValue(value)
        self.spin.blockSignals(False)
        self._tint_value(value)
        if not self._filling:
            self.moved.emit(self.key, float(value))

    def _spin_changed(self, value):
        self.slider.setValue(value)

    def reset(self):
        self.slider.setValue(self.neutral)

    def show_value(self, value):
        """Fill from the clip without sending a change."""
        self._filling = True
        try:
            self.slider.setValue(int(round(value)))
            self.spin.blockSignals(True)
            self.spin.setValue(int(round(value)))
            self.spin.blockSignals(False)
            self._tint_value(int(round(value)))
        finally:
            self._filling = False


class CurveEditor(QtWidgets.QWidget):
    """Drag points on a curve: click to add one, right-click a point to remove it."""
    changed = QtCore.pyqtSignal(str, list)    # curve key, points
    finished = QtCore.pyqtSignal()
    began = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(220, 220)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.key = "curve_all"
        self.curves = {key: [(0.0, 0.0), (1.0, 1.0)] for key, _n, _c in CURVE_KEYS}
        self._drag = None

    def set_curves(self, curves):
        self.curves = {key: list(curves.get(key) or [(0.0, 0.0), (1.0, 1.0)]) for key, _n, _c in CURVE_KEYS}
        self.update()

    def set_key(self, key):
        self.key = key
        self.update()

    def _box(self):
        side = min(self.width(), self.height()) - 16
        return QtCore.QRectF((self.width() - side) / 2.0, (self.height() - side) / 2.0, side, side)

    def _to_widget(self, point):
        box = self._box()
        return QtCore.QPointF(box.left() + point[0] * box.width(), box.bottom() - point[1] * box.height())

    def _to_curve(self, pos):
        box = self._box()
        return (min(1.0, max(0.0, (pos.x() - box.left()) / box.width())),
                min(1.0, max(0.0, (box.bottom() - pos.y()) / box.height())))

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        box = self._box()
        painter.fillRect(box, QtGui.QColor(30, 32, 38))
        painter.setPen(QtGui.QPen(QtGui.QColor(70, 74, 84), 1))
        for step in (1, 2, 3):
            painter.drawLine(QtCore.QPointF(box.left() + box.width() * step / 4, box.top()),
                             QtCore.QPointF(box.left() + box.width() * step / 4, box.bottom()))
            painter.drawLine(QtCore.QPointF(box.left(), box.top() + box.height() * step / 4),
                             QtCore.QPointF(box.right(), box.top() + box.height() * step / 4))
        painter.drawLine(box.bottomLeft(), box.topRight())
        colour = QtGui.QColor(next(c for k, _n, c in CURVE_KEYS if k == self.key))
        points = sorted(self.curves[self.key])
        path = QtGui.QPainterPath(self._to_widget(points[0]))
        for point in points[1:]:
            path.lineTo(self._to_widget(point))
        painter.setPen(QtGui.QPen(colour, 2))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.setBrush(colour)
        painter.setPen(QtGui.QPen(QtGui.QColor(20, 20, 20), 1))
        for point in points:
            painter.drawEllipse(self._to_widget(point), 5, 5)

    def _nearest(self, pos):
        points = self.curves[self.key]
        best = min(range(len(points)), key=lambda i: (self._to_widget(points[i]) - pos).manhattanLength())
        return best if (self._to_widget(points[best]) - pos).manhattanLength() < 16 else None

    def mousePressEvent(self, event):
        points = self.curves[self.key]
        index = self._nearest(event.pos())
        if event.button() == Qt.RightButton:
            if index is not None and 0 < index < len(points) - 1 and points == sorted(points):
                self.began.emit()
                del points[index]
                self.changed.emit(self.key, sorted(points))
                self.finished.emit()
                self.update()
            return
        self.began.emit()
        if index is None:
            points.append(self._to_curve(event.pos()))
            points.sort()
            index = self._nearest(event.pos())
        self._drag = index
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag is None:
            return
        points = self.curves[self.key]
        x, y = self._to_curve(event.pos())
        if self._drag in (0, len(points) - 1):    # the end points only move up and down
            x = points[self._drag][0]
        else:
            x = min(points[self._drag + 1][0] - 0.01, max(points[self._drag - 1][0] + 0.01, x))
        points[self._drag] = (x, y)
        self.changed.emit(self.key, sorted(points))
        self.update()

    def mouseReleaseEvent(self, _event):
        if self._drag is not None:
            self._drag = None
            self.finished.emit()


class WheelControl(QtWidgets.QWidget):
    """A color wheel: the angle of the puck picks the tint, its distance from the middle how strong it is."""
    began = QtCore.pyqtSignal()
    changed = QtCore.pyqtSignal(str, str, float)    # region, tint #rrggbb, strength 0..1
    finished = QtCore.pyqtSignal()

    def __init__(self, region, parent=None):
        super().__init__(parent)
        self.region = region
        self.setFixedSize(132, 132)
        self.color, self.amount = "#ffffff", 0.0
        self._down = False

    def set_value(self, color, amount):
        self.color, self.amount = color, amount
        self.update()

    def _puck(self):
        colour = QtGui.QColor(self.color)
        hue = colour.hueF() if colour.hueF() >= 0 else 0.0
        radius = self.width() / 2.0 - 8
        reach = min(1.0, self.amount / WHEEL_STRENGTH) * radius
        import math
        angle = hue * 2 * math.pi
        return QtCore.QPointF(self.width() / 2.0 + math.cos(angle) * reach, self.height() / 2.0 - math.sin(angle) * reach)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        centre = QtCore.QPointF(self.width() / 2.0, self.height() / 2.0)
        radius = self.width() / 2.0 - 8
        hues = QtGui.QConicalGradient(centre, 0)
        for step in range(7):
            hues.setColorAt(step / 6.0, QtGui.QColor.fromHsvF(step / 6.0 if step < 6 else 0.0, 1.0, 1.0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(hues)
        painter.drawEllipse(centre, radius, radius)
        fade = QtGui.QRadialGradient(centre, radius)
        fade.setColorAt(0, QtGui.QColor(128, 128, 128, 255))
        fade.setColorAt(1, QtGui.QColor(128, 128, 128, 0))
        painter.setBrush(fade)
        painter.drawEllipse(centre, radius, radius)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QtGui.QPen(QtGui.QColor(20, 20, 20), 1.5))
        painter.drawEllipse(centre, radius, radius)
        puck = self._puck()
        painter.setPen(QtGui.QPen(QtGui.QColor("white"), 2))
        painter.setBrush(QtGui.QColor(self.color) if self.amount > 0.001 else QtGui.QColor(128, 128, 128))
        painter.drawEllipse(puck, 6, 6)

    def _set_from(self, pos):
        import math
        centre = QtCore.QPointF(self.width() / 2.0, self.height() / 2.0)
        dx, dy = pos.x() - centre.x(), centre.y() - pos.y()
        radius = self.width() / 2.0 - 8
        distance = min(1.0, math.hypot(dx, dy) / radius)
        hue = (math.degrees(math.atan2(dy, dx)) % 360.0) / 360.0
        self.color = QtGui.QColor.fromHsvF(hue, 1.0, 1.0).name()
        self.amount = distance * WHEEL_STRENGTH
        self.changed.emit(self.region, self.color, self.amount)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._down = True
            self.began.emit()
            self._set_from(event.pos())

    def mouseMoveEvent(self, event):
        if self._down:
            self._set_from(event.pos())

    def mouseReleaseEvent(self, _event):
        if self._down:
            self._down = False
            self.finished.emit()

    def mouseDoubleClickEvent(self, _event):
        self._down = False
        self.began.emit()
        self.color, self.amount = "#ffffff", 0.0
        self.changed.emit(self.region, self.color, self.amount)
        self.finished.emit()
        self.update()


def _scroll(widget):
    area = QtWidgets.QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QtWidgets.QFrame.NoFrame)
    area.setWidget(widget)
    return area


def _group(title):
    box = QtWidgets.QGroupBox(title)
    layout = QtWidgets.QVBoxLayout(box)
    layout.setContentsMargins(10, 22, 10, 8)
    layout.setSpacing(2)
    return box, layout


class ColorPanel(QtWidgets.QWidget):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self._key = None            # which clips the controls were last filled from
        self._originals = None      # clip data from before a drag, for the one undo step
        self._pending = {}
        self._base_image = None
        self._look_buttons = {}
        self._flush = QtCore.QTimer(self)
        self._flush.setSingleShot(True)
        self._flush.setInterval(90)
        self._flush.timeout.connect(lambda: self._write(self._pending, record=False))
        self._watch = QtCore.QTimer(self)
        self._watch.setInterval(500)
        self._watch.timeout.connect(self._follow_selection)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        self.header = QtWidgets.QLabel()
        self.header.setWordWrap(True)
        outer.addWidget(self.header)
        self.tabs = QtWidgets.QTabWidget()
        outer.addWidget(self.tabs, 1)
        self.tabs.addTab(_scroll(self._filters_page()), "Filters")
        self.tabs.addTab(_scroll(self._adjust_page()), "Adjust")
        self.tabs.addTab(_scroll(self._hsl_page()), "HSL")
        self.tabs.addTab(_scroll(self._curves_page()), "Curves")
        self.tabs.addTab(_scroll(self._wheels_page()), "Wheels")
        self.tabs.addTab(_scroll(self._mask_page()), "Mask")
        self.tabs.currentChanged.connect(lambda _i: self._tab_changed())
        row = QtWidgets.QHBoxLayout()
        reset = QtWidgets.QPushButton("Reset all")
        reset.setToolTip("Remove every color adjustment and mask from the selected clips")
        reset.clicked.connect(self.reset_all)
        copy_all = QtWidgets.QPushButton("Use on every clip")
        copy_all.setToolTip("Copy the first selected clip's adjustments and mask to all video clips on the timeline")
        copy_all.clicked.connect(self.copy_to_all)
        advanced = QtWidgets.QPushButton("Scopes...")
        advanced.setToolTip("Opens the full Color Grade editor and the video scopes")
        advanced.clicked.connect(self.open_advanced)
        for button in (reset, copy_all, advanced):
            row.addWidget(button)
        outer.addLayout(row)

    # ---------------------------------------------------------------- pages
    def _filters_page(self):
        page = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        grid_host = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        cards = [("none", "Original")] + [(look, color_looks.LOOKS[look][0]) for look in color_looks.ORDER]
        for number, (look, name) in enumerate(cards):
            button = QtWidgets.QToolButton()
            button.setText(name.replace("&", "&&"))
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            button.setIconSize(QtCore.QSize(72, 40))
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            button.clicked.connect(lambda _=False, l=look: self.apply_look(l))
            grid.addWidget(button, number // 3, number % 3)
            self._look_buttons[look] = button
        column.addWidget(grid_host)
        self.strength = ParamRow("strength", "Intensity", 0, 100, 100, ["#555555", "#ffffff"], "How much of the filter is shown")
        self.strength.moved.connect(self._moved)
        self.strength.pressed.connect(self._begin_drag)
        self.strength.released.connect(self._end_drag)
        column.addWidget(self.strength)
        box, lut = _group("LUT")
        self.lut_label = QtWidgets.QLabel("None")
        self.lut_label.setWordWrap(True)
        buttons = QtWidgets.QHBoxLayout()
        load = QtWidgets.QPushButton("Load LUT...")
        load.clicked.connect(self.load_lut)
        clear = QtWidgets.QPushButton("Remove")
        clear.clicked.connect(lambda: self.set_lut(""))
        buttons.addWidget(load)
        buttons.addWidget(clear)
        self.lut_strength = ParamRow("lut_intensity", "LUT strength", 0, 100, 100, ["#555555", "#ffffff"])
        self.lut_strength.moved.connect(self._moved)
        self.lut_strength.pressed.connect(self._begin_drag)
        self.lut_strength.released.connect(self._end_drag)
        lut.addWidget(self.lut_label)
        lut.addLayout(buttons)
        lut.addWidget(self.lut_strength)
        column.addWidget(box)
        column.addStretch(1)
        return page

    def _adjust_page(self):
        page = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        auto = QtWidgets.QPushButton("Auto adjust")
        auto.setToolTip("Balance contrast, highlights and shadows in one click")
        auto.clicked.connect(lambda: self.apply_look("auto"))
        column.addWidget(auto)
        self.rows = {}
        for title, rows in (("Light", LIGHT), ("Color", COLOR), ("Effects", EFFECTS)):
            box, layout = _group(title)
            if title == "Color":
                self.pick_white_button = QtWidgets.QPushButton("Pick white with eyedropper")
                self.pick_white_button.setCheckable(True)
                self.pick_white_button.setToolTip("Click something in the preview that should be white or grey; "
                                                  "Temperature and Tint are set to make it neutral")
                self.pick_white_button.clicked.connect(self.pick_white)
                layout.addWidget(self.pick_white_button)
            for key, label, low, high, neutral, colors, tip in rows:
                row = ParamRow(key, label, low, high, neutral, colors, tip)
                row.moved.connect(self._moved)
                row.pressed.connect(self._begin_drag)
                row.released.connect(self._end_drag)
                layout.addWidget(row)
                self.rows[key] = row
            column.addWidget(box)
        column.addStretch(1)
        return page

    def _hsl_page(self):
        page = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        chips = QtWidgets.QGridLayout()
        self._hsl_chips = {}
        for number, (key, name, colour) in enumerate(HSL_COLORS):
            chip = QtWidgets.QToolButton()
            chip.setCheckable(True)
            chip.setAutoExclusive(True)
            chip.setToolTip(name)
            chip.setFixedSize(34, 34)
            chip.setStyleSheet("QToolButton { background: %s; border: 2px solid transparent; border-radius: 17px; }"
                               "QToolButton:checked { border: 3px solid white; }" % colour)
            chip.clicked.connect(lambda _=False, k=key: self.choose_hsl(k))
            chips.addWidget(chip, 0, number)
            self._hsl_chips[key] = chip
        self._hsl_chips["red"].setChecked(True)
        self._hsl_color = "red"
        column.addLayout(chips)
        self.hsl_title = QtWidgets.QLabel("Red")
        column.addWidget(self.hsl_title)
        self.hsl_rows = {}
        for what, label in HSL_WHAT:
            row = ParamRow("hsl:red:" + what, label, -100, 100, 0, self._hsl_track(what, "#ff3b30"),
                           {"hue": "Turn this color toward its neighbors", "saturation": "Make this color weaker or stronger",
                            "luminance": "Make this color darker or lighter"}[what])
            row.moved.connect(self._hsl_moved)
            row.pressed.connect(self._begin_drag)
            row.released.connect(self._end_drag)
            column.addWidget(row)
            self.hsl_rows[what] = row
        hint = QtWidgets.QLabel("Pick a color, then change only that color: make the sky bluer, the skin warmer or the grass greener.")
        hint.setWordWrap(True)
        column.addWidget(hint)
        reset = QtWidgets.QPushButton("Reset HSL")
        reset.clicked.connect(self.reset_hsl)
        column.addWidget(reset)
        column.addStretch(1)
        return page

    @staticmethod
    def _hsl_track(what, colour):
        base = QtGui.QColor(colour)
        if what == "hue":
            left = QtGui.QColor.fromHsvF((base.hueF() - 0.08) % 1.0, 1.0, 1.0).name()
            right = QtGui.QColor.fromHsvF((base.hueF() + 0.08) % 1.0, 1.0, 1.0).name()
            return [left, colour, right]
        if what == "saturation":
            return ["#8a8a8a", colour]
        return ["#000000", colour, "#ffffff"]

    def _hsl_moved(self, key, value):
        self._moved(key, value)

    def choose_hsl(self, color):
        self._hsl_color = color
        self._hsl_chips[color].setChecked(True)
        name, colour = next((n, c) for k, n, c in HSL_COLORS if k == color)
        self.hsl_title.setText(name)
        clips = self.targets()
        data = clips[0].data if clips else {}
        for what, row in self.hsl_rows.items():
            row.key = "hsl:%s:%s" % (color, what)
            row.slider.colors = self._hsl_track(what, colour)
            row.slider.update()
            row.show_value(read_ui(data, row.key))

    # ---------------------------------------------------------------- white balance eyedropper
    def _controls_of(self, data):
        """The Color Grade controls a clip has now, as the grade maths wants them."""
        controls = {}
        for key, (prop, convert) in GRADE.items():
            if prop != "mix":
                controls[prop] = convert(read_ui(data, key))
        return controls

    def pick_white(self, checked=True):
        picker = getattr(getattr(self.window, "videoPreview", None), "white_picker", None)
        if picker is None or not self.targets():
            self.pick_white_button.setChecked(False)
            return
        if not checked:
            picker.cancel()
            return
        try:
            picker.picked.disconnect(self._white_picked)
            picker.cancelled.disconnect(self._white_cancelled)
        except TypeError:    # not connected yet
            pass
        picker.picked.connect(self._white_picked)
        picker.cancelled.connect(self._white_cancelled)
        picker.arm()

    def _white_cancelled(self):
        self.pick_white_button.setChecked(False)

    def _white_picked(self, rgb):
        from classes.grade_math import estimate_source, solve_white_balance
        self.pick_white_button.setChecked(False)
        clips = self.targets()
        if not clips:
            return
        shown = estimate_source(rgb, self._controls_of(clips[0].data))
        solved = solve_white_balance(shown)
        if solved is None:
            get_app().window.statusBar.showMessage("That spot is too dark to judge the light. Pick something light grey or white.", 5000)
            return
        temperature, tint, extreme = solved
        self._begin_drag()
        self._pending["temperature"] = int(round(temperature * 100.0))
        self._pending["tint"] = int(round(tint * 100.0))
        self._commit()
        self.refresh()
        if extreme:
            get_app().window.statusBar.showMessage("That spot is strongly colored, so the balance is only approximate. Try something grey or white.", 6000)

    def reset_hsl(self):
        self._edit(lambda data: remove_effect(data, "HslAdjust"))
        self.refresh()

    def _wheels_page(self):
        page = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(page)
        grid.setContentsMargins(0, 4, 0, 0)
        self.wheels, self.wheel_rows = {}, {}
        for number, (region, name) in enumerate(WHEELS):
            cell = QtWidgets.QVBoxLayout()
            title = QtWidgets.QLabel(name)
            title.setAlignment(Qt.AlignHCenter)
            wheel = WheelControl(region)
            wheel.began.connect(self._begin_drag)
            wheel.changed.connect(self._wheel_moved)
            wheel.finished.connect(self._end_drag)
            wheel.setToolTip("Drag to tint the %s. Double-click to reset." % name.lower())
            row = ParamRow("wheel:%s:luma" % region, "Brightness", -100, 100, 0, ["#000000", "#808080", "#ffffff"],
                           "Lighten or darken the %s" % name.lower())
            row.moved.connect(self._moved)
            row.pressed.connect(self._begin_drag)
            row.released.connect(self._end_drag)
            cell.addWidget(title)
            cell.addWidget(wheel, 0, Qt.AlignHCenter)
            cell.addWidget(row)
            grid.addLayout(cell, number // 2, number % 2)
            self.wheels[region], self.wheel_rows[region] = wheel, row
        hint = QtWidgets.QLabel("Add a color cast to the dark, middle or bright parts of the picture, as in a film grade.")
        hint.setWordWrap(True)
        grid.addWidget(hint, 2, 0, 1, 2)
        reset = QtWidgets.QPushButton("Reset wheels")
        reset.clicked.connect(self.reset_wheels)
        grid.addWidget(reset, 3, 0, 1, 2)
        grid.setRowStretch(4, 1)
        return page

    def _wheel_moved(self, region, color, amount):
        for clip in self.targets():
            grade = find_effect(clip.data, COLOR_GRADE_CLASS_NAME) or add_effect(clip.data, COLOR_GRADE_CLASS_NAME, self._create)
            wheels = grade.setdefault("wheels", default_wheels_data())
            luma = effect_value(wheels.get(region) or {}, "luma_keyframes", 0.0)
            wheels[region] = _wheel_entry(color, amount, luma)
            self._pending["wheel"] = 1
            self._send(clip, False, None)

    def reset_wheels(self):
        def change(data):
            grade = find_effect(data, COLOR_GRADE_CLASS_NAME)
            if grade is not None:
                grade["wheels"] = default_wheels_data()
        self._edit(change)
        self.refresh()

    def _curves_page(self):
        page = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        chips = QtWidgets.QHBoxLayout()
        self._curve_chips = {}
        for key, name, colour in CURVE_KEYS:
            chip = QtWidgets.QToolButton()
            chip.setText(name)
            chip.setCheckable(True)
            chip.setAutoExclusive(True)
            chip.setStyleSheet("QToolButton { color: %s; font-weight: bold; padding: 3px 12px; }" % colour)
            chip.clicked.connect(lambda _=False, k=key: self.curve_editor.set_key(k))
            chips.addWidget(chip)
            self._curve_chips[key] = chip
        self._curve_chips["curve_all"].setChecked(True)
        column.addLayout(chips)
        self.curve_editor = CurveEditor()
        self.curve_editor.began.connect(self._begin_drag)
        self.curve_editor.changed.connect(self._curve_moved)
        self.curve_editor.finished.connect(self._end_drag)
        column.addWidget(self.curve_editor, 1)
        hint = QtWidgets.QLabel("Click the line to add a point, drag to bend it, right-click a point to remove it.")
        hint.setWordWrap(True)
        column.addWidget(hint)
        reset = QtWidgets.QPushButton("Reset curves")
        reset.clicked.connect(self.reset_curves)
        column.addWidget(reset)
        return page

    def _mask_page(self):
        page = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        grid = QtWidgets.QGridLayout()
        self._shape_buttons = {}
        for number, (shape, name) in enumerate([("none", "None")] + shape_masks.SHAPES):
            button = QtWidgets.QToolButton()
            button.setText(name)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            button.setIconSize(QtCore.QSize(44, 30))
            if shape != "none":
                icon = shape_masks.mask_image(dict(shape_masks.DEFAULTS, shape=shape, feather=0, width=70, height=70), 44, 30)
                button.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(icon)))
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            button.clicked.connect(lambda _=False, s=shape: self.choose_shape(s))
            grid.addWidget(button, number // 4, number % 4)
            self._shape_buttons[shape] = button
        self._shape_buttons["none"].setChecked(True)
        column.addLayout(grid)
        self.mask_mode = QtWidgets.QComboBox()
        self.mask_mode.addItem("Adjustments only inside the shape", "adjust")
        self.mask_mode.addItem("Show the clip only inside the shape", "cutout")
        self.mask_mode.currentIndexChanged.connect(lambda _i: self._mask_changed())
        column.addWidget(self.mask_mode)
        self.mask_rows = {}
        for key, label, low, high, neutral, tip in (
                ("feather", "Feather", 0, 100, shape_masks.DEFAULTS["feather"], "Soft edge"),
                ("width", "Width", 10, 200, 60, "Width of the shape"),
                ("height", "Height", 10, 200, 60, "Height of the shape"),
                ("rotation", "Rotation", -180, 180, 0, "Turn the shape"),
                ("x", "Position X", -100, 100, 0, "Move left and right"),
                ("y", "Position Y", -100, 100, 0, "Move up and down"),
                ("corner", "Corner", 0, 100, 0, "Round the corners (rectangle)")):
            row = ParamRow("mask:" + key, label, low, high, neutral, ["#3a3d46", "#aab3c5"], tip)
            row.moved.connect(self._moved)
            row.pressed.connect(self._begin_drag)
            row.released.connect(self._end_drag)
            column.addWidget(row)
            self.mask_rows[key] = row
        self.mask_invert = QtWidgets.QCheckBox("Invert (use the outside)")
        self.mask_invert.toggled.connect(lambda _on: self._mask_changed())
        self.mask_preview = QtWidgets.QCheckBox("Show the mask on the video")
        self.mask_preview.setToolTip("Displays the mask in black and white while you place it")
        self.mask_preview.toggled.connect(lambda _on: self._mask_changed())
        column.addWidget(self.mask_invert)
        column.addWidget(self.mask_preview)
        self.mask_note = QtWidgets.QLabel("Pick a shape, then use Adjust, Filters or Curves: they only change the area inside it.")
        self.mask_note.setWordWrap(True)
        column.addWidget(self.mask_note)
        column.addStretch(1)
        return page

    # ---------------------------------------------------------------- clips and selection
    def targets(self):
        timeline = getattr(self.window, "timeline", None)    # the tab is built before the timeline is
        found = []
        for clip_id in (self.window.selected_clips if timeline is not None else []):
            clip = Clip.get(id=clip_id)
            if clip and timeline._clip_has_visual(clip):
                found.append(clip)
        return found

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._watch.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._watch.stop()

    def _follow_selection(self):
        key = tuple(c.id for c in self.targets())
        if key != self._key and self._originals is None:
            self.refresh()

    def _create(self, class_name):
        return self.window.timeline._create_effect_json(class_name)

    def refresh(self):
        """Fill every control from the first selected clip."""
        clips = self.targets()
        self._key = tuple(c.id for c in clips)
        data = clips[0].data if clips else {}
        for key, row in self.rows.items():
            row.show_value(read_ui(data, key))
        self.strength.show_value(read_ui(data, "strength"))
        grade = find_effect(data, COLOR_GRADE_CLASS_NAME)
        self.lut_strength.show_value(effect_value(grade, "lut_intensity", 1.0) * 100.0)
        lut = (grade or {}).get("lut_path") or ""
        self.lut_label.setText(lut.replace("\\", "/").split("/")[-1] if lut else "None")
        self.lut_label.setToolTip(lut)
        look = (grade or {}).get("ui-look") or "none"
        self._look_buttons.get(look, self._look_buttons["none"]).setChecked(True)
        self._fill_curves(grade)
        self._fill_mask(data.get("color_mask"))
        self.choose_hsl(self._hsl_color)
        for region, wheel in self.wheels.items():
            entry = ((grade or {}).get("wheels") or {}).get(region) or {}
            wheel.set_value(read_wheel_color(entry), effect_value(entry, "amount_keyframes", 0.0))
            self.wheel_rows[region].show_value(read_ui(data, "wheel:%s:luma" % region))
        if not clips:
            self.header.setText("Select a video clip or picture on the timeline to color it.")
        elif len(clips) == 1:
            self.header.setText("Coloring: %s" % (clips[0].data.get("title") or "clip"))
        else:
            self.header.setText("Coloring %d clips together (showing the first one's values)." % len(clips))
        self.tabs.setEnabled(bool(clips))
        self._load_base_image(clips[0] if clips else None)
        if self.tabs.currentIndex() == 0:
            self._draw_look_cards()

    def _tab_changed(self):
        if self.tabs.currentIndex() == 0:
            self._draw_look_cards()

    # ---------------------------------------------------------------- filter cards drawn on the footage
    def _load_base_image(self, clip):
        self._base_image = None
        self._base_key = None
        if clip is not None:
            try:
                from classes.thumbnail import GetThumbPath
                path = GetThumbPath(clip.data.get("file_id"), 1)
                image = QtGui.QImage(path) if path else QtGui.QImage()
                if not image.isNull():
                    self._base_image = image.scaled(72, 40, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation).copy(0, 0, 72, 40)
                    self._base_key = clip.data.get("file_id")
            except Exception:    # pylint: disable=broad-except
                self._base_image = None
        if self._base_image is None:
            image = QtGui.QImage(88, 50, QtGui.QImage.Format_RGB32)
            painter = QtGui.QPainter(image)
            sky = QtGui.QLinearGradient(0, 0, 0, 50)
            sky.setColorAt(0, QtGui.QColor("#5b8fd6"))
            sky.setColorAt(0.6, QtGui.QColor("#cfe0f0"))
            painter.fillRect(image.rect(), sky)
            painter.setBrush(QtGui.QColor("#4f8a3c"))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(-20, 30, 110, 60)
            painter.setBrush(QtGui.QColor("#d9a47a"))
            painter.drawEllipse(60, 12, 18, 18)
            painter.end()
            self._base_image = image.scaled(72, 40, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    def _draw_look_cards(self):
        """Draw the filter cards one at a time, so the panel stays responsive while it works."""
        if self._base_image is None:
            return
        key = (self._base_key, self._base_image.cacheKey())
        if getattr(self, "_cards_drawn", None) == key:
            return
        self._cards_drawn = key
        base = self._base_image
        queue = list(self._look_buttons.items())

        def step():
            if getattr(self, "_cards_drawn", None) != key or not queue:
                return
            look, button = queue.pop(0)
            image = base if look == "none" else color_looks.preview(base, look)
            button.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(image)))
            QtCore.QTimer.singleShot(0, step)
        step()

    # ---------------------------------------------------------------- changing clips
    def _begin_drag(self):
        self._originals = {c.id: json.loads(json.dumps(c.data)) for c in self.targets()}

    def _moved(self, key, value):
        self._pending[key] = value
        if self._originals is not None:        # being dragged: show it live, one undo step when let go
            if not self._flush.isActive():
                self._flush.start()
        else:                                  # a click, key press or typed value: one step right away
            self._begin_drag()
            self._commit()

    def _end_drag(self):
        if self._originals is None:
            self._begin_drag()
        self._flush.stop()
        self._commit()

    def _commit(self):
        values, self._pending = dict(self._pending), {}
        originals, self._originals = self._originals or {}, None
        if values:
            self._write(values, record=True, originals=originals)

    def _write(self, values, record, originals=None):
        """Apply slider values (adjustments, filter intensity, LUT strength, mask settings) to the selected clips."""
        mask_values = {k[5:]: v for k, v in values.items() if k.startswith("mask:")}
        for clip in self.targets():
            before = (originals or {}).get(clip.id) or json.loads(json.dumps(clip.data))
            for key, value in values.items():
                if key.startswith("mask:"):
                    continue
                if key == "lut_intensity":
                    grade = find_effect(clip.data, COLOR_GRADE_CLASS_NAME) or add_effect(clip.data, COLOR_GRADE_CLASS_NAME, self._create)
                    set_effect_property_value(grade, "lut_intensity", value / 100.0)
                else:
                    write_ui(clip.data, key, value, self._create)
            if mask_values:
                params = dict(clip.data.get("color_mask") or self._mask_params())
                params.update({k: int(v) for k, v in mask_values.items()})
                set_mask(clip.data, params, self._create, self.mask_preview.isChecked())
            self._send(clip, record, before)

    @staticmethod
    def _send(clip, record, before):
        """Send the clip's changed data to the project. Live changes while dragging are not recorded; the one that
        ends the drag is, as a single undo step that goes back to `before`."""
        updates = get_app().updates
        previous = updates.ignore_history
        updates.ignore_history = True
        try:
            get_app().window.timeline.update_clip_data(clip.data, only_basic_props=False, ignore_reader=True)
        finally:
            updates.ignore_history = previous
        if record:
            updates.redoHistory.clear()
            updates.apply_last_action_to_history(before)

    def _edit(self, change):
        """Run change(clip.data) on every selected clip as one undo step each."""
        for clip in self.targets():
            before = json.loads(json.dumps(clip.data))
            change(clip.data)
            self._send(clip, True, before)

    # ---------------------------------------------------------------- filters
    def apply_look(self, look):
        def change(data):
            existing = find_effect(data, COLOR_GRADE_CLASS_NAME)
            if look == "none":
                if existing is not None:
                    data["effects"] = [e for e in data["effects"] if e is not existing]
                return
            base = existing or self._create(COLOR_GRADE_CLASS_NAME)
            built = color_looks.build(base, look)
            built["ui-look"] = look
            if existing is not None:
                data["effects"][data["effects"].index(existing)] = built
            else:
                data.setdefault("effects", []).append(built)
            attach_mask(data, built)
        self._edit(change)
        self.refresh()

    def load_lut(self):
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self, "Choose a LUT", "", "LUT files (*.cube *.3dl);;All files (*)")
        if path:
            self.set_lut(path)

    def set_lut(self, path):
        def change(data):
            grade = find_effect(data, COLOR_GRADE_CLASS_NAME) or add_effect(data, COLOR_GRADE_CLASS_NAME, self._create)
            grade["lut_path"] = path
        self._edit(change)
        self.refresh()

    # ---------------------------------------------------------------- curves
    def _fill_curves(self, grade):
        curves = {}
        for key, _name, _colour in CURVE_KEYS:
            nodes = ((grade or {}).get(key) or {}).get("nodes") or []
            curves[key] = [(effect_value(n, "x", 0.0), effect_value(n, "y", 0.0)) for n in nodes] or None
        self.curve_editor.set_curves(curves)

    def _curve_moved(self, key, points):
        for clip in self.targets():
            grade = find_effect(clip.data, COLOR_GRADE_CLASS_NAME) or add_effect(clip.data, COLOR_GRADE_CLASS_NAME, self._create)
            _set_curve(grade, key, [{"x": x, "y": y} for x, y in points])
            self._pending["curve"] = 1
            self._send(clip, False, None)

    def reset_curves(self):
        def change(data):
            grade = find_effect(data, COLOR_GRADE_CLASS_NAME)
            if grade is not None:
                for key, _n, _c in CURVE_KEYS:
                    grade[key] = default_curve_data()
        self._edit(change)
        self.refresh()

    # ---------------------------------------------------------------- masks
    def _mask_params(self):
        params = {key: row.slider.value() for key, row in self.mask_rows.items()}
        params["shape"] = next((s for s, b in self._shape_buttons.items() if b.isChecked()), "none")
        params["invert"] = self.mask_invert.isChecked()
        params["mode"] = self.mask_mode.currentData()
        return params

    def _fill_mask(self, params):
        params = params or {}
        self._filling_mask = True
        try:
            self._shape_buttons.get(params.get("shape", "none"), self._shape_buttons["none"]).setChecked(True)
            for key, row in self.mask_rows.items():
                row.show_value(params.get(key, shape_masks.DEFAULTS[key]))
            self.mask_invert.setChecked(bool(params.get("invert")))
            self.mask_mode.setCurrentIndex(max(0, self.mask_mode.findData(params.get("mode", "adjust"))))
        finally:
            self._filling_mask = False

    def choose_shape(self, shape):
        self._shape_buttons[shape].setChecked(True)
        self._mask_changed()

    def _mask_changed(self):
        if getattr(self, "_filling_mask", False):
            return
        params = self._mask_params()

        def change(data):
            set_mask(data, None if params["shape"] == "none" else params, self._create, self.mask_preview.isChecked())
            for effect_json in data.get("effects") or []:
                if isinstance(effect_json, dict) and effect_json.get("class_name") in MASKED_EFFECTS and params["shape"] != "none":
                    attach_mask(data, effect_json)
        self._edit(change)

    # ---------------------------------------------------------------- whole clips
    def reset_all(self):
        def change(data):
            data["effects"] = [e for e in data.get("effects") or [] if not (
                isinstance(e, dict) and (e.get("class_name") in MASKED_EFFECTS or e.get("ui-menu") in ("color-mask", "mask-preview")))]
            data["color_mask"] = {}
        self._edit(change)
        self.refresh()

    def copy_to_all(self):
        clips = self.targets()
        if not clips:
            return
        source = clips[0].data
        keep = [e for e in source.get("effects") or [] if isinstance(e, dict) and (
            e.get("class_name") in MASKED_EFFECTS or e.get("ui-menu") in ("color-mask", "mask-preview"))]
        if not keep and not source.get("color_mask"):
            self.header.setText("The selected clip has no color changes yet.")
            return
        timeline = self.window.timeline
        for clip in Clip.filter():
            if clip.id == clips[0].id or not timeline._clip_has_visual(clip):
                continue
            before = json.loads(json.dumps(clip.data))
            effects = [e for e in clip.data.get("effects") or [] if not (isinstance(e, dict) and (
                e.get("class_name") in MASKED_EFFECTS or e.get("ui-menu") in ("color-mask", "mask-preview")))]
            for effect_json in keep:
                copy = json.loads(json.dumps(effect_json))
                copy["id"] = get_app().project.generate_id()
                effects.append(copy)
            clip.data["effects"] = effects
            if source.get("color_mask"):
                clip.data["color_mask"] = dict(source["color_mask"])
            else:
                clip.data["color_mask"] = {}
            self._send(clip, True, before)

    def open_advanced(self):
        ids = [c.id for c in self.targets()]
        if ids:
            self.window.timeline.Adjust_Colors_Triggered(ids)
