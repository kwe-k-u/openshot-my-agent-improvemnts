"""
 @file
 @brief Modern widgets for the photo editor: colour picker, dropdown rows, property cards and slider fields
"""

import json
import os

from qt_api import QtCore, QtGui, QtWidgets, pyqtSignal

from classes import info
from classes.logger import log

Qt = QtCore.Qt
ACCENT = "#2f8cff"

PRESET_COLORS = ["#ffffff", "#e6e6e6", "#9aa4b2", "#4b5563", "#111827", "#000000",
                 "#ef4444", "#f97316", "#f59e0b", "#facc15", "#84cc16", "#22c55e",
                 "#14b8a6", "#06b6d4", "#3b82f6", "#6366f1", "#8b5cf6", "#d946ef",
                 "#ec4899", "#f43f5e", "#e5252a", "#ffa200", "#2a82da", "#00d4ff"]


# ---------------------------------------------------------------------------------------------- shared styling
def tick_icon_path():
    """A small white tick used by the check boxes (written once, referenced from the style sheet)."""
    folder = os.path.join(info.USER_PATH, "ui_cache")
    path = os.path.join(folder, "tick.png")
    if not os.path.exists(path):
        try:
            os.makedirs(folder, exist_ok=True)
            image = QtGui.QImage(32, 32, QtGui.QImage.Format_ARGB32)
            image.fill(0)
            painter = QtGui.QPainter(image)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            pen = QtGui.QPen(QtGui.QColor("#ffffff"), 4.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(8, 17), QtCore.QPointF(14, 23), QtCore.QPointF(25, 9)]))
            painter.end()
            image.save(path, "PNG")
        except OSError:
            log.warning("Could not write the tick icon", exc_info=True)
    return path.replace("\\", "/")


def pane_stylesheet():
    return """
QWidget#sidePane { background: transparent; }
QLabel#paneTitle { color: #8ea0ba; font-weight: 700; font-size: 11px; padding: 6px 2px 2px 2px; }
QLabel#hintLabel { color: #8ea0ba; }
QFrame#card { background: #182030; border: 1px solid #25314a; border-radius: 10px; }
QLabel#cardTitle { color: #a9bddb; font-weight: 700; font-size: 11px; background: transparent; }
QLabel#fieldLabel { color: #8ea0ba; font-size: 11px; background: transparent; }
QFrame#card QLabel { background: transparent; }
QFrame#card QSpinBox, QFrame#card QDoubleSpinBox {
    background: #0e1420; border: 1px solid #25314a; border-radius: 6px; padding: 4px 6px; color: #ffffff;
    selection-background-color: %(accent)s; min-height: 18px; }
QFrame#card QSpinBox:focus, QFrame#card QDoubleSpinBox:focus { border: 1px solid %(accent)s; }
QFrame#card QLineEdit { background: #0e1420; border: 1px solid #25314a; border-radius: 6px; padding: 4px 6px;
    color: #ffffff; }
QFrame#card QComboBox { background: #0e1420; border: 1px solid #25314a; border-radius: 6px; padding: 5px 8px;
    color: #ffffff; min-height: 18px; }
QFrame#card QComboBox:focus { border: 1px solid %(accent)s; }
QFrame#card QComboBox::drop-down { border: none; width: 22px; }
QFrame#card QSlider::groove:horizontal { height: 4px; background: #2a3550; border-radius: 2px; }
QFrame#card QSlider::sub-page:horizontal { background: %(accent)s; border-radius: 2px; }
QFrame#card QSlider::handle:horizontal { background: #ffffff; width: 14px; height: 14px; margin: -5px 0;
    border-radius: 7px; }
QFrame#card QSlider::handle:horizontal:hover { background: #dbe9ff; }
QFrame#card QPushButton, QWidget#sidePane QPushButton { background: #2b3a5c; border: 1px solid #3a4c76; border-radius: 6px;
    padding: 6px 10px; color: #e3ebf7; }
QFrame#card QPushButton:hover, QWidget#sidePane QPushButton:hover { background: #36497a; }
QFrame#card QPushButton:pressed, QWidget#sidePane QPushButton:pressed { background: #1c2740; }
QFrame#card QPushButton:checked { background: %(accent)s; color: #ffffff; }
QPushButton#toggleButton { font-weight: 700; min-width: 30px; padding: 5px 0; }
QFrame#card QCheckBox { color: #dfe8f5; spacing: 8px; background: transparent; }
QFrame#card QCheckBox::indicator { width: 16px; height: 16px; border-radius: 5px; border: 1px solid #3a4a6b;
    background: #0e1420; }
QFrame#card QCheckBox::indicator:checked { background: %(accent)s; border: 1px solid %(accent)s;
    image: url(%(tick)s); }
QFrame#card QCheckBox::indicator:hover { border: 1px solid %(accent)s; }
QListWidget#layersList { background: #0e1420; border: 1px solid #25314a; border-radius: 10px; padding: 4px;
    outline: 0; }
QListWidget#layersList::item { padding: 5px 6px; border-radius: 6px; color: #dfe8f5; }
QListWidget#layersList::item:hover { background: rgba(255, 255, 255, 18); }
QListWidget#layersList::item:selected { background: rgba(47, 140, 255, 90); color: #ffffff; }
""" % {"accent": ACCENT, "tick": tick_icon_path()}


