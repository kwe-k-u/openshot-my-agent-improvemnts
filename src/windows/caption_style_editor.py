"""
 @file
 @brief Caption style editor: pick, change and save caption styles, with a live preview on the current frame.

 Built-in styles can be changed freely here; saving one makes a new style of yours. Your own styles save in place.
 "Use for captions" makes the style the one the Audio panel uses for new captions; "Apply to all captions" also
 restyles the captions already on the Captions track (one undo step).
"""

import os
import tempfile

from qt_api import QtCore, QtGui, QtWidgets

from classes import caption_styles
from classes.app import get_app
from classes.logger import log

Qt = QtCore.Qt
SAMPLE = "Your captions will look like this"
GROUPS = (("caption", "Caption styles"), ("yours", "Your styles"), ("text", "Text styles"))


class ColorButton(QtWidgets.QPushButton):
    """A swatch that opens a colour picker (with transparency)."""
    changed = QtCore.pyqtSignal()

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.title = title
        self.value = "#ffffffff"
        self.setFixedSize(54, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self.pick)

    def set_value(self, value):
        self.value = QtGui.QColor(value).name(QtGui.QColor.HexArgb) if QtGui.QColor(value).isValid() else "#ffffffff"
        color = QtGui.QColor(self.value)
        self.setToolTip("%s %s (%d%% opaque)" % (self.title, color.name(), round(color.alphaF() * 100)))
        if color.alpha() == 0:
            self.setText("None")
            self.setStyleSheet("QPushButton{border:1px dashed #2E3A50;border-radius:5px;background:transparent;"
                               "color:#8794A9;padding:0px;min-width:0px;}")
            return
        self.setText("")
        self.setStyleSheet("QPushButton{border:1px solid #2E3A50;border-radius:5px;padding:0px;min-width:0px;"
                           "background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 %s, stop:1 %s);}"
                           % (color.name(QtGui.QColor.HexArgb), QtGui.QColor(color.rgb()).name()))

    def pick(self):
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.value), self, self.title,
                                                QtWidgets.QColorDialog.ShowAlphaChannel)
        if color.isValid():
            self.set_value(color.name(QtGui.QColor.HexArgb))
            self.changed.emit()


