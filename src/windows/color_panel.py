"""
 @file
 @brief The "Color" tab of the studio side panel: looks and sliders that grade the selected clips

 It drives the Color Grade effect (the same one the clip's Look menu and the Properties panel use): a slider or a
 look creates the effect on a clip when it has none, and changes it when it has one. Dragging a slider shows the
 result live; letting go records one undo step.
"""

import json

from qt_api import QtCore, QtWidgets

from classes.app import get_app
from classes.color_presets import (COLOR_GRADE_CLASS_NAME, COLOR_PRESET_AUTO_CONTRAST, COLOR_PRESET_BOOST_COLOR,
                                   COLOR_PRESET_LIFT_SHADOWS, COLOR_PRESET_WARM_UP, is_color_grade_effect)
from classes.look_presets import set_effect_property_value
from classes.query import Clip

LOOKS = [("Auto contrast", COLOR_PRESET_AUTO_CONTRAST), ("Lift shadows", COLOR_PRESET_LIFT_SHADOWS),
         ("Warm up", COLOR_PRESET_WARM_UP), ("Boost color", COLOR_PRESET_BOOST_COLOR)]

# key, label, minimum, maximum, neutral value, what it does
SLIDERS = [
    ("exposure", "Exposure", -2.0, 2.0, 0.0, "Overall brightness"),
    ("contrast", "Contrast", -1.0, 1.0, 0.0, "Separation between darks and lights"),
    ("highlights", "Highlights", -1.0, 1.0, 0.0, "Bring the brightest parts down or up"),
    ("shadows", "Shadows", -1.0, 1.0, 0.0, "Lift or deepen the darkest parts"),
    ("temperature", "Temperature", -1.0, 1.0, 0.0, "Cooler (blue) to warmer (orange)"),
    ("tint", "Tint", -1.0, 1.0, 0.0, "Green to magenta"),
    ("saturation", "Saturation", 0.0, 2.0, 1.0, "How strong the colors are"),
    ("vibrance", "Vibrance", -1.0, 1.0, 0.0, "Boost dull colors more than strong ones"),
    ("mix", "Strength", 0.0, 1.0, 1.0, "How much of the grade is shown (0 = original)"),
]
SCALE = 100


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