class Card(QtWidgets.QFrame):
    """A rounded group of controls with a small title (or a check box as its title)."""

    def __init__(self, title="", check=None, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 12)
        outer.setSpacing(8)
        if check is not None or title:
            head = QtWidgets.QHBoxLayout()
            if check is not None:
                head.addWidget(check)
            else:
                label = QtWidgets.QLabel(title.upper())
                label.setObjectName("cardTitle")
                head.addWidget(label)
            head.addStretch(1)
            outer.addLayout(head)
        self.holder = QtWidgets.QWidget()
        self.holder.setStyleSheet("background: transparent;")
        self.body = QtWidgets.QGridLayout(self.holder)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setHorizontalSpacing(8)
        self.body.setVerticalSpacing(8)
        outer.addWidget(self.holder)
        self._row = 0
        if check is not None:
            # the controls under a switch-style title only work while it is on
            self.holder.setEnabled(check.isChecked())
            check.toggled.connect(self.holder.setEnabled)

    def add(self, widget, span=2):
        """Add a full-width control (or one cell of a two-column row when span is 1)."""
        if span == 2:
            self.body.addWidget(widget, self._row, 0, 1, 2)
            self._row += 1
        else:
            column = getattr(self, "_col", 0)
            self.body.addWidget(widget, self._row, column)
            self._col = 1 - column
            if self._col == 0:
                self._row += 1
        return widget

    def add_layout(self, layout):
        self.body.addLayout(layout, self._row, 0, 1, 2)
        self._row += 1

    def add_labeled(self, text, widget):
        """A small label with the control under it."""
        box = QtWidgets.QVBoxLayout()
        box.setSpacing(3)
        label = QtWidgets.QLabel(text)
        label.setObjectName("fieldLabel")
        box.addWidget(label)
        box.addWidget(widget)
        self.add_layout(box)

    def add_pair(self, left_text, left, right_text, right):
        """Two labelled controls side by side."""
        for index, (text, widget) in enumerate(((left_text, left), (right_text, right))):
            box = QtWidgets.QVBoxLayout()
            box.setSpacing(3)
            label = QtWidgets.QLabel(text)
            label.setObjectName("fieldLabel")
            box.addWidget(label)
            box.addWidget(widget)
            self.body.addLayout(box, self._row, index)
        self._row += 1


class SnapSlider(QtWidgets.QSlider):
    """A slider whose handle clings to chosen values (e.g. 0) when dragged near them, with a small tick on the groove."""

    PULL = 0.025  # fraction of the range within which the handle snaps

    def __init__(self, orientation=Qt.Horizontal, parent=None):
        super().__init__(orientation, parent)
        self.snaps = []
        self.valueChanged.connect(self._pull)

    def set_snaps(self, values):
        self.snaps = sorted(values)
        self.update()

    def _pull(self, value):
        if not self.snaps or not (self.isSliderDown() or self.hasFocus()):
            return
        reach = max(1, int(round((self.maximum() - self.minimum()) * self.PULL)))
        near = min(self.snaps, key=lambda s: abs(s - value))
        if near != value and abs(near - value) <= reach:
            self.setValue(near)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.snaps or self.maximum() <= self.minimum():
            return
        painter = QtGui.QPainter(self)
        painter.setPen(QtGui.QColor(255, 255, 255, 90))
        span = self.maximum() - self.minimum()
        usable = self.width() - 14
        for snap in self.snaps:
            if snap <= self.minimum() or snap >= self.maximum():
                continue
            x = 7 + int(round(usable * (snap - self.minimum()) / float(span)))
            painter.drawLine(x, 1, x, 3)
            painter.drawLine(x, self.height() - 4, x, self.height() - 2)
        painter.end()


