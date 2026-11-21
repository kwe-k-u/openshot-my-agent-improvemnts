# @file
# @brief Compact, grouped property inspector (value boxes with line-and-ball sliders)
#
# The inspector sits above the classic property table inside the Properties dock.
# It reads the same PropertiesModel rows and writes through the same
# transaction + value_updated calls the table uses, so undo/redo, keyframes and
# live preview behave exactly as before.  Property types it does not render
# (colors, fonts, color grading, text, ...) stay visible in the classic table.

import math

from qt_api import Qt, QRectF, QRect, QPointF, QTimer, QLocale, pyqtSignal
from qt_api import QColor, QPen, QBrush, QPainter, QPalette, QPolygonF, QFontMetrics, QCursor, QPainterPath
from qt_api import (
    QWidget, QScrollArea, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QComboBox,
    QToolButton, QLineEdit, QFrame, QSizePolicy, QPushButton,
)
import copy
import json

from classes.app import get_app
from classes.logger import log
from classes.query import Clip, Effect
from classes import shape_mask_ops as mask_ops


# ---------------------------------------------------------------------------
# Field specifications.  Values shown to the user are "display units"
# (model value * factor); the model keeps its native units.
# ---------------------------------------------------------------------------
def _spec(factor=1.0, unit="", lo=0.0, hi=1.0, soft=None, step=1.0, decimals=0, default=None, integer=False, soft_lo=None):
    return {
        "factor": factor, "unit": unit, "min": lo, "max": hi,
        "soft": hi if soft is None else soft, "smin": lo if soft_lo is None else soft_lo, "step": step,
        "decimals": decimals, "default": None if default is None else default * factor, "integer": integer,
    }


SPECS = {
    "scale_x": _spec(100, "%", 0, 1000, 400, 1, 0, 1.0),
    "scale_y": _spec(100, "%", 0, 1000, 400, 1, 0, 1.0),
    "location_x": _spec(100, "%", -500, 500, 100, 0.1, 1, 0.0, False, -100),
    "location_y": _spec(100, "%", -500, 500, 100, 0.1, 1, 0.0, False, -100),
    "rotation": _spec(1, "°", -360, 360, 360, 0.5, 1, 0.0),
    "shear_x": _spec(100, "%", -200, 200, 100, 1, 0, 0.0, False, -100),
    "shear_y": _spec(100, "%", -200, 200, 100, 1, 0, 0.0, False, -100),
    "origin_x": _spec(100, "%", -100, 200, 100, 1, 0, 0.5, False, 0),
    "origin_y": _spec(100, "%", -100, 200, 100, 1, 0, 0.5, False, 0),
    "alpha": _spec(100, "%", 0, 100, 100, 1, 0, 1.0),
    "corner_radius": _spec(100, "%", 0, 50, 50, 0.5, 1, 0.0),
    "margin": _spec(100, "%", 0, 50, 50, 0.5, 1, 0.0),
    "volume": _spec(100, "%", 0, 400, 100, 1, 0, 1.0),
    "channel_filter": _spec(1, "", -1, 10, 10, 1, 0, -1, True, -1),
    "channel_mapping": _spec(1, "", -1, 10, 10, 1, 0, -1, True, -1),
    "position": _spec(1, " s", 0, 99999, 60, 0.01, 2, None),
    "start": _spec(1, " s", 0, 99999, 60, 0.01, 2, None),
    "end": _spec(1, " s", 0, 99999, 60, 0.01, 2, None),
    # Duration is not stored: it is End - Start, and typing one moves End
    "clip_duration": _spec(1, " s", 0, 99999, 60, 0.01, 2, None),
    # Crop / margin style effect edges are stored as 0..1 fractions
    "left": _spec(100, "%", 0, 100, 100, 0.5, 1, 0.0),
    "right": _spec(100, "%", 0, 100, 100, 0.5, 1, 0.0),
    "top": _spec(100, "%", 0, 100, 100, 0.5, 1, 0.0),
    "bottom": _spec(100, "%", 0, 100, 100, 0.5, 1, 0.0),
}


# Layout: (title, [row, ...]).  Row kinds:
#   ("pair", label, [(key, prefix), (key, prefix)], link)   two value boxes
#   ("one", label, key)                                      one wide value box
#   ("combo", [key, key])                                    dropdown cells
CLIP_LAYOUT = [
    ("Transform", [
        ("pair", "Scale", [("scale_x", "X"), ("scale_y", "Y")], True),
        ("pair", "Position", [("location_x", "X"), ("location_y", "Y")], False),
        ("one", "Rotation", "rotation"),
        ("pair", "Shear", [("shear_x", "X"), ("shear_y", "Y")], False),
        ("pair", "Origin", [("origin_x", "X"), ("origin_y", "Y")], False),
    ]),
    ("Layout", [
        ("combo", ["gravity", "scale"]),
        ("combo", ["composite", "display"]),
    ]),
    ("Appearance", [
        ("one", "Opacity", "alpha"),
        ("pair", "", [("corner_radius", "Corner radius"), ("margin", "Margin")], False),
    ]),
    ("Audio & Video", [
        ("combo", ["has_video", "has_audio"]),
        ("one", "Volume", "volume"),
        ("combo", ["mixing"]),
        ("pair", "", [("channel_filter", "Filter"), ("channel_mapping", "Mapping")], False),
        ("combo", ["waveform", "waveform_mode"]),
    ]),
    ("Timing", [
        ("pair", "", [("position", "Position"), ("start", "Start")], False),
        ("pair", "", [("end", "End"), ("clip_duration", "Duration")], False),
    ]),
]

# Rows the inspector never takes over (they keep their classic behaviour)
SKIP_KEYS = {"id", "layer", "parentObjectId", "parent_effect_id", "class_name", "type", "order", "duration"}

# The engine calls the scale dropdown just "Scale", which reads like Scale X / Y
CAPTION_OVERRIDES = {"scale": "Scale mode", "display": "Frame number", "mixing": "Volume mixing"}

# Clearer names for some engine choices (the value stays the same). The engine's "Crop" fills the frame.
CHOICE_NAMES = {"scale": {"Crop": "Fill (crop the edges)", "Best Fit": "Fit (whole picture)",
                          "Stretch": "Stretch", "None": "Original size"}}


def _named_choices(key, choices):
    names = CHOICE_NAMES.get(key)
    if not names:
        return choices
    out = []
    for choice in choices or []:
        choice = dict(choice)
        choice["name"] = names.get(choice.get("name"), choice.get("name"))
        out.append(choice)
    return out

_SECTION_OPEN = {"Transform": True, "Layout": True, "Appearance": True,
                 "Audio & Video": True, "Timing": False, "Settings": True, "Effects": True, "Mask": True}


def _tr(text):
    try:
        return get_app()._tr(text)
    except Exception:
        return text


# ---------------------------------------------------------------------------
# Colors
# ---------------------------------------------------------------------------
_COLOR_CACHE = {"theme": object(), "colors": None}


def _colors(widget):
    app = get_app()
    manager = getattr(app, "theme_manager", None)
    theme = manager.get_current_theme() if manager else None
    cache_key = (id(theme), widget.palette().color(QPalette.Window).rgb())
    if _COLOR_CACHE["theme"] == cache_key and _COLOR_CACHE["colors"]:
        return _COLOR_CACHE["colors"]
    pal = widget.palette()
    accent = QColor("#0078FF")
    field_bg = pal.color(QPalette.Base)
    if theme:
        fg = theme.get_color(".property_value", "foreground-color")
        bg = theme.get_color(".property_value", "background-color")
        if fg is not None and fg.isValid():
            accent = fg
        if bg is not None and bg.isValid():
            field_bg = bg
    text = pal.color(QPalette.Text)
    muted = QColor(text)
    muted.setAlpha(150)
    border = QColor(text)
    border.setAlpha(55)
    line = QColor(text)
    line.setAlpha(70)
    colors = {
        "accent": accent, "bg": field_bg, "text": text, "muted": muted,
        "border": border, "line": line, "key": QColor("#FABE0A"),
        "window": pal.color(QPalette.Window),
    }
    _COLOR_CACHE["theme"] = cache_key
    _COLOR_CACHE["colors"] = colors
    return colors