class CaptionStyleEditor(QtWidgets.QDialog):
    def __init__(self, panel, parent=None):
        super().__init__(parent)
        self.panel = panel                      # the AudioPanel (applies styles to captions)
        self.setObjectName("captionStyleEditor")
        self.setWindowTitle("Caption styles")
        self.resize(980, 640)
        self.current = None                     # the style entry being edited
        self.dirty = False
        self._loading = False
        self._preview_dir = os.path.join(tempfile.gettempdir(), "openshot-caption-preview")
        self._render_timer = QtCore.QTimer(self, singleShot=True, interval=60, timeout=self.render_preview)
        self._build()
        self.reload(caption_styles.selected_id())

    # ---------------------------------------------------------------- layout
    def _build(self):
        root = QtWidgets.QHBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(14)

        left = QtWidgets.QVBoxLayout()
        self.list = QtWidgets.QListWidget()
        self.list.setMinimumWidth(220)
        self.list.currentItemChanged.connect(self._picked)
        left.addWidget(self.list, 1)
        buttons = QtWidgets.QGridLayout()
        self.new_button = QtWidgets.QPushButton("New")
        self.new_button.setToolTip("A new style of yours, starting from the one shown")
        self.new_button.clicked.connect(self.save_as_new)
        self.rename_button = QtWidgets.QPushButton("Rename")
        self.rename_button.clicked.connect(self.rename)
        self.delete_button = QtWidgets.QPushButton("Delete")
        self.delete_button.clicked.connect(self.delete)
        buttons.addWidget(self.new_button, 0, 0)
        buttons.addWidget(self.rename_button, 0, 1)
        buttons.addWidget(self.delete_button, 0, 2)
        left.addLayout(buttons)
        root.addLayout(left)

        right = QtWidgets.QVBoxLayout()
        self.title = QtWidgets.QLabel()
        self.title.setObjectName("captionStyleTitle")
        font = self.title.font()
        font.setPointSizeF(font.pointSizeF() + 3)
        font.setBold(True)
        self.title.setFont(font)
        right.addWidget(self.title)
        self.preview = QtWidgets.QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(420, 250)
        self.preview.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.preview.setStyleSheet("background:#0E131C;border:1px solid #263144;border-radius:6px;")
        right.addWidget(self.preview, 1)

        form_box = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(form_box)
        grid.setContentsMargins(0, 6, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        self.font_combo = QtWidgets.QFontComboBox()
        self.font_combo.currentFontChanged.connect(self._changed)
        self.bold = QtWidgets.QCheckBox("Bold")
        self.italic = QtWidgets.QCheckBox("Italic")
        self.upper = QtWidgets.QCheckBox("CAPITALS")
        for box in (self.bold, self.italic, self.upper):
            box.toggled.connect(self._changed)
        self.size = self._spin(2, 20, 0.1, " % of picture")
        self.size.setToolTip("Letter height, as a share of the picture's short side")
        self.spacing = self._spin(-5, 30, 0.5, " px")
        self.color = ColorButton("Text colour")
        self.stroke = ColorButton("Outline colour")
        self.stroke_width = self._spin(0, 30, 0.5, " px")
        self.background = ColorButton("Box colour")
        self.corner = self._spin(0, 120, 1, " px")
        self.padding = self._spin(0, 80, 1, " px")
        for button in (self.color, self.stroke, self.background):
            button.changed.connect(self._changed)
        self.position = QtWidgets.QComboBox()
        for label, value in (("Bottom", "bottom"), ("Middle", "middle"), ("Top", "top")):
            self.position.addItem(label, value)
        self.position.currentIndexChanged.connect(self._changed)
        self.offset = self._spin(-45, 45, 0.5, " % from edge")
        self.width_spin = self._spin(30, 100, 1, " % of width")
        self.align = QtWidgets.QComboBox()
        for label, value in (("Centre", "center"), ("Left", "left"), ("Right", "right")):
            self.align.addItem(label, value)
        self.align.currentIndexChanged.connect(self._changed)

        def row(r, label, *widgets, span=None):
            grid.addWidget(QtWidgets.QLabel(label), r, 0)
            line = QtWidgets.QHBoxLayout()
            line.setSpacing(8)
            for widget in widgets:
                if isinstance(widget, str):
                    tag = QtWidgets.QLabel(widget)
                    tag.setObjectName("captionStyleHint")
                    line.addWidget(tag)
                else:
                    line.addWidget(widget)
            line.addStretch(1)
            grid.addLayout(line, r, 1)

        row(0, "Font", self.font_combo, self.bold, self.italic, self.upper)
        row(1, "Size", self.size, "Letter spacing", self.spacing)
        row(2, "Text", self.color, "Outline", self.stroke, self.stroke_width)
        row(3, "Box", self.background, "Corners", self.corner, "Padding", self.padding)
        row(4, "Position", self.position, self.offset)
        row(5, "Lines", self.width_spin, "Align", self.align)
        grid.setColumnStretch(1, 1)
        right.addWidget(form_box)

        actions = QtWidgets.QHBoxLayout()
        self.save_button = QtWidgets.QPushButton("Save")
        self.save_button.clicked.connect(self.save)
        self.apply_button = QtWidgets.QPushButton("Apply to all captions")
        self.apply_button.setToolTip("Restyle the captions already on the Captions track (one undo step)")
        self.apply_button.clicked.connect(self.apply_all)
        self.use_button = QtWidgets.QPushButton("Use for new captions")
        self.use_button.setObjectName("shellPrimary")
        self.use_button.setDefault(True)
        self.use_button.clicked.connect(self.use)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.reject)
        # the theme pads buttons generously; leave room so the labels aren't cut off
        for button, text in ((self.save_button, "Save as a new style..."), (self.apply_button, None),
                             (self.use_button, None), (close, None)):
            bold = QtGui.QFont(button.font())
            bold.setBold(True)
            width = QtGui.QFontMetrics(bold).horizontalAdvance(text or button.text())
            button.setMinimumWidth(width + 60)
        actions.addWidget(self.save_button)
        actions.addStretch(1)
        actions.addWidget(self.apply_button)
        actions.addWidget(self.use_button)
        actions.addWidget(close)
        right.addLayout(actions)
        root.addLayout(right, 1)

    def _spin(self, low, high, step, suffix):
        spin = QtWidgets.QDoubleSpinBox()
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setDecimals(1 if step < 1 else 0)
        spin.setSuffix(suffix)
        spin.setKeyboardTracking(False)
        spin.valueChanged.connect(self._changed)
        return spin

    # ---------------------------------------------------------------- list
    def reload(self, select_id=None):
        self._loading = True
        self.list.clear()
        styles = caption_styles.all_styles()
        for group, heading in GROUPS:
            members = [s for s in styles if s["group"] == group]
            if not members and group != "yours":
                continue
            header = QtWidgets.QListWidgetItem(heading.upper())
            header.setFlags(Qt.NoItemFlags)
            font = header.font()
            font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
            font.setBold(True)
            header.setFont(font)
            self.list.addItem(header)
            if not members:
                hint = QtWidgets.QListWidgetItem("  Saved styles show up here")
                hint.setFlags(Qt.NoItemFlags)
                self.list.addItem(hint)
            for entry in members:
                item = QtWidgets.QListWidgetItem("  " + entry["name"])
                item.setData(Qt.UserRole, entry)
                self.list.addItem(item)
        self._loading = False
        target = select_id or caption_styles.selected_id()
        for index in range(self.list.count()):
            entry = self.list.item(index).data(Qt.UserRole)
            if entry and entry["id"] == target:
                self.list.setCurrentRow(index)
                return
        for index in range(self.list.count()):
            if self.list.item(index).data(Qt.UserRole):
                self.list.setCurrentRow(index)
                return

    def _picked(self, item, previous=None):
        if self._loading or item is None or not item.data(Qt.UserRole):
            return
        if self.dirty and previous is not None and previous.data(Qt.UserRole) and not self._confirm_discard():
            self.list.blockSignals(True)
            self.list.setCurrentItem(previous)
            self.list.blockSignals(False)
            return
        self.current = item.data(Qt.UserRole)
        self._show(self.current["style"])
        self.dirty = False
        self._update_buttons()

    def _confirm_discard(self):
        answer = QtWidgets.QMessageBox.question(
            self, "Caption styles", "Your changes to \"%s\" are not saved. Discard them?" % self.current["name"],
            QtWidgets.QMessageBox.Discard | QtWidgets.QMessageBox.Cancel, QtWidgets.QMessageBox.Cancel)
        return answer == QtWidgets.QMessageBox.Discard

    # ---------------------------------------------------------------- form <-> style
    def _show(self, style):
        s = caption_styles.complete(style)
        self._loading = True
        try:
            from classes.direct_text import default_font_family
            self.font_combo.setCurrentFont(QtGui.QFont(s["font_family"] or default_font_family()))
            self.bold.setChecked(bool(s["font_bold"]))
            self.italic.setChecked(bool(s["font_italic"]))
            self.upper.setChecked(bool(s["uppercase"]))
            self.size.setValue(float(s["size"]))
            self.spacing.setValue(float(s["letter_spacing"] or 0))
            self.color.set_value(s["color"])
            self.stroke.set_value(s["stroke"])
            self.stroke_width.setValue(float(s["stroke_width"] or 0))
            self.background.set_value(s["background"])
            self.corner.setValue(float(s["background_corner"] or 0))
            self.padding.setValue(float(s["background_padding"] or 0))
            self.position.setCurrentIndex(max(0, self.position.findData(s["position"])))
            self.offset.setValue(float(s["offset"] or 0))
            self.width_spin.setValue(float(s["width"]))
            self.align.setCurrentIndex(max(0, self.align.findData(s["alignment"])))
        finally:
            self._loading = False
        self._render_timer.start()

    def style(self):
        """The style as the form shows it now."""
        return caption_styles.complete({
            "font_family": self.font_combo.currentFont().family(), "font_bold": self.bold.isChecked(),
            "font_italic": self.italic.isChecked(), "uppercase": self.upper.isChecked(),
            "size": self.size.value(), "letter_spacing": self.spacing.value(),
            "color": self.color.value, "stroke": self.stroke.value, "stroke_width": self.stroke_width.value(),
            "background": self.background.value, "background_corner": self.corner.value(),
            "background_padding": self.padding.value(), "position": self.position.currentData(),
            "offset": self.offset.value(), "width": self.width_spin.value(), "alignment": self.align.currentData()})

    def _changed(self, *_args):
        if self._loading:
            return
        self.dirty = True
        self._update_buttons()
        self._render_timer.start()

    def _update_buttons(self):
        mine = bool(self.current) and not self.current["builtin"]
        name = self.current["name"] if self.current else ""
        self.title.setText(name + ("  (changed)" if self.dirty else ""))
        self.save_button.setText("Save" if mine else "Save as a new style...")
        self.save_button.setEnabled(self.dirty or not mine)
        self.rename_button.setEnabled(mine)
        self.delete_button.setEnabled(mine)

    # ---------------------------------------------------------------- preview
    def _background(self, size):
        """The frame under the playhead (or a plain dark picture) at the preview size."""
        canvas = QtGui.QImage(size, QtGui.QImage.Format_ARGB32_Premultiplied)
        painter = QtGui.QPainter(canvas)
        gradient = QtGui.QLinearGradient(0, 0, 0, size.height())
        gradient.setColorAt(0, QtGui.QColor("#3a4a63"))
        gradient.setColorAt(1, QtGui.QColor("#141b26"))
        painter.fillRect(canvas.rect(), gradient)
        try:
            frame = getattr(getattr(get_app().window, "videoPreview", None), "current_image", None)
            if frame is not None and not frame.isNull():
                scaled = frame.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                painter.drawImage((size.width() - scaled.width()) // 2, (size.height() - scaled.height()) // 2, scaled)
        except Exception:    # pylint: disable=broad-except
            pass
        painter.end()
        return canvas

    def _sample_words(self):
        try:
            from classes.query import Clip
            for clip in Clip.filter():
                if clip.data.get("caption"):
                    words = caption_styles.caption_words((clip.data.get("direct_text") or {}))
                    if words.strip():
                        return words
        except Exception:    # pylint: disable=broad-except
            pass
        return SAMPLE

    def render_preview(self):
        try:
            project = get_app().project
            width, height = int(project.get("width") or 1920), int(project.get("height") or 1080)
        except Exception:    # pylint: disable=broad-except
            width, height = 1920, 1080
        area = self.preview.size() - QtCore.QSize(12, 12)
        size = QtCore.QSize(width, height).scaled(area, Qt.KeepAspectRatio)
        if size.width() < 40 or size.height() < 40:
            return
        canvas = self._background(size)
        style = self.style()
        try:
            from classes.direct_text import fit_height, render_text
            native = fit_height(caption_styles.native_style(style, size.width(), size.height(),
                                                            self._sample_words()))
            text_image = QtGui.QImage(render_text(native, self._preview_dir))
            x, y = caption_styles.box_rect(style, size.width(), size.height(),
                                           text_image.width(), text_image.height())
            painter = QtGui.QPainter(canvas)
            painter.drawImage(int(round(x)), int(round(y)), text_image)
            painter.end()
        except Exception:    # pylint: disable=broad-except
            log.debug("Caption preview failed", exc_info=True)
        self.preview.setPixmap(QtGui.QPixmap.fromImage(canvas))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._render_timer.start()

    # ---------------------------------------------------------------- actions
    def save(self):
        if self.current and not self.current["builtin"]:
            caption_styles.save_user(self.current["name"], self.style(), self.current["id"])
            self.dirty = False
            self.reload(self.current["id"])
            self._refresh_panel()
            return True
        return self.save_as_new()

    def save_as_new(self):
        base = (self.current["name"].rstrip(" *") + " (mine)") if self.current else "My caption style"
        name, ok = QtWidgets.QInputDialog.getText(self, "New caption style", "Name:",
                                                  text=caption_styles.unique_name(base))
        if not ok or not name.strip():
            return False
        style_id = caption_styles.save_user(name, self.style())
        self.dirty = False
        self.reload(style_id)
        self._refresh_panel()
        return True

    def rename(self):
        if not self.current or self.current["builtin"]:
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "Rename caption style", "Name:", text=self.current["name"])
        if ok and name.strip():
            style = self.style() if self.dirty else self.current["style"]
            caption_styles.save_user(name, style, self.current["id"])
            self.dirty = False
            self.reload(self.current["id"])
            self._refresh_panel()

    def delete(self):
        if not self.current or self.current["builtin"]:
            return
        answer = QtWidgets.QMessageBox.question(self, "Delete caption style",
                                                "Delete \"%s\"? Captions already made keep their look." %
                                                self.current["name"])
        if answer != QtWidgets.QMessageBox.Yes:
            return
        caption_styles.delete_user(self.current["id"])
        self.dirty = False
        self.reload()
        self._refresh_panel()

    def _ensure_saved(self):
        """Changes have to be saved before they can be used for captions."""
        if not self.dirty:
            return True
        return self.save()

    def use(self):
        if not self.current or not self._ensure_saved():
            return
        caption_styles.set_selected(self.current["id"])
        self._refresh_panel()
        self.accept()

    def apply_all(self):
        if not self.current or not self._ensure_saved():
            return
        caption_styles.set_selected(self.current["id"])
        self._refresh_panel()
        if self.panel is not None:
            self.panel.restyle_captions()

    def _refresh_panel(self):
        if self.panel is not None and hasattr(self.panel, "reload_styles"):
            self.panel.reload_styles()

    def reject(self):
        if self.dirty and not self._confirm_discard():
            return
        super().reject()