class SliderField(QtWidgets.QWidget):
    """A label with its value on one line and a slider under it, kept in step with a spin box (or a bare slider).

    snaps: values (in the control's units) the slider clings to while dragging."""

    def __init__(self, text, control, suffix="", parent=None, snaps=None):
        super().__init__(parent)
        box = QtWidgets.QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(3)
        head = QtWidgets.QHBoxLayout()
        label = QtWidgets.QLabel(text)
        label.setObjectName("fieldLabel")
        head.addWidget(label, 1)
        box.addLayout(head)
        self.control = control
        if isinstance(control, QtWidgets.QSlider):
            self.slider = control
            self.readout = QtWidgets.QLabel(str(control.value()))
            self.readout.setObjectName("fieldLabel")
            control.valueChanged.connect(lambda v: self.readout.setText("%d%s" % (v, suffix)))
            head.addWidget(self.readout)
        else:
            self.slider = SnapSlider(Qt.Horizontal)
            self._scale = 10 ** control.decimals() if isinstance(control, QtWidgets.QDoubleSpinBox) else 1
            self.slider.setRange(int(round(control.minimum() * self._scale)), int(round(control.maximum() * self._scale)))
            self.slider.setValue(int(round(control.value() * self._scale)))
            control.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
            control.setAlignment(Qt.AlignRight)
            control.setFixedWidth(64)
            if suffix:
                control.setSuffix(suffix)
            head.addWidget(control)
            self.slider.valueChanged.connect(self._slider_moved)
            control.valueChanged.connect(self._spin_moved)
        if snaps and isinstance(self.slider, SnapSlider):
            scale = getattr(self, "_scale", 1)
            self.slider.set_snaps([int(round(v * scale)) for v in snaps])
        box.addWidget(self.slider)

    def _slider_moved(self, value):
        value = self.slider.value()  # may differ from the signal's value when the slider snapped
        self.control.setValue(value / float(self._scale) if self._scale != 1 else value)

    def _spin_moved(self, value):
        blocked = self.slider.blockSignals(True)
        self.slider.setValue(int(round(value * self._scale)))
        self.slider.blockSignals(blocked)

    def setEnabled(self, enabled):
        super().setEnabled(enabled)


# ---------------------------------------------------------------------------------------------- dropdown rows
class RoundedItemDelegate(QtWidgets.QStyledItemDelegate):
    """Paints list rows with a rounded highlight kept inside the row, optionally in each font's own typeface."""

    def __init__(self, parent=None, preview_fonts=False, row_height=30):
        super().__init__(parent)
        self.preview_fonts = preview_fonts
        self.row_height = row_height
        self._latin = {}

    def sizeHint(self, option, index):
        return QtCore.QSize(option.rect.width(), self.row_height)

    def _has_latin(self, family):
        if family not in self._latin:
            try:
                latin = getattr(QtGui.QFontDatabase, "Latin", None)
                if latin is None:
                    latin = QtGui.QFontDatabase.WritingSystem.Latin
                self._latin[family] = latin in QtGui.QFontDatabase().writingSystems(family)
            except Exception:
                self._latin[family] = True
        return self._latin[family]

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        rect = QtCore.QRectF(option.rect).adjusted(4, 2, -4, -2)
        painter.setClipRect(QtCore.QRectF(option.rect))
        state = option.state
        if state & QtWidgets.QStyle.State_Selected:
            fill = QtGui.QColor(47, 140, 255, 110)
        elif state & QtWidgets.QStyle.State_MouseOver:
            fill = QtGui.QColor(255, 255, 255, 26)
        else:
            fill = None
        if fill is not None:
            painter.setPen(Qt.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 7, 7)
        text = str(index.data(Qt.DisplayRole) or "")
        font = QtGui.QFont(option.font)
        if self.preview_fonts and self._has_latin(text):
            font = QtGui.QFont(text)
        font.setPixelSize(17 if self.preview_fonts else 14)
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#ffffff"))
        text_rect = rect.adjusted(10, 0, -10, 0)
        elided = QtGui.QFontMetrics(font).elidedText(text, Qt.ElideRight, int(text_rect.width()))
        painter.setClipRect(rect)
        painter.drawText(text_rect, int(Qt.AlignVCenter | Qt.AlignLeft), elided)
        painter.restore()