# ---------------------------------------------------------------------------
# Value box with line-and-ball slider
# ---------------------------------------------------------------------------
class _Editor(QLineEdit):
    cancelled = pyqtSignal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(event)


class ScrubField(QWidget):
    """Value box: drag the ball (or click the line) for a direct value, drag the box to
    nudge it past the line's end, click the number to type, diamond toggles a keyframe."""

    dragStarted = pyqtSignal()
    valueChanged = pyqtSignal(float)      # live, display units
    dragFinished = pyqtSignal()
    valueCommitted = pyqtSignal(float)    # typed or nudged, display units
    keyframeClicked = pyqtSignal()
    resetRequested = pyqtSignal()

    LINE_H = 26
    TRK_H = 12

    def __init__(self, prefix, spec, parent=None):
        super().__init__(parent)
        self.prefix = prefix
        self.spec = spec
        self.value = spec["default"] if spec["default"] is not None else 0.0
        self.key_state = "none"
        self.readonly = False
        self.dragging = False
        self._mode = None
        self._moved = False
        self._x0 = 0
        self._v0 = 0.0
        self._editor = None
        self._edit_cancelled = False
        self.setFixedHeight(self.LINE_H + self.TRK_H + 2)
        self.setMinimumWidth(92)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)

    # --- geometry -----------------------------------------------------
    def _diamond_rect(self):
        return QRectF(self.width() - 24, 0, 22, self.LINE_H)

    def _track_rect(self):
        return QRectF(10, self.LINE_H, max(10, self.width() - 20), self.TRK_H)

    def _frac(self, v):
        lo, soft = self.spec["smin"], self.spec["soft"]
        span = soft - lo
        if span <= 0:
            return 0.0
        return max(0.0, min(1.0, (v - lo) / span))

    def _prefix_width(self):
        fm = QFontMetrics(self.font())
        return fm.horizontalAdvance(self.prefix) + 14 if self.prefix else 8

    def text_for(self, v=None):
        v = self.value if v is None else v
        d = self.spec["decimals"]
        return ("%.*f" % (d, v))

    # --- state --------------------------------------------------------
    def set_value(self, v):
        if self.dragging or self._editor is not None:
            return
        if v != self.value:
            self.value = v
            self.update()

    def set_key_state(self, state):
        if state != self.key_state:
            self.key_state = state
            self.update()

    def set_readonly(self, readonly):
        if readonly != self.readonly:
            self.readonly = readonly
            self.update()

    def _quant(self, v):
        step = self.spec["step"]
        v = round(v / step) * step
        return round(v, 4)

    def _clamp(self, v):
        return max(self.spec["min"], min(self.spec["max"], v))

    def _set_live(self, v):
        v = self._clamp(self._quant(v))
        if self.spec["integer"]:
            v = float(round(v))
        if v != self.value:
            self.value = v
            self.update()
            self.valueChanged.emit(v)

    def _begin(self):
        if not self.dragging:
            self.dragging = True
            self.dragStarted.emit()

    def _end(self):
        if self.dragging:
            self.dragging = False
            self.update()
            self.dragFinished.emit()

    # --- painting -----------------------------------------------------
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = _colors(self)
        w = self.width()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        changed = (self.spec["default"] is not None
                   and abs(self.value - self.spec["default"]) > 1e-9)
        over = self.value > self.spec["soft"] or self.value < self.spec["smin"]

        p.setPen(QPen(c["accent"] if self.hasFocus() else c["border"], 1))
        p.setBrush(QBrush(c["bg"]))
        p.drawRoundedRect(rect, 6, 6)

        small = self.font()
        small.setPointSizeF(max(7.0, small.pointSizeF() * 0.9))
        p.setFont(small)
        value_font = self.font()
        value_font.setBold(True)
        value_text = self.text_for() + self.spec["unit"]
        value_w = QFontMetrics(value_font).horizontalAdvance(value_text)
        avail = max(16, w - 27 - value_w - 18)
        p.setPen(c["accent"] if changed else c["muted"])
        shown = QFontMetrics(small).elidedText(self.prefix, Qt.ElideRight, int(avail))
        p.drawText(QRectF(8, 0, avail + 6, self.LINE_H), Qt.AlignVCenter | Qt.AlignLeft, shown)

        p.setFont(value_font)
        p.setPen(c["muted"] if self.readonly else c["text"])
        p.drawText(QRectF(0, 0, w - 27, self.LINE_H), Qt.AlignVCenter | Qt.AlignRight, value_text)

        if not self.readonly:
            self._paint_diamond(p, c)
            self._paint_track(p, c, over)
        p.end()

    def _paint_diamond(self, p, c):
        r = self._diamond_rect()
        cx, cy, s = r.center().x(), r.center().y(), 5.0
        poly = QPolygonF([QPointF(cx, cy - s), QPointF(cx + s, cy), QPointF(cx, cy + s), QPointF(cx - s, cy)])
        if self.key_state == "none":
            color = QColor(c["muted"])
            color.setAlpha(110)
            p.setPen(QPen(color, 1.2))
            p.setBrush(Qt.NoBrush)
        elif self.key_state == "anim":
            p.setPen(QPen(c["key"], 1.4))
            p.setBrush(Qt.NoBrush)
        else:
            p.setPen(QPen(c["key"], 1.4))
            p.setBrush(QBrush(c["key"]))
        p.drawPolygon(poly)

    def _paint_track(self, p, c, over):
        tr = self._track_rect()
        y = tr.center().y()
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(c["line"]))
        p.drawRoundedRect(QRectF(tr.left(), y - 1, tr.width(), 2), 1, 1)
        fill = c["key"] if over else c["accent"]
        lo = self.spec["smin"]
        zero = self._frac(0.0) if lo < 0 else 0.0
        pos = self._frac(self.value)
        if lo < 0:
            p.setBrush(QBrush(c["muted"]))
            p.drawRect(QRectF(tr.left() + tr.width() * zero - 0.5, y - 4, 1, 8))
        a, b = sorted((zero, pos))
        p.setBrush(QBrush(fill))
        p.drawRoundedRect(QRectF(tr.left() + tr.width() * a, y - 1, tr.width() * (b - a), 2), 1, 1)
        bx = tr.left() + tr.width() * pos
        p.setPen(QPen(fill, 2))
        p.setBrush(QBrush(fill if self.dragging else c["bg"]))
        p.drawEllipse(QPointF(bx, y), 4.5, 4.5)

    # --- mouse --------------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or self.readonly:
            return
        self._close_editor(commit=True)
        pos = event.pos()
        self.setFocus(Qt.MouseFocusReason)
        if self._diamond_rect().contains(QPointF(pos)):
            self._mode = "key"
        elif pos.y() >= self.LINE_H - 3:
            self._mode = "abs"
            self._begin()
            self._set_from_x(pos.x())
        else:
            self._mode = "rel"
            self._x0 = pos.x()
            self._v0 = self.value
            self._moved = False

    def _set_from_x(self, x):
        tr = self._track_rect()
        frac = max(0.0, min(1.0, (x - tr.left()) / tr.width()))
        lo, soft = self.spec["smin"], self.spec["soft"]
        self._set_live(lo + frac * (soft - lo))

    def mouseMoveEvent(self, event):
        pos = event.pos()
        if self._mode == "abs":
            self._set_from_x(pos.x())
            return
        if self._mode == "rel":
            dx = pos.x() - self._x0
            if not self._moved:
                if abs(dx) < 4:
                    return
                self._moved = True
                self._begin()
            lo, soft = self.spec["smin"], self.spec["soft"]
            sens = (soft - lo) / 260.0
            if event.modifiers() & Qt.ShiftModifier:
                sens *= 0.1
            self._set_live(self._v0 + dx * sens)
            return
        if self.readonly:
            self.unsetCursor()
        elif self._diamond_rect().contains(QPointF(pos)) or pos.y() >= self.LINE_H - 3:
            self.setCursor(QCursor(Qt.PointingHandCursor))
        else:
            self.setCursor(QCursor(Qt.SizeHorCursor))

    def mouseReleaseEvent(self, event):
        mode, self._mode = self._mode, None
        if mode == "key":
            if self._diamond_rect().contains(QPointF(event.pos())):
                self.keyframeClicked.emit()
        elif mode == "abs" or (mode == "rel" and self._moved):
            self._end()
        elif mode == "rel":
            self._start_edit()

    def mouseDoubleClickEvent(self, event):
        if not self.readonly and event.pos().x() < self._prefix_width() and event.pos().y() < self.LINE_H:
            self._close_editor(commit=False)
            self.resetRequested.emit()

    def wheelEvent(self, event):
        event.ignore()  # let the panel scroll

    def leaveEvent(self, event):
        self.unsetCursor()
        super().leaveEvent(event)

    # --- keyboard -----------------------------------------------------
    def keyPressEvent(self, event):
        if self.readonly:
            return super().keyPressEvent(event)
        key = event.key()
        if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Right, Qt.Key_Left):
            direction = 1 if key in (Qt.Key_Up, Qt.Key_Right) else -1
            step = self.spec["step"] * (10 if event.modifiers() & Qt.ShiftModifier else 1)
            v = self._clamp(self._quant(self.value + direction * step))
            if v != self.value:
                self.value = v
                self.update()
                self.valueCommitted.emit(v)
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self._start_edit()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    # --- typed edit ---------------------------------------------------
    def _start_edit(self):
        if self._editor is not None or self.readonly:
            return
        ed = _Editor(self)
        left = self._prefix_width()
        ed.setGeometry(QRect(left, 2, max(30, self.width() - left - 28), self.LINE_H - 4))
        ed.setAlignment(Qt.AlignRight)
        ed.setText(self.text_for())
        ed.setFrame(False)
        ed.editingFinished.connect(self._editor_finished)
        ed.cancelled.connect(self._editor_cancelled)
        self._editor = ed
        self._edit_cancelled = False
        ed.show()
        ed.setFocus(Qt.MouseFocusReason)
        ed.selectAll()

    def _editor_cancelled(self):
        self._edit_cancelled = True
        self._close_editor(commit=False)

    def _editor_finished(self):
        self._close_editor(commit=True)

    def _close_editor(self, commit):
        ed = self._editor
        if ed is None:
            return
        self._editor = None
        text = ed.text()
        ed.hide()
        ed.deleteLater()
        self.setFocus(Qt.OtherFocusReason)
        if not commit or self._edit_cancelled:
            self.update()
            return
        value, ok = QLocale().toDouble(text.strip().rstrip("%").strip())
        if not ok:
            try:
                value = float(text.strip().rstrip("%").replace(",", "."))
                ok = True
            except ValueError:
                ok = False
        if ok:
            v = self._clamp(self._quant(value))
            if self.spec["integer"]:
                v = float(round(v))
            self.value = v
            self.update()
            self.valueCommitted.emit(v)
        else:
            self.update()