class ColorPanel(QtWidgets.QWidget):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self._key = None            # which clips the sliders were last filled from
        self._filling = False
        self._originals = None      # clip data from before a drag, for the one undo step
        self._pending = {}
        self._flush = QtCore.QTimer(self)
        self._flush.setSingleShot(True)
        self._flush.setInterval(90)
        self._flush.timeout.connect(self._flush_live)
        self._watch = QtCore.QTimer(self)
        self._watch.setInterval(500)
        self._watch.timeout.connect(self._follow_selection)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        self.header = QtWidgets.QLabel()
        self.header.setWordWrap(True)
        outer.addWidget(self.header)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        body = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(body)
        col.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        looks = QtWidgets.QGroupBox("Looks")
        grid = QtWidgets.QGridLayout(looks)
        grid.setContentsMargins(8, 22, 8, 8)
        for number, (label, preset) in enumerate(LOOKS):
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(lambda _=False, p=preset: self.apply_look(p))
            grid.addWidget(button, number // 2, number % 2)
        col.addWidget(looks)

        sliders = QtWidgets.QGroupBox("Adjust")
        form = QtWidgets.QGridLayout(sliders)
        form.setContentsMargins(8, 22, 8, 8)
        self.sliders, self.labels = {}, {}
        for row, (key, label, low, high, neutral, tip) in enumerate(SLIDERS):
            slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
            slider.setRange(int(round(low * SCALE)), int(round(high * SCALE)))
            slider.setValue(int(round(neutral * SCALE)))
            slider.setToolTip(tip + " (double-click to reset)")
            value = QtWidgets.QLabel()
            value.setMinimumWidth(42)
            value.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            slider.valueChanged.connect(lambda v, k=key: self._moved(k, v))
            slider.sliderPressed.connect(self._begin_drag)
            slider.sliderReleased.connect(self._end_drag)
            slider.mouseDoubleClickEvent = lambda event, k=key, n=neutral: self._set_slider(k, n)
            form.addWidget(QtWidgets.QLabel(label), row, 0)
            form.addWidget(slider, row, 1)
            form.addWidget(value, row, 2)
            self.sliders[key], self.labels[key] = slider, value
        form.setColumnStretch(1, 1)
        col.addWidget(sliders)

        lut = QtWidgets.QGroupBox("LUT (a ready-made color look)")
        lut_col = QtWidgets.QGridLayout(lut)
        lut_col.setContentsMargins(8, 22, 8, 8)
        self.lut_label = QtWidgets.QLabel("None")
        self.lut_label.setWordWrap(True)
        load = QtWidgets.QPushButton("Load LUT...")
        load.clicked.connect(self.load_lut)
        clear = QtWidgets.QPushButton("Remove")
        clear.clicked.connect(lambda: self.set_lut(""))
        self.lut_strength = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.lut_strength.setRange(0, SCALE)
        self.lut_strength.setValue(SCALE)
        self.lut_strength.valueChanged.connect(lambda v: self._moved("lut_intensity", v))
        self.lut_strength.sliderPressed.connect(self._begin_drag)
        self.lut_strength.sliderReleased.connect(self._end_drag)
        lut_col.addWidget(self.lut_label, 0, 0, 1, 2)
        lut_col.addWidget(load, 1, 0)
        lut_col.addWidget(clear, 1, 1)
        lut_col.addWidget(QtWidgets.QLabel("LUT strength"), 2, 0)
        lut_col.addWidget(self.lut_strength, 2, 1)
        col.addWidget(lut)

        more = QtWidgets.QGroupBox("Whole project")
        more_col = QtWidgets.QVBoxLayout(more)
        more_col.setContentsMargins(8, 22, 8, 8)
        copy_all = QtWidgets.QPushButton("Use this grade on every clip")
        copy_all.setToolTip("Copies the grade of the first selected clip to all video clips on the timeline")
        copy_all.clicked.connect(self.copy_to_all)
        reset = QtWidgets.QPushButton("Reset grade (selected clips)")
        reset.clicked.connect(lambda: self.apply_look("none"))
        advanced = QtWidgets.QPushButton("Curves, wheels and scopes...")
        advanced.setToolTip("Opens the full Color Grade editor and the video scopes")
        advanced.clicked.connect(self.open_advanced)
        for button in (copy_all, reset, advanced):
            more_col.addWidget(button)
        col.addWidget(more)
        col.addStretch(1)
        self.refresh()

    # ---------------------------------------------------------------- clips
    def targets(self):
        timeline = getattr(self.window, "timeline", None)    # the tab is built before the timeline is
        found = []
        for clip_id in (self.window.selected_clips if timeline is not None else []):
            clip = Clip.get(id=clip_id)
            if clip and timeline._clip_has_visual(clip):
                found.append(clip)
        return found

    @staticmethod
    def grade_of(clip):
        for effect_json in clip.data.get("effects") or []:
            if is_color_grade_effect(effect_json):
                return effect_json
        return None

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

    def refresh(self):
        """Fill the sliders from the selected clip's grade (or neutral values when it has none)."""
        clips = self.targets()
        self._key = tuple(c.id for c in clips)
        grade = self.grade_of(clips[0]) if clips else None
        self._filling = True
        try:
            for key, _label, _low, _high, neutral, _tip in SLIDERS:
                self._show(key, effect_value(grade, key, neutral))
            self.lut_strength.setValue(int(round(effect_value(grade, "lut_intensity", 1.0) * SCALE)))
            lut = (grade or {}).get("lut_path") or ""
            self.lut_label.setText(lut.replace("\\", "/").split("/")[-1] if lut else "None")
            self.lut_label.setToolTip(lut)
        finally:
            self._filling = False
        if not clips:
            self.header.setText("Select a video clip or picture on the timeline to grade it.")
        elif len(clips) == 1:
            self.header.setText("Grading: %s" % (clips[0].data.get("title") or "clip"))
        else:
            self.header.setText("Grading %d clips together (showing the first one's values)." % len(clips))
        for widget in list(self.sliders.values()) + [self.lut_strength]:
            widget.setEnabled(bool(clips))

    def _show(self, key, value):
        slider = self.sliders[key]
        slider.setValue(int(round(value * SCALE)))
        self.labels[key].setText("%+.2f" % value if key not in ("saturation", "mix") else "%.2f" % value)

    def _set_slider(self, key, value):
        self.sliders[key].setValue(int(round(value * SCALE)))    # a change made without dragging records itself

    # ---------------------------------------------------------------- changing the grade
    def _begin_drag(self):
        self._originals = {c.id: json.loads(json.dumps(c.data)) for c in self.targets()}

    def _moved(self, key, raw):
        value = raw / float(SCALE)
        if key in self.labels:
            self.labels[key].setText("%+.2f" % value if key not in ("saturation", "mix") else "%.2f" % value)
        if self._filling:
            return
        self._pending[key] = value
        if self._originals is not None:        # being dragged: show it live, one undo step when let go
            if not self._flush.isActive():
                self._flush.start()
        else:                                  # a click, key press or wheel step: one step right away
            self._begin_drag()
            self._commit()

    def _flush_live(self):
        self._write(self._pending, record=False)

    def _end_drag(self):
        if self._originals is None:
            self._begin_drag()
        self._flush.stop()
        self._commit()

    def _commit(self):
        values, self._pending = dict(self._pending), {}
        originals, self._originals = self._originals or {}, None
        if not values:
            return
        self._write(values, record=True, originals=originals)

    def _write(self, values, record, originals=None, lut=None):
        timeline = self.window.timeline
        for clip in self.targets():
            if lut is not None and not originals:
                originals = {c.id: json.loads(json.dumps(c.data)) for c in self.targets()}
            before = (originals or {}).get(clip.id) or json.loads(json.dumps(clip.data))
            effect_json, _created = timeline._ensure_color_grade_effect(clip)
            if effect_json is None:
                continue
            for key, value in (values or {}).items():
                set_effect_property_value(effect_json, key, value)
            if lut is not None:
                effect_json["lut_path"] = lut
            self._update(clip, record, before)

    @staticmethod
    def _update(clip, record, before):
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

    def apply_look(self, preset):
        ids = [c.id for c in self.targets()]
        if ids:
            self.window.timeline.Color_Triggered(preset, ids)
        self.refresh()

    def load_lut(self):
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self, "Choose a LUT", "", "LUT files (*.cube *.3dl);;All files (*)")
        if path:
            self.set_lut(path)

    def set_lut(self, path):
        if not self.targets():
            return
        self._write({}, record=True, lut=path)
        self.refresh()

    def copy_to_all(self):
        clips = self.targets()
        grade = self.grade_of(clips[0]) if clips else None
        if grade is None:
            self.header.setText("The selected clip has no grade yet. Pick a look or move a slider first.")
            return
        timeline = self.window.timeline
        for clip in Clip.filter():
            if clip.id == clips[0].id or not timeline._clip_has_visual(clip):
                continue
            before = json.loads(json.dumps(clip.data))
            copy = json.loads(json.dumps(grade))
            copy["id"] = get_app().project.generate_id()
            effects = [e for e in clip.data.get("effects") or [] if not is_color_grade_effect(e)]
            effects.append(copy)
            clip.data["effects"] = effects
            self._update(clip, True, before)

    def open_advanced(self):
        ids = [c.id for c in self.targets()]
        if ids:
            self.window.timeline.Adjust_Colors_Triggered(ids)