# ---------------------------------------------------------------------------------------------- colour picker
def _recent_path():
    return os.path.join(info.USER_PATH, "recent_colors.json")


def recent_colors():
    try:
        with open(_recent_path(), encoding="utf-8") as handle:
            return [c for c in json.load(handle) if isinstance(c, str) and QtGui.QColor(c).isValid()][:12]
    except (OSError, ValueError):
        return []


def remember_color(name):
    colors = [c for c in recent_colors() if c.lower() != name.lower()]
    colors.insert(0, name)
    try:
        os.makedirs(os.path.dirname(_recent_path()), exist_ok=True)
        with open(_recent_path(), "w", encoding="utf-8") as handle:
            json.dump(colors[:12], handle)
    except OSError:
        log.warning("Could not save recent colours", exc_info=True)


class SVSquare(QtWidgets.QWidget):
    """Saturation (left to right) and brightness (bottom to top) for the current hue."""
    changed = pyqtSignal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hue, self.sat, self.val = 0.0, 1.0, 1.0
        self.setMinimumSize(240, 150)
        self.setCursor(Qt.CrossCursor)

    def set_state(self, hue, sat, val):
        self.hue, self.sat, self.val = hue, sat, val
        self.update()

    def _inner(self):
        return QtCore.QRectF(self.rect()).adjusted(8, 8, -8, -8)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = self._inner()
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(rect, 9, 9)
        painter.setClipPath(clip)
        painter.fillRect(rect, QtGui.QColor.fromHsvF(min(self.hue, 0.9999), 1.0, 1.0))
        across = QtGui.QLinearGradient(rect.left(), 0, rect.right(), 0)
        across.setColorAt(0, QtGui.QColor(255, 255, 255))
        across.setColorAt(1, QtGui.QColor(255, 255, 255, 0))
        painter.fillRect(rect, across)
        down = QtGui.QLinearGradient(0, rect.top(), 0, rect.bottom())
        down.setColorAt(0, QtGui.QColor(0, 0, 0, 0))
        down.setColorAt(1, QtGui.QColor(0, 0, 0))
        painter.fillRect(rect, down)
        painter.setClipping(False)
        center = QtCore.QPointF(rect.left() + self.sat * rect.width(), rect.top() + (1.0 - self.val) * rect.height())
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 160), 4))
        painter.drawEllipse(center, 7, 7)
        painter.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2))
        painter.drawEllipse(center, 7, 7)

    def _from_pos(self, pos):
        rect = self._inner()
        sat = min(1.0, max(0.0, (pos.x() - rect.left()) / max(rect.width(), 1.0)))
        val = 1.0 - min(1.0, max(0.0, (pos.y() - rect.top()) / max(rect.height(), 1.0)))
        self.sat, self.val = sat, val
        self.update()
        self.changed.emit(sat, val)

    def mousePressEvent(self, event):
        self._from_pos(event.pos())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._from_pos(event.pos())


class HueBar(QtWidgets.QWidget):
    changed = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hue = 0.0
        self.setFixedHeight(20)
        self.setCursor(Qt.PointingHandCursor)

    def set_hue(self, hue):
        self.hue = hue
        self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = QtCore.QRectF(self.rect()).adjusted(1, 4, -1, -4)
        gradient = QtGui.QLinearGradient(rect.left(), 0, rect.right(), 0)
        for step in range(7):
            gradient.setColorAt(step / 6.0, QtGui.QColor.fromHsvF(min(step / 6.0, 0.9999), 1.0, 1.0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(rect, 6, 6)
        x = rect.left() + self.hue * rect.width()
        knob = QtCore.QPointF(x, self.rect().center().y())
        painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 160), 4))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(knob, 7, 7)
        painter.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2))
        painter.setBrush(QtGui.QColor.fromHsvF(min(self.hue, 0.9999), 1.0, 1.0))
        painter.drawEllipse(knob, 7, 7)

    def _from_pos(self, pos):
        rect = QtCore.QRectF(self.rect()).adjusted(1, 4, -1, -4)
        self.hue = min(1.0, max(0.0, (pos.x() - rect.left()) / max(rect.width(), 1.0)))
        self.update()
        self.changed.emit(self.hue)

    def mousePressEvent(self, event):
        self._from_pos(event.pos())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._from_pos(event.pos())