class LinkButton(QToolButton):
    """Chain toggle drawn by hand (no icon font needed)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(22, 22)
        self.setCursor(QCursor(Qt.PointingHandCursor))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = _colors(self)
        color = c["accent"] if self.isChecked() else c["muted"]
        p.setPen(QPen(color, 1.8))
        p.setBrush(Qt.NoBrush)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        p.drawRoundedRect(QRectF(cx - 8, cy - 3.5, 9, 7), 3.5, 3.5)
        p.drawRoundedRect(QRectF(cx - 1, cy - 3.5, 9, 7), 3.5, 3.5)
        p.end()


# ---------------------------------------------------------------------------
# Dropdown cell (with an optional 3x3 gravity grid)
# ---------------------------------------------------------------------------
class _NoWheelCombo(QComboBox):
    def wheelEvent(self, event):
        event.ignore()


class GravityGrid(QWidget):
    picked = pyqtSignal(int)  # index into the choice list

    def __init__(self, parent=None):
        super().__init__(parent)
        self.index = 4
        self.setFixedSize(30, 30)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip(_tr("Gravity"))

    def set_index(self, index):
        if index != self.index:
            self.index = index
            self.update()

    def _cell(self, i):
        col, row = i % 3, i // 3
        return QRectF(4 + col * 8, 4 + row * 8, 6, 6)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = _colors(self)
        p.setPen(QPen(c["border"], 1))
        p.setBrush(QBrush(c["bg"]))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
        p.setPen(Qt.NoPen)
        for i in range(9):
            p.setBrush(QBrush(c["accent"] if i == self.index else c["line"]))
            p.drawRoundedRect(self._cell(i), 1.5, 1.5)
        p.end()

    def mousePressEvent(self, event):
        for i in range(9):
            if self._cell(i).adjusted(-1, -1, 1, 1).contains(QPointF(event.pos())):
                self.picked.emit(i)
                return


class ChoiceCell(QWidget):
    activatedValue = pyqtSignal(object)

    def __init__(self, caption, choices, gravity=False, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        cap = QLabel(caption)
        cap.setStyleSheet("font-size: 11px;")
        cap.setEnabled(False)
        lay.addWidget(cap)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.combo = _NoWheelCombo()
        self.combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo.setMinimumWidth(70)
        self.grid = None
        row.addWidget(self.combo, 1)
        if gravity:
            self.grid = GravityGrid()
            self.grid.picked.connect(self._grid_picked)
            row.addWidget(self.grid)
        lay.addLayout(row)
        self._values = []
        self.set_choices(choices)
        self.combo.activated.connect(self._activated)

    def set_choices(self, choices):
        names = [_tr(ch.get("name", "")) for ch in choices]
        values = [ch.get("value") for ch in choices]
        selected = next((i for i, ch in enumerate(choices) if ch.get("selected")), 0)
        if names != [self.combo.itemText(i) for i in range(self.combo.count())]:
            self.combo.blockSignals(True)
            self.combo.clear()
            for name, value in zip(names, values):
                self.combo.addItem(name, value)
            self.combo.blockSignals(False)
        self._values = values
        self.set_selected(selected)

    def set_selected(self, index):
        if 0 <= index < self.combo.count() and self.combo.currentIndex() != index:
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(index)
            self.combo.blockSignals(False)
        if self.grid:
            self.grid.set_index(index)

    def _activated(self, index):
        if self.grid:
            self.grid.set_index(index)
        self.activatedValue.emit(self.combo.itemData(index))

    def _grid_picked(self, index):
        if 0 <= index < self.combo.count():
            self.combo.setCurrentIndex(index)
            self._activated(index)


class ResponsiveGrid(QWidget):
    """Lays widgets out in two columns when there is room, otherwise one."""

    def __init__(self, min_col=140, parent=None):
        super().__init__(parent)
        self.min_col = min_col
        self.items = []
        self._cols = 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(6)

    def add(self, widget):
        self.items.append(widget)
        self._relayout(force=True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self, force=False):
        cols = 2 if self.width() >= (2 * self.min_col + 8) or self.width() <= 1 else 1
        if cols == self._cols and not force:
            return
        self._cols = cols
        for w in self.items:
            self.grid.removeWidget(w)
        for i, w in enumerate(self.items):
            self.grid.addWidget(w, i // cols, i % cols)
        for c in range(2):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)


class IconButton(QToolButton):
    """Small hand-painted icon button: up, down, copy, trash."""

    def __init__(self, kind, tip, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setToolTip(tip)
        self.setFixedSize(24, 24)
        self.setAutoRaise(True)
        self.setCursor(QCursor(Qt.PointingHandCursor))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = _colors(self)
        enabled = self.isEnabled()
        color = QColor("#ff6b5b") if (self.kind == "trash" and self.underMouse()) else QColor(c["muted"])
        if not enabled:
            color.setAlpha(60)
        if self.underMouse() and enabled:
            p.setPen(Qt.NoPen)
            hover = QColor(c["text"])
            hover.setAlpha(28)
            p.setBrush(QBrush(hover))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 5, 5)
        p.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self.kind == "up":
            p.drawPolyline(QPolygonF([QPointF(cx - 4.5, cy + 2), QPointF(cx, cy - 3), QPointF(cx + 4.5, cy + 2)]))
        elif self.kind == "down":
            p.drawPolyline(QPolygonF([QPointF(cx - 4.5, cy - 2), QPointF(cx, cy + 3), QPointF(cx + 4.5, cy - 2)]))
        elif self.kind == "copy":
            p.drawRoundedRect(QRectF(cx - 2, cy - 2, 7, 7), 1.5, 1.5)
            p.drawRoundedRect(QRectF(cx - 5, cy - 5, 7, 7), 1.5, 1.5)
        elif self.kind == "trash":
            p.drawLine(QPointF(cx - 5, cy - 3.5), QPointF(cx + 5, cy - 3.5))
            p.drawLine(QPointF(cx - 1.8, cy - 3.5), QPointF(cx - 1.8, cy - 5.5))
            p.drawLine(QPointF(cx + 1.8, cy - 3.5), QPointF(cx + 1.8, cy - 5.5))
            p.drawLine(QPointF(cx - 1.8, cy - 5.5), QPointF(cx + 1.8, cy - 5.5))
            p.drawPolyline(QPolygonF([QPointF(cx - 3.8, cy - 3.5), QPointF(cx - 3.2, cy + 5), QPointF(cx + 3.2, cy + 5), QPointF(cx + 3.8, cy - 3.5)]))
            p.drawLine(QPointF(cx - 1, cy - 1), QPointF(cx - 1, cy + 3))
            p.drawLine(QPointF(cx + 1, cy - 1), QPointF(cx + 1, cy + 3))
        p.end()


class EffectRow(QWidget):
    """One line of the effects stack: pick it to edit it, or move / copy / remove it."""

    chosen = pyqtSignal()
    moveUp = pyqtSignal()
    moveDown = pyqtSignal()
    duplicate = pyqtSignal()
    remove = pyqtSignal()
    toggled = pyqtSignal(bool)

    SWITCH_W = 26

    def __init__(self, title, badge, color, selected=False, removable=True, first=False, last=False,
                 enabled=True, parent=None):
        super().__init__(parent)
        self.title = title
        self.badge = badge
        self.color = QColor(color)
        self.selected = selected
        self.removable = removable
        self.effect_enabled = bool(enabled)
        self.setFixedHeight(30)
        self.setMouseTracking(True)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(0)
        lay.addStretch(1)
        if removable:
            up = IconButton("up", _tr("Move up"))
            up.setEnabled(not first)
            up.clicked.connect(self.moveUp.emit)
            down = IconButton("down", _tr("Move down"))
            down.setEnabled(not last)
            down.clicked.connect(self.moveDown.emit)
            dup = IconButton("copy", _tr("Duplicate effect"))
            dup.clicked.connect(self.duplicate.emit)
            rem = IconButton("trash", _tr("Remove effect"))
            rem.clicked.connect(self.remove.emit)
            for b in (up, down, dup, rem):
                lay.addWidget(b)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = _colors(self)
        if self.selected:
            sel = QColor(c["accent"])
            sel.setAlpha(55)
            p.setPen(QPen(c["accent"], 1))
            p.setBrush(QBrush(sel))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 1.5, -0.5, -1.5), 6, 6)
        elif self.underMouse():
            hover = QColor(c["text"])
            hover.setAlpha(18)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(hover))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 1.5, -0.5, -1.5), 6, 6)
        left = 8
        if self.removable:
            # On / off switch
            track = self._switch_rect()
            on = self.effect_enabled
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(c["accent"] if on else c["line"]))
            p.drawRoundedRect(track, track.height() / 2.0, track.height() / 2.0)
            knob = track.height() - 4.0
            kx = track.right() - knob - 2.0 if on else track.left() + 2.0
            p.setBrush(QBrush(QColor("white") if on else c["bg"]))
            p.drawEllipse(QRectF(kx, track.top() + 2.0, knob, knob))
            left = int(track.right()) + 8
        p.setOpacity(1.0 if self.effect_enabled else 0.45)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(self.color))
        p.drawRoundedRect(QRectF(left, 5, 20, 20), 5, 5)
        small = self.font()
        small.setPointSizeF(max(7.0, small.pointSizeF() * 0.85))
        small.setBold(True)
        p.setFont(small)
        p.setPen(QColor("white"))
        p.drawText(QRectF(left, 5, 20, 20), Qt.AlignCenter, self.badge)
        p.setFont(self.font())
        p.setPen(c["text"])
        reserved = 4 * 24 + 8 if self.removable else 8
        text_left = left + 28
        avail = max(20, self.width() - text_left - reserved)
        text = QFontMetrics(self.font()).elidedText(self.title, Qt.ElideRight, avail)
        p.drawText(QRectF(text_left, 0, avail + 4, self.height()), Qt.AlignVCenter | Qt.AlignLeft, text)
        p.end()

    def _switch_rect(self):
        return QRectF(8, (self.height() - 14) / 2.0, self.SWITCH_W, 14)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        if self.removable and self._switch_rect().adjusted(-3, -4, 3, 4).contains(QPointF(event.pos())):
            self.effect_enabled = not self.effect_enabled
            self.update()
            self.toggled.emit(self.effect_enabled)
            return
        self.chosen.emit()

    def mouseMoveEvent(self, event):
        over = self.removable and self._switch_rect().adjusted(-3, -4, 3, 4).contains(QPointF(event.pos()))
        self.setToolTip(_tr("Turn this effect off") if (over and self.effect_enabled)
                        else _tr("Turn this effect on") if over else "")
        super().mouseMoveEvent(event)


class ToolChip(QToolButton):
    """Checkable tool button with a hand-painted icon: a square or a pen path."""

    def __init__(self, kind, text, tip="", parent=None):
        super().__init__(parent)
        self.kind = kind
        self.label = text
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setFixedHeight(30)
        self.setMinimumWidth(76)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = _colors(self)
        on = self.isChecked()
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        fill = QColor(c["accent"])
        fill.setAlpha(70 if on else (30 if self.underMouse() else 0))
        p.setPen(QPen(c["accent"] if on else c["border"], 1))
        p.setBrush(QBrush(fill))
        p.drawRoundedRect(r, 6, 6)
        color = c["accent"] if on else c["text"]
        p.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        cx, cy = 20.0, self.height() / 2.0
        if self.kind == "rect":
            p.drawRoundedRect(QRectF(cx - 7, cy - 6, 14, 12), 2, 2)
        elif self.kind == "curve":
            # a bent edge with its two handles
            path = QPainterPath(QPointF(cx - 8, cy + 5))
            path.cubicTo(QPointF(cx - 6, cy - 8), QPointF(cx + 6, cy + 8), QPointF(cx + 8, cy - 5))
            p.drawPath(path)
            thin = QPen(color, 1.0)
            p.setPen(thin)
            p.drawLine(QPointF(cx - 4, cy - 6), QPointF(cx + 4, cy + 6))
            p.setBrush(QBrush(color))
            p.drawEllipse(QPointF(cx - 4, cy - 6), 1.8, 1.8)
            p.drawEllipse(QPointF(cx + 4, cy + 6), 1.8, 1.8)
            p.drawRect(QRectF(cx - 1.6, cy - 1.6, 3.2, 3.2))
        else:
            pts = [QPointF(cx - 7, cy + 5), QPointF(cx - 5, cy - 5), QPointF(cx + 3, cy - 6), QPointF(cx + 7, cy + 3)]
            p.drawPolygon(QPolygonF(pts))
            p.setBrush(QBrush(color))
            for pt in pts:
                p.drawEllipse(pt, 1.8, 1.8)
        p.setPen(c["text"] if not on else c["accent"])
        p.drawText(QRectF(36, 0, self.width() - 40, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.label)
        p.end()


# ---------------------------------------------------------------------------
# Collapsible section
# ---------------------------------------------------------------------------
class SectionBox(QWidget):
    resetClicked = pyqtSignal()

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.title = title
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(0, 2, 0, 2)
        self.toggle = QToolButton()
        self.toggle.setText(_tr(title).upper().replace("&", "&&"))
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.DownArrow)
        self.toggle.setAutoRaise(True)
        self.toggle.setStyleSheet("QToolButton { font-weight: bold; font-size: 11px; border: none; }")
        self.toggle.setChecked(_SECTION_OPEN.get(title, True))
        self.toggle.clicked.connect(self._toggled)
        head.addWidget(self.toggle)
        head.addStretch(1)
        self.reset_btn = QToolButton()
        self.reset_btn.setText(_tr("Reset"))
        self.reset_btn.setAutoRaise(True)
        self.reset_btn.setStyleSheet("QToolButton { font-size: 11px; border: none; }")
        self.reset_btn.clicked.connect(self.resetClicked.emit)
        self.reset_btn.hide()
        head.addWidget(self.reset_btn)
        outer.addLayout(head)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 8)
        self.body_layout.setSpacing(6)
        outer.addWidget(self.body)
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setEnabled(False)
        outer.addWidget(line)
        self._apply_open()

    def _apply_open(self):
        open_ = self.toggle.isChecked()
        self.body.setVisible(open_)
        self.toggle.setArrowType(Qt.DownArrow if open_ else Qt.RightArrow)

    def _toggled(self):
        _SECTION_OPEN[self.title] = self.toggle.isChecked()
        self._apply_open()

    def add_row(self, widget_or_layout):
        if isinstance(widget_or_layout, QWidget):
            self.body_layout.addWidget(widget_or_layout)
        else:
            self.body_layout.addLayout(widget_or_layout)

    def set_edited(self, edited):
        self.reset_btn.setVisible(bool(edited))


# ---------------------------------------------------------------------------
# The inspector itself
# ---------------------------------------------------------------------------
class InspectorPanel(QScrollArea):
    """Scrolling container: grouped sections on top, classic table (for the rest) below."""

    def __init__(self, table, parent=None):
        super().__init__(parent)
        self.table = table
        self.model = table.clip_properties_model
        self.fields = {}      # key -> ScrubField
        self.cells = {}       # key -> ChoiceCell
        self.sections = []    # (SectionBox, [keys])
        self.handled = set()
        self._sig = None
        self._busy = False
        self._edit_item = None
        self._link_scale = True
        self._link_ratio = 1.0
        self._link_item = None
        self._link_other = None

        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        host = QWidget()
        self.host_layout = QVBoxLayout(host)
        self.host_layout.setContentsMargins(0, 0, 4, 0)
        self.host_layout.setSpacing(0)
        self.effects_box = QVBoxLayout()
        self.effects_box.setContentsMargins(0, 0, 0, 0)
        self.effects_box.setSpacing(0)
        self.host_layout.addLayout(self.effects_box)
        self._fx_sig = None
        self.mask_box = QVBoxLayout()
        self.mask_box.setContentsMargins(0, 0, 0, 0)
        self.mask_box.setSpacing(0)
        self.host_layout.addLayout(self.mask_box)
        self._mask_sig = None
        self._mask_editor_connected = False
        self._mask_feather = None
        self.sections_box = QVBoxLayout()
        self.sections_box.setContentsMargins(0, 0, 0, 0)
        self.sections_box.setSpacing(0)
        self.host_layout.addLayout(self.sections_box)

        self.other_label = QLabel(_tr("MORE PROPERTIES"))
        self.other_label.setStyleSheet("font-weight: bold; font-size: 11px; padding: 6px 0 2px 4px;")
        self.other_label.setEnabled(False)
        self.host_layout.addWidget(self.other_label)

        # The classic table now lives inside the panel and only shows rows
        # the inspector does not handle.
        table.setParent(host)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.horizontalHeader().hide()
        table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.host_layout.addWidget(table)

        self.empty_label = QLabel(_tr("Select a clip, effect or transition to edit its properties."))
        self.empty_label.setWordWrap(True)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setEnabled(False)
        self.host_layout.addWidget(self.empty_label)
        self.host_layout.addStretch(1)
        self.setWidget(host)

        table.inspector_panel = self
        QTimer.singleShot(0, self.on_model_refreshed)

    # --- model access ---------------------------------------------------
    def _rows(self):
        m = self.model.model
        rows = {}
        for r in range(m.rowCount()):
            li, vi = m.item(r, 0), m.item(r, 1)
            if li is None or vi is None:
                continue
            data = li.data()
            if isinstance(data, tuple) and len(data) > 1 and isinstance(data[1], dict):
                rows[data[0]] = (r, data[1], vi)
        return rows

    def _item_kind(self):
        selected = getattr(self.model, "selected", None) or []
        if selected and selected[0] and len(selected[0]) > 1:
            return selected[0][1]
        return None

    @staticmethod
    def _is_numeric(meta):
        return (meta.get("type") in ("float", "int") and not meta.get("readonly")
                and not meta.get("choices"))

    @staticmethod
    def _is_choice(meta):
        return bool(meta.get("choices")) and not meta.get("readonly") and meta.get("type") in ("int", "float", "bool", "string")

    def _spec_for(self, key, meta):
        if key in SPECS:
            return dict(SPECS[key])
        lo, hi = float(meta.get("min", 0.0)), float(meta.get("max", 1.0))
        span = hi - lo
        integer = meta.get("type") == "int"
        if integer or span > 20:
            step, dec = 1.0, 0
        elif span > 2:
            step, dec = 0.1, 1
        else:
            step, dec = 0.01, 2
        soft = hi if span <= 1e4 else lo + 100.0
        return _spec(1, "", lo, hi, soft, step, dec, None, integer)

    # --- (re)build ------------------------------------------------------
    def on_model_refreshed(self):
        if self._busy:
            return
        self._busy = True
        try:
            rows = self._rows()
            kind = self._item_kind()
            numeric = tuple(sorted(
                k for k, (_r, meta, _v) in rows.items()
                if k not in SKIP_KEYS and (self._is_numeric(meta) or self._is_choice(meta))))
            sig = (kind, numeric)
            if sig != self._sig:
                self._rebuild(rows, kind)
                self._sig = sig
            self._sync(rows)
            self._apply_row_hiding(rows)
            self._refresh_effects()
            self._refresh_mask_section()
        except Exception:
            log.error("Inspector refresh failed", exc_info=True)
        finally:
            self._busy = False

    def _clear(self):
        while self.sections_box.count():
            it = self.sections_box.takeAt(0)
            w = it.widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        self.fields.clear()
        self.cells.clear()
        self.sections = []
        self.handled = set()

    def _rebuild(self, rows, kind):
        self._clear()
        used = set()
        for title, layout_rows in CLIP_LAYOUT:
            section = None
            keys = []
            for row in layout_rows:
                widget = self._build_row(row, rows, used)
                if widget is None:
                    continue
                if section is None:
                    section = SectionBox(title)
                section.add_row(widget[0])
                keys.extend(widget[1])
            if section is not None:
                section.resetClicked.connect(lambda k=tuple(keys): self._reset_keys(k))
                self.sections.append((section, keys))
                self.sections_box.addWidget(section)

        # Everything else that is numeric or a dropdown (effects, transitions, leftovers)
        leftovers = [k for k, (_r, meta, _v) in rows.items()
                     if k not in used and k not in SKIP_KEYS
                     and (self._is_numeric(meta) or self._is_choice(meta))]
        if leftovers:
            section = SectionBox("Settings")
            keys = []
            number_grid = ResponsiveGrid(150)
            choice_grid = ResponsiveGrid(150)
            n_numbers = n_choices = 0
            for key in leftovers:
                meta = rows[key][1]
                if self._is_choice(meta):
                    choice_grid.add(self._make_choice(key, meta))
                    n_choices += 1
                else:
                    number_grid.add(self._make_field(key, meta.get("name", key), meta))
                    n_numbers += 1
                used.add(key)
                keys.append(key)
            if n_numbers:
                section.add_row(number_grid)
            if n_choices:
                section.add_row(choice_grid)
            section.resetClicked.connect(lambda k=tuple(keys): self._reset_keys(k))
            self.sections.append((section, keys))
            self.sections_box.addWidget(section)
        self.handled = used

    def _build_row(self, row, rows, used):
        kind = row[0]
        if kind == "combo":
            cells = []
            keys = []
            for key in row[1]:
                if key in rows and self._is_choice(rows[key][1]):
                    cells.append(self._make_choice(key, rows[key][1]))
                    keys.append(key)
                    used.add(key)
            if not cells:
                return None
            hl = QHBoxLayout()
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(8)
            for cell in cells:
                hl.addWidget(cell, 1)
            if len(cells) == 1:
                hl.addStretch(1)
            return hl, keys
        if kind == "one":
            _k, label, key = row
            if key not in rows or not self._is_numeric(rows[key][1]):
                return None
            field = self._make_field(key, _tr(label), rows[key][1])
            used.add(key)
            return field, [key]
        if kind == "pair":
            _k, label, pairs, link = row
            fields = []
            keys = []
            for key, prefix in pairs:
                if key == "clip_duration":
                    if "start" in rows and "end" in rows and self._is_numeric(rows["end"][1]):
                        fields.append(self._make_field(key, _tr(prefix), rows["end"][1]))
                        keys.append(key)
                        used.add(key)
                        used.add("duration")    # the read-only engine row it replaces
                    continue
                if key in rows and self._is_numeric(rows[key][1]):
                    fields.append(self._make_field(key, _tr(prefix), rows[key][1]))
                    keys.append(key)
                    used.add(key)
            if not fields:
                return None
            hl = QHBoxLayout()
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(6)
            if label:
                lab = QLabel(_tr(label))
                lab.setFixedWidth(62)
                lab.setEnabled(False)
                hl.addWidget(lab)
            if len(fields) == 2 and link:
                hl.addWidget(fields[0], 1)
                btn = LinkButton()
                btn.setChecked(self._link_scale)
                btn.setToolTip(_tr("Link X and Y"))
                btn.toggled.connect(self._link_toggled)
                hl.addWidget(btn)
                hl.addWidget(fields[1], 1)
            else:
                for f in fields:
                    hl.addWidget(f, 1)
                if len(fields) == 1 and len(pairs) == 2:
                    hl.addStretch(1)
            return hl, keys
        return None

    def _link_toggled(self, state):
        self._link_scale = bool(state)

    # --- widget factories -------------------------------------------------
    def _make_field(self, key, prefix, meta):
        field = ScrubField(prefix, self._spec_for(key, meta))
        field.dragStarted.connect(lambda k=key: self._drag_started(k))
        field.valueChanged.connect(lambda v, k=key: self._drag_changed(k, v))
        field.dragFinished.connect(self._drag_finished)
        field.valueCommitted.connect(lambda v, k=key: self._commit(k, v))
        field.keyframeClicked.connect(lambda k=key: self._toggle_keyframe(k))
        field.resetRequested.connect(lambda k=key: self._reset_keys((k,)))
        self.fields[key] = field
        return field

    def _make_choice(self, key, meta):
        gravity = key == "gravity"
        caption = _tr(CAPTION_OVERRIDES.get(key) or meta.get("name", key))
        cell = ChoiceCell(caption, _named_choices(key, meta.get("choices", [])), gravity=gravity)
        cell.activatedValue.connect(lambda v, k=key: self._choice(k, v))
        self.cells[key] = cell
        return cell

    # --- sync from model ----------------------------------------------------
    def _text_value(self, item, meta):
        text = item.text()
        value, ok = QLocale().system().toDouble(text)
        if ok:
            return value
        try:
            return float(meta.get("value", 0.0))
        except (TypeError, ValueError):
            return 0.0

    def _sync(self, rows):
        for key, field in self.fields.items():
            if key not in rows:
                continue
            _r, meta, item = rows[key]
            factor = field.spec["factor"]
            field.set_value(self._text_value(item, meta) * factor)
            points = meta.get("points", 0) or 0
            if points > 1 and meta.get("keyframe"):
                field.set_key_state("key")
            elif points > 1:
                field.set_key_state("anim")
            else:
                field.set_key_state("none")
        duration = self.fields.get("clip_duration")
        if duration is not None and "start" in rows and "end" in rows:
            start = self._text_value(rows["start"][2], rows["start"][1])
            end = self._text_value(rows["end"][2], rows["end"][1])
            duration.set_value(max(0.0, end - start))
            duration.set_key_state("none")
        for key, cell in self.cells.items():
            if key in rows:
                cell.set_choices(_named_choices(key, rows[key][1].get("choices", [])))
        for section, keys in self.sections:
            edited = False
            for k in keys:
                f = self.fields.get(k)
                d = f.spec["default"] if f else None
                if f is not None and d is not None and abs(f.value - d) > 1e-9:
                    edited = True
                    break
            section.set_edited(edited)

    def _apply_row_hiding(self, rows):
        table = self.table
        m = self.model.model
        visible = 0
        for r in range(m.rowCount()):
            li = m.item(r, 0)
            data = li.data() if li is not None else None
            key = data[0] if isinstance(data, tuple) and data else None
            hide = key in self.handled
            table.setRowHidden(r, bool(hide))
            if not hide:
                visible += 1
        has_any = m.rowCount() > 0
        table.setVisible(visible > 0)
        self.other_label.setVisible(visible > 0 and bool(self.handled))
        self.empty_label.setVisible(not has_any)
        if visible > 0:
            height = sum(table.rowHeight(r) for r in range(m.rowCount()) if not table.isRowHidden(r)) + 6
            table.setFixedHeight(height)

    # --- effects stack ----------------------------------------------------
    _FX_COLORS = ["#d28a1f", "#2f7fb8", "#6b4fa3", "#b03a6e", "#3a8f6a", "#2f9a4d", "#a8452f", "#7a6a2f"]

    def _effects_context(self):
        selected = getattr(self.model, "selected", None) or []
        if len(selected) != 1 or not selected[0]:
            return None
        obj, item_type = selected[0][0], selected[0][1]
        try:
            if item_type == "clip":
                return obj.Id(), None
            if item_type == "effect":
                effect = Effect.get(id=obj.Id())
                parent = getattr(effect, "parent", None) or {}
                clip_id = parent.get("id")
                if clip_id:
                    return clip_id, obj.Id()
        except Exception:
            log.debug("Could not resolve effect context", exc_info=True)
        return None

    @staticmethod
    def _sorted_effects(clip):
        effects = clip.data.get("effects", []) if clip and clip.data else []
        return sorted(effects, key=lambda e: e.get("order", 0))

    def _clear_effects(self):
        while self.effects_box.count():
            it = self.effects_box.takeAt(0)
            w = it.widget()
            if w:
                w.setParent(None)
                w.deleteLater()

    def _refresh_effects(self):
        ctx = self._effects_context()
        if ctx is None:
            if self._fx_sig is not None:
                self._clear_effects()
                self._fx_sig = None
            return
        clip_id, selected_id = ctx
        clip = Clip.get(id=clip_id)
        effects = self._sorted_effects(clip)
        if not effects:
            if self._fx_sig is not None:
                self._clear_effects()
                self._fx_sig = None
            return
        sig = (clip_id, selected_id, tuple((e.get("id"), e.get("name"), e.get("order"), e.get("enabled", True),
                                            bool(e.get("shape_mask"))) for e in effects))
        if sig == self._fx_sig:
            return
        self._fx_sig = sig
        self._clear_effects()
        section = SectionBox("Effects")
        clip_row = EffectRow(_tr("Clip"), "C", "#5a6b80", selected=selected_id is None, removable=False)
        clip_row.chosen.connect(lambda cid=clip_id: self._select_item(cid, "clip"))
        section.add_row(clip_row)
        for index, effect in enumerate(effects):
            name = _tr(effect.get("name") or effect.get("class_name") or "Effect")
            badge = (effect.get("class_name") or name)[:2]
            color = self._FX_COLORS[sum(ord(ch) for ch in (effect.get("class_name") or name)) % len(self._FX_COLORS)]
            eid = effect.get("id")
            if effect.get("ui-menu") == "shape-mask":
                name = _tr("Mask (cut out)")
                badge = "Mk"
            elif effect.get("shape_mask"):
                name = name + " \u00b7 " + _tr("masked")
            row = EffectRow(name, badge, color, selected=(eid == selected_id), removable=True,
                            first=(index == 0), last=(index == len(effects) - 1),
                            enabled=bool(effect.get("enabled", True)))
            row.toggled.connect(lambda on, e=eid: self._toggle_effect(clip_id, e, on))
            row.chosen.connect(lambda e=eid: self._select_item(e, "effect"))
            row.moveUp.connect(lambda e=eid: self._move_effect(clip_id, e, -1))
            row.moveDown.connect(lambda e=eid: self._move_effect(clip_id, e, 1))
            row.duplicate.connect(lambda e=eid: self._duplicate_effect(clip_id, e))
            row.remove.connect(lambda e=eid, n=name: self._remove_effect(clip_id, e, n))
            section.add_row(row)
        section.reset_btn.hide()
        self.effects_box.addWidget(section)

    def _select_item(self, item_id, item_type):
        get_app().window.addSelection(item_id, item_type, clear_existing=True)

    def _save_clip(self, clip):
        clip.data.pop("reader", None)
        clip.save()
        get_app().window.refreshFrameSignal.emit()
        self._fx_sig = None
        QTimer.singleShot(0, self.on_model_refreshed)

    def _remove_effect(self, clip_id, effect_id, name=""):
        clip = Clip.get(id=clip_id)
        if not clip:
            return
        effects = clip.data.get("effects", [])
        found = next((e for e in effects if e.get("id") == effect_id), None)
        if not found:
            return
        effects.remove(found)
        window = get_app().window
        window.removeSelection(effect_id, "effect")
        self._save_clip(clip)
        window.addSelection(clip_id, "clip", clear_existing=True)
        try:
            window.statusBar.showMessage(_tr("Removed %s. Press Ctrl+Z to undo.") % name, 6000)
        except Exception:
            pass

    def _toggle_effect(self, clip_id, effect_id, enabled):
        clip = Clip.get(id=clip_id)
        if not clip:
            return
        for effect in clip.data.get("effects", []):
            if effect.get("id") == effect_id:
                effect["enabled"] = bool(enabled)
                break
        else:
            return
        self._save_clip(clip)

    def _move_effect(self, clip_id, effect_id, direction):
        clip = Clip.get(id=clip_id)
        if not clip:
            return
        ordered = self._sorted_effects(clip)
        ids = [e.get("id") for e in ordered]
        if effect_id not in ids:
            return
        i = ids.index(effect_id)
        j = i + direction
        if j < 0 or j >= len(ordered):
            return
        ordered[i], ordered[j] = ordered[j], ordered[i]
        for position, effect in enumerate(ordered, start=1):
            effect["order"] = position
        clip.data["effects"] = ordered
        self._save_clip(clip)

    def _duplicate_effect(self, clip_id, effect_id):
        clip = Clip.get(id=clip_id)
        if not clip:
            return
        ordered = self._sorted_effects(clip)
        ids = [e.get("id") for e in ordered]
        if effect_id not in ids:
            return
        i = ids.index(effect_id)
        clone = copy.deepcopy(ordered[i])
        clone["id"] = get_app().project.generate_id()
        ordered.insert(i + 1, clone)
        for position, effect in enumerate(ordered, start=1):
            effect["order"] = position
        clip.data["effects"] = ordered
        self._save_clip(clip)
        get_app().window.addSelection(clone["id"], "effect", clear_existing=True)

    # --- masks --------------------------------------------------------------
    def _mask_editor(self):
        window = get_app().window
        preview = getattr(window, "videoPreview", None)
        editor = getattr(preview, "mask_editor", None)
        if editor is not None and not self._mask_editor_connected:
            editor.changed.connect(lambda: QTimer.singleShot(0, self._refresh_mask_section))
            self._mask_editor_connected = True
        return editor

    def _mask_context(self):
        """(clip_id, effect_id or None, effect dict or None) when the selection can have a mask."""
        ctx = self._effects_context()
        if ctx is None:
            return None
        clip_id, effect_id = ctx
        clip = Clip.get(id=clip_id)
        if not clip:
            return None
        effect = mask_ops.find_effect(clip.data, effect_id) if effect_id else None
        if effect_id:
            if effect is None or not effect.get("has_video", True):
                return None
        return clip_id, effect_id, effect

    @staticmethod
    def _editor_target_selected(editor):
        """True while the clip (or one of its effects) being masked is still selected in the editor."""
        window = get_app().window
        selected_clips = list(getattr(window, "selected_clips", []) or [])
        if editor.clip_id in selected_clips:
            return True
        selected_effects = set(getattr(window, "selected_effects", []) or [])
        clip = Clip.get(id=editor.clip_id)
        for effect in ((clip.data.get("effects") if clip and clip.data else None) or []):
            if effect.get("id") in selected_effects:
                return True
        return False

    def _clear_mask_section(self):
        while self.mask_box.count():
            it = self.mask_box.takeAt(0)
            w = it.widget()
            if w:
                w.setParent(None)
                w.deleteLater()

    def _refresh_mask_section(self):
        editor = self._mask_editor()
        ctx = self._mask_context()
        if ctx is None:
            if editor is not None and editor.active and not self._editor_target_selected(editor):
                editor.stop()
            if self._mask_sig is not None:
                self._clear_mask_section()
                self._mask_sig = None
            return
        clip_id, effect_id, effect = ctx
        cutout_effect = bool(effect and effect.get("ui-menu") == mask_ops.MARK)
        editor_effect_id = None if (effect_id is None or cutout_effect) else effect_id
        if editor is not None and editor.active:
            if editor.clip_id != clip_id or editor.effect_id != editor_effect_id:
                editor.stop()
        editing = bool(editor is not None and editor.active)
        if editing:
            mask = editor.mask
        else:
            mask = mask_ops.mask_or_settings(clip_id, editor_effect_id)
        shapes = len(mask["shapes"]) if mask else 0
        sig = (clip_id, effect_id, editing, getattr(editor, "tool", None) if editing else None,
               (editor.sel >= 0) if editing else False, shapes, bool(mask and mask.get("invert")),
               float(mask.get("feather", 8)) if mask else 8.0)
        if sig == self._mask_sig:
            return
        self._mask_sig = sig
        self._clear_mask_section()

        section = SectionBox("Mask")
        section.reset_btn.hide()
        hint = QLabel(_tr("Apply this effect only inside the mask.") if editor_effect_id
                      else _tr("Show only part of this clip: everything outside the mask is hidden."))
        hint.setWordWrap(True)
        hint.setEnabled(False)
        section.add_row(hint)

        tools = QHBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(8)
        square = ToolChip("rect", _tr("Square"), _tr("Draw a square mask"))
        pen = ToolChip("pen", _tr("Pen"), _tr("Draw a mask of any shape: click points or drag freehand"))
        curve = ToolChip("curve", _tr("Curve"), _tr("Curve pen: click points and drag out handles to bend the "
                                                    "edges, like the pen tool in a drawing program"))
        square.setChecked(editing and editor.tool == "rect")
        pen.setChecked(editing and editor.tool == "pen")
        curve.setChecked(editing and editor.tool == "curve")
        square.clicked.connect(lambda: self._mask_tool("rect", clip_id, editor_effect_id))
        pen.clicked.connect(lambda: self._mask_tool("pen", clip_id, editor_effect_id))
        curve.clicked.connect(lambda: self._mask_tool("curve", clip_id, editor_effect_id))
        tools.addWidget(square, 1)
        tools.addWidget(pen, 1)
        tools.addWidget(curve, 1)
        section.add_row(tools)

        if mask:    # shown before anything is drawn too, so Invert / Soft edge can be set first and are kept
            feather = ScrubField(_tr("Feather"), _spec(1, "%", 0, 100, 100, 1, 0, 8))
            feather.value = float(mask.get("feather", 8))
            feather.valueCommitted.connect(lambda v: self._mask_set(clip_id, editor_effect_id, "feather", v))
            feather.dragFinished.connect(lambda f=feather: self._mask_set(clip_id, editor_effect_id, "feather", f.value))
            invert = ChoiceCell(_tr("Invert"), [
                {"name": _tr("No"), "value": False, "selected": not mask.get("invert")},
                {"name": _tr("Yes"), "value": True, "selected": bool(mask.get("invert"))}])
            invert.activatedValue.connect(lambda v: self._mask_set(clip_id, editor_effect_id, "invert", bool(v)))
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            feather_box = QVBoxLayout()
            feather_box.setContentsMargins(0, 0, 0, 0)
            feather_box.setSpacing(2)
            cap = QLabel(_tr("Soft edge"))
            cap.setStyleSheet("font-size: 11px;")
            cap.setEnabled(False)
            feather_box.addWidget(cap)
            feather_box.addWidget(feather)
            row.addLayout(feather_box, 1)
            row.addWidget(invert, 1)
            section.add_row(row)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(8)
        if editing:
            done = QPushButton(_tr("Done"))
            done.clicked.connect(lambda: editor.stop())
            buttons.addWidget(done)
            if editor.sel >= 0:
                delete = QPushButton(_tr("Delete shape"))
                delete.clicked.connect(lambda: editor.delete_selected())
                buttons.addWidget(delete)
        elif shapes:
            edit = QPushButton(_tr("Edit shapes"))
            edit.clicked.connect(lambda: self._mask_tool(None, clip_id, editor_effect_id))
            buttons.addWidget(edit)
        if shapes:
            remove = QPushButton(_tr("Remove mask"))
            remove.clicked.connect(lambda: self._mask_remove(clip_id, editor_effect_id))
            buttons.addWidget(remove)
        if buttons.count():
            buttons.addStretch(1)
            section.add_row(buttons)
        self.mask_box.addWidget(section)

    def _mask_tool(self, tool, clip_id, effect_id):
        editor = self._mask_editor()
        if editor is None:
            return
        if not editor.active or editor.clip_id != clip_id or editor.effect_id != effect_id:
            editor.start(clip_id, effect_id, tool)
        elif tool is not None and editor.tool == tool:
            editor.set_tool(None)
        else:
            editor.set_tool(tool)

    def _mask_set(self, clip_id, effect_id, key, value):
        editor = self._mask_editor()
        if editor is not None and editor.active and editor.clip_id == clip_id and editor.effect_id == effect_id:
            if key == "feather":
                editor.set_feather(value)
            else:
                editor.set_invert(value)
            return
        mask = mask_ops.mask_or_settings(clip_id, effect_id)
        mask[key] = value
        mask_ops.apply_mask(clip_id, effect_id, mask)
        self._mask_sig = None
        QTimer.singleShot(0, self.on_model_refreshed)

    def _mask_remove(self, clip_id, effect_id):
        editor = self._mask_editor()
        if editor is not None and editor.active:
            editor.remove_mask()
            editor.stop()
        else:
            mask = mask_ops.mask_or_settings(clip_id, effect_id)
            mask["shapes"] = []
            mask_ops.apply_mask(clip_id, effect_id, mask)    # keeps this mask's Invert / Soft edge
        self._mask_sig = None
        self._fx_sig = None
        if effect_id is None:
            self._select_item(clip_id, "clip")    # the cut-out effect (if it was selected) is gone
        QTimer.singleShot(0, self.on_model_refreshed)

    # --- writes ---------------------------------------------------------------
    def _item(self, key):
        row = self._rows().get("end" if key == "clip_duration" else key)
        return row[2] if row else None

    def _model_value(self, key, display):
        if key == "clip_duration":
            # writes End: Start + the duration typed or dragged
            rows = self._rows()
            start = self._text_value(rows["start"][2], rows["start"][1]) if "start" in rows else 0.0
            return start + max(0.0, display)
        spec = self.fields[key].spec
        v = display / spec["factor"]
        return int(round(v)) if spec["integer"] else v

    def _begin_edit(self, item):
        t = self.table
        t.selected_item = item
        t.pause_live_property_caching()
        get_app().updates.ignore_history = True
        if not t.transaction_id and not self.model.ignore_update_signal:
            t.start_transaction(item)
        t.update_in_progress = True

    def _live_value(self, item, value):
        t = self.table
        if t._is_playing():
            self.model.update_frame(get_app().window.preview_thread.current_frame, reload_model=False)
        self.model.value_updated(item, -1, value)

    def _end_edit(self):
        t = self.table
        get_app().updates.ignore_history = False
        if t.update_in_progress:
            t.finalize_transaction()
        t.resume_live_property_caching()

    def _drag_started(self, key):
        item = self._item(key)
        self._edit_item = item
        if item is None:
            return
        self._link_item = None
        if self._link_scale and key in ("scale_x", "scale_y"):
            other = "scale_y" if key == "scale_x" else "scale_x"
            self._link_item = self._item(other)
            ox = self.fields[key].value
            oy = self.fields[other].value
            self._link_ratio = (oy / ox) if ox > 1e-6 else 1.0
            self._link_other = other
        self._begin_edit(item)

    def _drag_changed(self, key, display):
        item = self._item(key) if self._edit_item is None else self._edit_item
        if item is None:
            return
        self._live_value(item, self._model_value(key, display))
        if self._link_item is not None and key in ("scale_x", "scale_y"):
            other = self._link_other
            ratio = self._link_ratio if key == "scale_x" else (1.0 / self._link_ratio if self._link_ratio > 1e-6 else 1.0)
            other_display = max(self.fields[other].spec["min"], min(self.fields[other].spec["max"], display * ratio))
            self.fields[other].value = other_display
            self.fields[other].update()
            self._live_value(self._link_item, self._model_value(other, other_display))

    def _drag_finished(self):
        self._end_edit()
        self._edit_item = None
        self._link_item = None
        QTimer.singleShot(0, self.on_model_refreshed)

    def _commit(self, key, display):
        item = self._item(key)
        if item is None:
            return
        link = None
        if self._link_scale and key in ("scale_x", "scale_y") and key in self.fields:
            other = "scale_y" if key == "scale_x" else "scale_x"
            other_item = self._item(other)
            if other_item is not None and other in self.fields:
                rows = self._rows()
                prev = self._text_value(rows[key][2], rows[key][1]) * self.fields[key].spec["factor"]
                other_now = self.fields[other].value
                ratio = (other_now / prev) if prev > 1e-6 else 1.0
                link = (other, other_item, max(0.0, min(self.fields[other].spec["max"], display * ratio)))
        self._begin_edit(item)
        try:
            self._live_value(item, self._model_value(key, display))
            if link:
                other, other_item, od = link
                self.fields[other].value = od
                self.fields[other].update()
                self._live_value(other_item, self._model_value(other, od))
        finally:
            self._end_edit()
        QTimer.singleShot(0, self.on_model_refreshed)

    def _choice(self, key, value):
        item = self._item(key)
        if item is None:
            return
        t = self.table
        t.selected_item = item
        if not self.model.ignore_update_signal:
            t.start_transaction(item)
        t.update_in_progress = True
        self.model.value_updated(item, value=value)
        t.finalize_transaction()
        QTimer.singleShot(0, self.on_model_refreshed)

    def _toggle_keyframe(self, key):
        item = self._item(key)
        if item is None:
            return
        self.table.selected_item = item
        field = self.fields.get(key)
        if field is not None and field.key_state == "key":
            self.table.Remove_Action_Triggered()
        else:
            self.table.Insert_Action_Triggered()
        QTimer.singleShot(0, self.on_model_refreshed)

    def _reset_keys(self, keys):
        targets = []
        for key in keys:
            f = self.fields.get(key)
            if f is None or f.spec["default"] is None:
                continue
            item = self._item(key)
            if item is not None:
                targets.append((key, item, f))
        if not targets:
            return
        self._begin_edit(targets[0][1])
        try:
            for key, item, f in targets:
                f.value = f.spec["default"]
                f.update()
                self._live_value(item, self._model_value(key, f.value))
        finally:
            self._end_edit()
        QTimer.singleShot(0, self.on_model_refreshed)