class _ScreenPicker(QtWidgets.QWidget):
    """A frozen copy of the screen: click anywhere on it to take that colour."""
    picked = pyqtSignal(QtGui.QColor)

    def __init__(self, screen):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self._shot = screen.grabWindow(0)
        self._image = self._shot.toImage()
        self._ratio = self._shot.devicePixelRatio() or 1.0
        self._point = QtCore.QPoint(0, 0)
        self.setGeometry(screen.geometry())
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)

    def _color_at(self, point):
        x = min(max(int(point.x() * self._ratio), 0), self._image.width() - 1)
        y = min(max(int(point.y() * self._ratio), 0), self._image.height() - 1)
        return self._image.pixelColor(x, y)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.drawPixmap(self.rect(), self._shot)
        color = self._color_at(self._point)
        box = QtCore.QRect(self._point.x() + 18, self._point.y() + 18, 92, 30)
        if box.right() > self.width():
            box.moveRight(self._point.x() - 18)
        if box.bottom() > self.height():
            box.moveBottom(self._point.y() - 18)
        painter.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2))
        painter.setBrush(QtGui.QColor(20, 25, 35, 235))
        painter.drawRoundedRect(box, 8, 8)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QtCore.QRect(box.left() + 6, box.top() + 6, 18, 18), 4, 4)
        painter.setPen(QtGui.QColor("#ffffff"))
        painter.drawText(QtCore.QRect(box.left() + 30, box.top(), 60, box.height()), int(Qt.AlignVCenter), color.name())

    def mouseMoveEvent(self, event):
        self._point = event.pos()
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.picked.emit(self._color_at(event.pos()))
        self.close()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()


class ColorPickerDialog(QtWidgets.QDialog):
    """Pick a colour from a square, a hue bar, presets and recent colours, or type a hex code."""

    STYLE = """
QDialog#colorPicker { background: #131a28; }
QDialog#colorPicker QLabel { color: #8ea0ba; font-size: 11px; background: transparent; }
QDialog#colorPicker QLabel#heading { color: #a9bddb; font-weight: 700; }
QDialog#colorPicker QLineEdit, QDialog#colorPicker QSpinBox { background: #0e1420; border: 1px solid #25314a;
    border-radius: 6px; padding: 5px 8px; color: #ffffff; min-height: 18px; }
QDialog#colorPicker QLineEdit:focus, QDialog#colorPicker QSpinBox:focus { border: 1px solid %(accent)s; }
QDialog#colorPicker QPushButton { background: #24304a; border: none; border-radius: 7px; padding: 7px 14px;
    color: #e3ebf7; }
QDialog#colorPicker QPushButton:hover { background: #2e3f61; }
QDialog#colorPicker QPushButton#primary { background: %(accent)s; color: #ffffff; font-weight: 700; }
QDialog#colorPicker QPushButton#primary:hover { background: #4a9dff; }
""" % {"accent": ACCENT}

    def __init__(self, initial, parent=None, title="Choose colour"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setObjectName("colorPicker")
        self.setStyleSheet(self.STYLE)
        self.setModal(True)
        self._old = QtGui.QColor(initial) if QtGui.QColor(initial).isValid() else QtGui.QColor("#ffffff")
        self._touched = False
        self._busy = False
        self._picker = None
        hue = self._old.hsvHueF()
        self.h = max(hue, 0.0)
        self.s, self.v = self._old.hsvSaturationF(), self._old.valueF()

        col = QtWidgets.QVBoxLayout(self)
        col.setContentsMargins(16, 16, 16, 14)
        col.setSpacing(10)
        self.square = SVSquare()
        self.square.changed.connect(self._on_square)
        col.addWidget(self.square, 1)
        self.bar = HueBar()
        self.bar.changed.connect(self._on_hue)
        col.addWidget(self.bar)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        self.preview = QtWidgets.QLabel()
        self.preview.setFixedSize(54, 36)
        row.addWidget(self.preview)
        self.hex_edit = QtWidgets.QLineEdit()
        self.hex_edit.setMaxLength(7)
        self.hex_edit.setPlaceholderText("#rrggbb")
        self.hex_edit.textEdited.connect(self._on_hex)
        row.addWidget(self.hex_edit, 1)
        eyedropper = QtWidgets.QPushButton("Pick from screen")
        eyedropper.setToolTip("Click anywhere on your screen to take that colour")
        eyedropper.clicked.connect(self._pick_from_screen)
        row.addWidget(eyedropper)
        col.addLayout(row)

        rgb = QtWidgets.QHBoxLayout()
        rgb.setSpacing(8)
        self.spins = []
        for letter in "RGB":
            label = QtWidgets.QLabel(letter)
            spin = QtWidgets.QSpinBox()
            spin.setRange(0, 255)
            spin.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
            spin.valueChanged.connect(self._on_rgb)
            rgb.addWidget(label)
            rgb.addWidget(spin, 1)
            self.spins.append(spin)
        col.addLayout(rgb)

        self.recent_row = self._swatch_section(col, "Recent", recent_colors())
        self._swatch_section(col, "Presets", PRESET_COLORS)

        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        cancel = QtWidgets.QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        ok = QtWidgets.QPushButton("Select")
        ok.setObjectName("primary")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        col.addLayout(buttons)
        self.resize(340, 520)
        self._refresh()

    def _swatch_section(self, col, title, colors):
        heading = QtWidgets.QLabel(title.upper())
        heading.setObjectName("heading")
        col.addWidget(heading)
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(6)
        for index, name in enumerate(colors):
            grid.addWidget(self._swatch(name), index // 12, index % 12)
        if not colors:
            empty = QtWidgets.QLabel("Colours you pick show up here")
            grid.addWidget(empty, 0, 0, 1, 12)
        col.addLayout(grid)
        return grid

    def _swatch(self, name):
        button = QtWidgets.QPushButton()
        button.setFixedSize(21, 21)
        button.setToolTip(name)
        button.setStyleSheet("QPushButton { background: %s; border: 1px solid rgba(255,255,255,50); border-radius: 6px;"
                             " padding: 0; } QPushButton:hover { border: 2px solid #ffffff; }" % name)
        button.clicked.connect(lambda _=False, n=name: self._set_color(QtGui.QColor(n)))
        return button

    # ------------------------------------------------------------------ state
    def color(self):
        if not self._touched:
            return QtGui.QColor(self._old)
        return QtGui.QColor.fromHsvF(min(self.h, 0.9999), self.s, self.v)

    def _refresh(self):
        """Push the current hue, saturation and value into every control."""
        self._busy = True
        try:
            color = QtGui.QColor.fromHsvF(min(self.h, 0.9999), self.s, self.v)
            self.square.set_state(self.h, self.s, self.v)
            self.bar.set_hue(self.h)
            if not self.hex_edit.hasFocus():
                self.hex_edit.setText(color.name())
            for spin, value in zip(self.spins, (color.red(), color.green(), color.blue())):
                spin.setValue(value)
            self.preview.setStyleSheet(
                "QLabel { border-radius: 8px; border: 1px solid rgba(255,255,255,60);"
                " background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 %s, stop:0.5 %s, stop:0.5 %s, stop:1 %s); }"
                % (self._old.name(), self._old.name(), color.name(), color.name()))
            self.preview.setToolTip("Left: before, right: now")
        finally:
            self._busy = False

    def _set_color(self, color):
        self._touched = True
        hue = color.hsvHueF()
        if hue >= 0:
            self.h = hue
        self.s, self.v = color.hsvSaturationF(), color.valueF()
        self._refresh()

    def _on_square(self, sat, val):
        self._touched = True
        self.s, self.v = sat, val
        self._refresh()

    def _on_hue(self, hue):
        self._touched = True
        self.h = hue
        self._refresh()

    def _on_hex(self, text):
        text = text.strip()
        if not text.startswith("#"):
            text = "#" + text
        color = QtGui.QColor(text)
        if len(text) == 7 and color.isValid():
            self._set_color(color)

    def _on_rgb(self, _value):
        if self._busy:
            return
        color = QtGui.QColor(self.spins[0].value(), self.spins[1].value(), self.spins[2].value())
        self._set_color(color)

    def _pick_from_screen(self):
        screen = self.screen() if hasattr(self, "screen") else QtWidgets.QApplication.primaryScreen()
        self.hide()
        QtWidgets.QApplication.processEvents()
        QtCore.QTimer.singleShot(150, lambda: self._start_picker(screen))

    def _start_picker(self, screen):
        self._picker = _ScreenPicker(screen)
        self._picker.picked.connect(self._set_color)
        self._picker.destroyed.connect(lambda *_: self.show())
        self._picker.showFullScreen()
        self._picker.activateWindow()

    def accept(self):
        remember_color(self.color().name())
        super().accept()

    @staticmethod
    def get_color(initial, parent=None, title="Choose colour"):
        dialog = ColorPickerDialog(initial, parent, title)
        if dialog.exec_() == QtWidgets.QDialog.Accepted:
            return dialog.color()
        return QtGui.QColor()
