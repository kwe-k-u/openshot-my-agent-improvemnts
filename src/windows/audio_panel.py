"""
 @file
 @brief "Audio" tab of the video side panel: auto captions, audio clean-up, silence cutting, beat-sync, ducking

 Every tool works on the clips of one timeline track (chosen in the "Source track" list) or on the clips
 selected on the timeline. Slow work (speech to text, filtering, beat detection) runs in a background
 thread; the timeline edits are made on the UI thread afterwards, each as one undo step.

 Captions are native text clips on their own "Captions" track, so they stay editable like any other text.
"""

import copy
import os
import threading
import uuid

import openshot
from qt_api import QtCore, QtGui, QtWidgets, QPointF, pyqtSignal

from classes import audio_tools, info
from classes.app import get_app
from classes.direct_text import (default_text, mark_caption_asset, new_text_clip, remove_unused_caption_assets,
                                 save_text_asset)
from classes.logger import log
from classes.query import Clip, File, Marker, Track
from windows.thumbnail_editor import TEXT_PRESETS, TemplateStore, load_brand_fonts

Qt = QtCore.Qt
CAPTIONS_LABEL = "Captions"
CLEANED_LABEL = "Cleaned audio"
LANGUAGES = [("Auto-detect", "auto"), ("English", "en"), ("French", "fr"), ("Spanish", "es"), ("Portuguese", "pt"),
             ("German", "de"), ("Italian", "it"), ("Arabic", "ar"), ("Swahili", "sw"), ("Yoruba", "yo"), ("Hausa", "ha")]


def native_caption_style(preset_style, width, height, words=""):
    """A native text-clip style (see classes/direct_text.py) from one of our text styles."""
    scale = min(width, height) / 1080.0
    style = default_text(width, height)
    style.update(
        text=words or "Caption", font_family=preset_style.get("family") or style["font_family"],
        font_bold=bool(preset_style.get("bold")), font_italic=bool(preset_style.get("italic")),
        font_size=max(16, round(min(width, height) * 0.07)), alignment="center", color=preset_style.get("color", "#ffffff"),
        stroke_width=min(12, round(preset_style.get("outline_width", 0) * scale * 0.6)),
        stroke=preset_style.get("outline_color", "#000000"),
        background=preset_style.get("box_color", "#00000000") if preset_style.get("box") else "#00000000",
        background_padding=12, background_corner=round(preset_style.get("box_radius", 0) * scale),
        width=round(width * 0.86), height=max(64, round(height / 8)))
    return style


def clip_path(data):
    file = File.get(id=data.get("file_id"))
    return file.absolute_path() if file and not (file.data.get("direct_text") or file.data.get("type") == "QtTextReader") else None


def clip_has_audio(data):
    reader = data.get("reader") or {}
    return bool(reader.get("has_audio")) and not data.get("direct_text")


def track_number_label(layer):
    numbers = sorted(t.data["number"] for t in Track.filter())
    if layer in numbers:
        track = Track.get(number=layer)
        label = (track.data.get("label") if track else "") or ""
        return "%s (Track %d)" % (label, numbers.index(layer) + 1) if label else "Track %d" % (numbers.index(layer) + 1)
    return "Track"


class _Job(QtCore.QObject):
    done = pyqtSignal(object, object)


class AudioPanel(QtWidgets.QWidget):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        load_brand_fonts()
        self.window = window
        self.templates = TemplateStore()
        self._jobs = set()
        self.on_complete = None    # callback(message, error) for the next finished job (used by the MCP tools)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        form = QtWidgets.QFormLayout()
        self.source = QtWidgets.QComboBox()
        self.source.setToolTip("The audio the tools below work on: all clips of one track, or the clips selected on the timeline")
        refresh = QtWidgets.QPushButton("Refresh")
        refresh.clicked.connect(self.refresh_sources)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.source, 1)
        row.addWidget(refresh)
        form.addRow("Source track", row)
        outer.addLayout(form)
        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        self.tabs = QtWidgets.QTabWidget()
        outer.addWidget(self.tabs, 1)
        outer.addWidget(self.status)
        # Each page scrolls, so the panel can get short (e.g. with Audio Levels below it) without overlapping
        self.tabs.addTab(self._scrolling(self._captions_page()), "Captions")
        self.tabs.addTab(self._scrolling(self._clean_page()), "Clean-up")
        self.tabs.addTab(self._scrolling(self._rhythm_page()), "Beat && silence")

    @staticmethod
    def _scrolling(page):
        area = QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QtWidgets.QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(page)
        return area

    # ---------------------------------------------------------------- pages
    def _captions_page(self):
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)
        self.model_combo = QtWidgets.QComboBox()
        self.language_combo = QtWidgets.QComboBox()
        for name, code in LANGUAGES:
            self.language_combo.addItem(name, code)
        self.style_combo = QtWidgets.QComboBox()
        self.words_spin = QtWidgets.QSpinBox()
        self.words_spin.setRange(1, 12)
        self.words_spin.setValue(5)
        self.words_spin.setToolTip("Most words shown at once")
        self.replace_check = QtWidgets.QCheckBox("Replace the captions already on the Captions track")
        self.replace_check.setChecked(True)
        create = QtWidgets.QPushButton("Create captions from the source track")
        create.clicked.connect(self.create_captions)
        restyle = QtWidgets.QPushButton("Apply this style to all captions")
        restyle.clicked.connect(self.restyle_captions)
        note = QtWidgets.QLabel("Captions are text clips on their own Captions track. Edit the words and style of each one like any text.")
        note.setWordWrap(True)
        form.addRow("Speech model", self.model_combo)
        form.addRow("Language", self.language_combo)
        self.style_combo.currentIndexChanged.connect(self._style_picked)
        edit_styles = QtWidgets.QPushButton("Edit...")
        edit_styles.setToolTip("Change caption styles or make your own: font, colours, outline, box, size and position")
        edit_styles.clicked.connect(self.edit_styles)
        style_row = QtWidgets.QHBoxLayout()
        style_row.addWidget(self.style_combo, 1)
        style_row.addWidget(edit_styles)
        form.addRow("Caption style", style_row)
        form.addRow("Words per line", self.words_spin)
        form.addRow(self.replace_check)
        form.addRow(create)
        form.addRow(restyle)
        form.addRow(note)
        return page

    def _clean_page(self):
        page = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(page)
        info_label = QtWidgets.QLabel("Makes a cleaned copy of the source audio on a Cleaned audio track.")
        info_label.setWordWrap(True)
        col.addWidget(info_label)
        self.mute_check = QtWidgets.QCheckBox("Mute the original clips")
        self.mute_check.setChecked(True)
        col.addWidget(self.mute_check)
        for text, tip, flt in (("Remove noise", "Hiss, hum and room noise", audio_tools.NOISE_FILTER),
                               ("Clean up voice", "Less noise and harshness, evener volume", audio_tools.VOICE_FILTER),
                               ("Match loudness (-14 LUFS)", "The level TikTok, Instagram and YouTube aim for", audio_tools.LOUDNESS_FILTER)):
            button = QtWidgets.QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, f=flt, t=text: self.clean_audio(f, t))
            col.addWidget(button)
        duck_box = QtWidgets.QGroupBox("Lower music when someone speaks")
        duck = QtWidgets.QFormLayout(duck_box)
        self.music_combo = QtWidgets.QComboBox()
        self.duck_spin = QtWidgets.QSpinBox()
        self.duck_spin.setRange(0, 100)
        self.duck_spin.setValue(25)
        self.duck_spin.setSuffix(" % volume")
        go = QtWidgets.QPushButton("Duck the music track (source track = voice)")
        go.clicked.connect(self.duck_music)
        duck.addRow("Music track", self.music_combo)
        duck.addRow("Lowered to", self.duck_spin)
        duck.addRow(go)
        col.addWidget(duck_box)
        col.addStretch(1)
        return page

    def _rhythm_page(self):
        page = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(page)
        beat_box = QtWidgets.QGroupBox("Beat-sync (source track = the music)")
        beat = QtWidgets.QFormLayout(beat_box)
        self.beats_spin = QtWidgets.QSpinBox()
        self.beats_spin.setRange(1, 16)
        self.beats_spin.setValue(2)
        self.beats_spin.setSuffix(" beats per cut")
        markers = QtWidgets.QPushButton("Add beat markers")
        markers.clicked.connect(self.add_beat_markers)
        cut = QtWidgets.QPushButton("Cut the selected clips to the beat")
        cut.setToolTip("Select the video clips on the timeline first. They are re-timed one after another on the beat.")
        cut.clicked.connect(self.cut_to_beat)
        beat.addRow(self.beats_spin)
        beat.addRow(markers)
        beat.addRow(cut)
        col.addWidget(beat_box)
        silence_box = QtWidgets.QGroupBox("Silence")
        silence = QtWidgets.QFormLayout(silence_box)
        self.silence_db = QtWidgets.QSpinBox()
        self.silence_db.setRange(-80, -10)
        self.silence_db.setValue(-35)
        self.silence_db.setSuffix(" dB")
        self.silence_len = QtWidgets.QDoubleSpinBox()
        self.silence_len.setRange(0.1, 5.0)
        self.silence_len.setSingleStep(0.1)
        self.silence_len.setValue(0.4)
        self.silence_len.setSuffix(" s")
        cut_silence = QtWidgets.QPushButton("Cut the silences out of the source clips")
        cut_silence.clicked.connect(self.cut_silences)
        silence.addRow("Quieter than", self.silence_db)
        silence.addRow("Longer than", self.silence_len)
        silence.addRow(cut_silence)
        col.addWidget(silence_box)
        col.addStretch(1)
        return page

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_sources()
        self.models()
        self.styles()

    # ---------------------------------------------------------------- sources
    def refresh_sources(self):
        groups = {}
        for clip in Clip.filter():
            if clip_has_audio(clip.data):
                groups.setdefault(clip.data["layer"], []).append(clip.data["id"])
        selected = [c for c in self.window.selected_ids("clip") if Clip.get(id=c) and clip_has_audio(Clip.get(id=c).data)]
        for combo in (self.source, self.music_combo):
            current = combo.currentData()
            combo.clear()
            if combo is self.source and selected:
                combo.addItem("Selected clips (%d)" % len(selected), ("selected", selected))
            for layer in sorted(groups, reverse=True):
                combo.addItem("%s - %d clip(s)" % (track_number_label(layer), len(groups[layer])), ("track", groups[layer]))
            if current is not None:
                index = combo.findData(current)
                if index >= 0:
                    combo.setCurrentIndex(index)

    def use_clips(self, clip_ids):
        """Make these clips the source (used when a script, not the user, picks the audio)."""
        self.source.insertItem(0, "Chosen clips (%d)" % len(clip_ids), ("custom", list(clip_ids)))
        self.source.setCurrentIndex(0)

    def use_layer(self, layer):
        for index in range(self.source.count()):
            entry = self.source.itemData(index)
            clip = Clip.get(id=entry[1][0]) if entry and entry[1] else None
            if entry and entry[0] == "track" and clip and clip.data["layer"] == layer:
                self.source.setCurrentIndex(index)
                return True
        return False

    def models(self):
        current = self.model_combo.currentText()
        self.model_combo.clear()
        models = audio_tools.whisper_models()
        self.model_combo.addItems(models or ["(no speech model found)"])
        if current in models:
            self.model_combo.setCurrentText(current)

    def styles(self):
        if self.style_combo.count():
            return
        self.reload_styles()

    def reload_styles(self):
        """Fill the style list: caption styles, your styles, then the picture editor's text styles."""
        from classes import caption_styles
        self.style_combo.blockSignals(True)
        try:
            self.style_combo.clear()
            last_group = None
            for entry in caption_styles.all_styles():
                if last_group is not None and entry["group"] != last_group:
                    self.style_combo.insertSeparator(self.style_combo.count())
                last_group = entry["group"]
                self.style_combo.addItem(entry["name"], entry["id"])
            index = self.style_combo.findData(caption_styles.selected_id())
            if index < 0:
                index = self.style_combo.findData(caption_styles.DEFAULT_ID)
            self.style_combo.setCurrentIndex(max(0, index))
        finally:
            self.style_combo.blockSignals(False)

    def _style_picked(self, _index):
        from classes import caption_styles
        style_id = self.style_combo.currentData()
        if style_id:
            caption_styles.set_selected(style_id)

    def edit_styles(self):
        from windows.caption_style_editor import CaptionStyleEditor
        self.styles()
        dialog = CaptionStyleEditor(self, self.window)
        dialog.exec_()
        self.reload_styles()

    def source_clips(self):
        """Clip data dicts of the chosen source, in timeline order."""
        entry = self.source.currentData()
        if not entry:
            self.say("There is no clip with audio to use. Add clips to the timeline first.")
            return []
        clips = [Clip.get(id=cid) for cid in entry[1]]
        data = [c.data for c in clips if c]
        return sorted(data, key=lambda d: d["position"])

    def say(self, text):
        self.status.setText(text)
        self.window.statusBar.showMessage(text, 6000)

    # ---------------------------------------------------------------- background work
    def run(self, label, work, then):
        self.say(label)
        job = _Job()
        self._jobs.add(job)

        def finish(result, error):
            self._jobs.discard(job)
            failure = error
            if error is not None:
                log.warning("Audio job failed: %s", error, exc_info=error)
                self.say("Failed: %s" % error)
            else:
                try:
                    then(result)
                except Exception as ex:    # pylint: disable=broad-except
                    log.warning("Audio job could not finish: %s", ex, exc_info=True)
                    self.say("Failed: %s" % ex)
                    failure = ex
            callback, self.on_complete = self.on_complete, None
            if callback:
                callback(self.status.text(), None if failure is None else str(failure))

        job.done.connect(finish)

        def target():
            try:
                result, error = work(), None
            except Exception as ex:    # pylint: disable=broad-except
                result, error = None, ex
            job.done.emit(result, error)

        threading.Thread(target=target, daemon=True, name="audio-job").start()

    class _Transaction:
        def __init__(self):
            self.updates = get_app().updates

        def __enter__(self):
            self.previous = self.updates.transaction_id
            self.updates.transaction_id = str(uuid.uuid4())

        def __exit__(self, *exc):
            self.updates.transaction_id = self.previous

    # ---------------------------------------------------------------- tracks
    def ensure_track(self, label):
        """The number of the track with this label, creating a new top track for it when needed."""
        for track in Track.filter():
            if track.data.get("label") == label:
                return track.data["number"]
        number = max([t.data["number"] for t in Track.filter()] + [0]) + 1000000
        track = Track()
        track.data = {"number": number, "y": 0, "label": label, "lock": False,
                      "track_type": {CAPTIONS_LABEL: "text", CLEANED_LABEL: "audio"}.get(label, "any")}
        track.save()
        return number

    # ---------------------------------------------------------------- captions
    def create_captions(self):
        clips = self.source_clips()
        model = self.model_combo.currentText()
        if not clips:
            return
        if model not in audio_tools.whisper_models():
            self.say("No speech model found in %s." % audio_tools.MODEL_FOLDER)
            return
        language = self.language_combo.currentData()
        jobs = [(clip_path(d), float(d["start"]), float(d["end"]) - float(d["start"]), float(d["position"])) for d in clips]
        jobs = [j for j in jobs if j[0]]

        def work():
            phrases = []
            for path, start, length, position in jobs:
                cues = audio_tools.transcribe(path, model, language, start, length)
                if cues is None:
                    raise RuntimeError("the speech filter could not run (see the log)")
                for cue in cues:
                    for a, b, text in audio_tools.split_caption(cue, self.words_spin.value()):
                        a, b = max(0.0, a), min(length, b)
                        if b - a > 0.05:
                            phrases.append((position + a, position + b, text))
            return phrases

        self.run("Listening to %d clip(s)... this takes a little under half the audio length." % len(jobs), work, self.add_caption_clips)

    def selected_style(self):
        """The chosen caption style (see classes/caption_styles.py)."""
        from classes import caption_styles
        self.styles()
        return caption_styles.get(self.style_combo.currentData() or caption_styles.selected_id())["style"]

    def add_caption_clips(self, phrases):
        if not phrases:
            self.say("No speech was found in that audio.")
            return
        project = get_app().project
        width, height = int(project.get("width")), int(project.get("height"))
        layer = self.ensure_track(CAPTIONS_LABEL)
        preset = self.selected_style()
        with self._Transaction():
            if self.replace_check.isChecked():
                replaced = set()
                for clip in Clip.filter(layer=layer):
                    replaced.add(clip.data.get("file_id"))
                    clip.delete()
                remove_unused_caption_assets(replaced)
            from classes import caption_styles
            for start, end, text in sorted(phrases):
                style = caption_styles.native_style(preset, width, height, text)
                data = new_text_clip(style, info.TITLE_PATH, start, layer, end - start)
                data["id"] = project.generate_id()
                data["caption"] = True
                caption_styles.place(data, preset)
                asset = save_text_asset(data["direct_text"])
                mark_caption_asset(asset)
                data["file_id"] = asset.id
                data["reader"] = copy.deepcopy(asset.data)
                self.window.timeline.update_clip_data(data, only_basic_props=False, ignore_reader=False)
        self.window.timeline.geometry.mark_dirty()
        self.window.timeline.update()
        self.say("Added %d captions on the Captions track." % len(phrases))

    def restyle_captions(self):
        layer = next((t.data["number"] for t in Track.filter() if t.data.get("label") == CAPTIONS_LABEL), None)
        clips = Clip.filter(layer=layer) if layer is not None else []
        if not clips:
            self.say("There are no captions yet.")
            return
        from classes import caption_styles
        project = get_app().project
        width, height = int(project.get("width")), int(project.get("height"))
        preset = self.selected_style()
        clip_ids = [clip.id for clip in clips]
        done_assets = set()
        with self._Transaction():
            for clip in clips:
                asset_id = clip.data.get("file_id")
                asset = File.get(id=asset_id)
                if asset is None or not asset.data.get("direct_text") or asset_id in done_assets:
                    continue
                done_assets.add(asset_id)
                style = copy.deepcopy(asset.data["direct_text"])
                new = caption_styles.native_style(preset, width, height, caption_styles.caption_words(style))
                for key in caption_styles.RESTYLE_KEYS + ("text", "caption_text"):
                    style[key] = new[key]
                save_text_asset(style, asset.id)
            # Then move every caption to where the style puts captions
            for clip_id in clip_ids:
                clip = Clip.get(id=clip_id)
                if clip is not None:
                    data = caption_styles.place(copy.deepcopy(clip.data), preset)
                    self.window.timeline.update_clip_data(data, only_basic_props=False, ignore_reader=True)
        self.say("Restyled %d captions." % len(clips))

    # ---------------------------------------------------------------- clean-up
    def clean_audio(self, audio_filter, label):
        clips = self.source_clips()
        jobs = [(d["id"], clip_path(d), float(d["start"]), float(d["end"]) - float(d["start"]), float(d["position"])) for d in clips]
        jobs = [j for j in jobs if j[1]]
        if not jobs:
            return
        folder = os.path.join(info.USER_PATH, "audio_edits")

        def work():
            made = []
            for cid, path, start, length, position in jobs:
                out = os.path.join(folder, "clean-%s.wav" % uuid.uuid4().hex[:8])
                if audio_tools.filter_audio(path, out, audio_filter, start, length):
                    made.append((cid, out, position, length))
            return made

        self.run("%s: processing %d clip(s)..." % (label, len(jobs)), work, self.place_cleaned)

    def place_cleaned(self, made):
        if not made:
            self.say("The audio could not be processed.")
            return
        layer = self.ensure_track(CLEANED_LABEL)
        with self._Transaction():
            for cid, path, position, length in made:
                self.window.files_model.add_files([path], quiet=True, prevent_image_seq=True, prevent_recent_folder=True)
                from windows.video_templates import find_file_for_path
                file = find_file_for_path(path)
                if file is None:
                    continue
                self.window.timeline.item_ids = []
                self.window.timeline.addClip(file.id, QPointF(position, 0), layer, call_manual_move=False)
                if self.mute_check.isChecked():
                    original = Clip.get(id=cid)
                    if original:
                        original.data["volume"] = {"Points": [{"co": {"X": 1, "Y": 0.0}, "interpolation": 1}]}
                        original.save()
        self.window.timeline.geometry.mark_dirty()
        self.window.timeline.update()
        self.say("Done. %d cleaned clip(s) are on the Cleaned audio track." % len(made))

    def duck_music(self):
        voice = self.source_clips()
        entry = self.music_combo.currentData()
        if not voice or not entry:
            self.say("Choose the voice track as the source and a music track.")
            return
        fps = get_app().project.get("fps")
        fps_value = float(fps["num"]) / float(fps["den"])
        jobs = [(clip_path(d), float(d["start"]), float(d["end"]) - float(d["start"]), float(d["position"])) for d in voice]
        jobs = [j for j in jobs if j[0]]
        low = self.duck_spin.value() / 100.0
        db, length = self.silence_db.value(), self.silence_len.value()

        def work():
            spans = []
            for path, start, total, position in jobs:
                spans += [(position + a, position + b) for a, b in audio_tools.speech_ranges(path, total, start, db, length)]
            return spans

        def then(spans):
            ramp = 0.2
            with self._Transaction():
                for cid in entry[1]:
                    clip = Clip.get(id=cid)
                    if not clip:
                        continue
                    pos, begin = float(clip.data["position"]), float(clip.data["start"])
                    end_t = pos + float(clip.data["end"]) - begin
                    points = [(1, 1.0)]
                    for a, b in spans:
                        if b < pos or a > end_t:
                            continue
                        a, b = max(a, pos) - pos, min(b, end_t) - pos
                        points += [(max(1, round((a - ramp) * fps_value) + 1), 1.0), (round(a * fps_value) + 1, low),
                                   (round(b * fps_value) + 1, low), (round((b + ramp) * fps_value) + 1, 1.0)]
                    ordered, last = [], 0
                    for frame, value in sorted(points):
                        if frame > last:
                            ordered.append({"co": {"X": frame, "Y": value}, "interpolation": 1})
                            last = frame
                    clip.data["volume"] = {"Points": ordered}
                    clip.save()
            self.say("Music lowered under %d spoken part(s)." % len(spans))

        self.run("Finding where the voice speaks...", work, then)

    # ---------------------------------------------------------------- beat and silence
    def add_beat_markers(self):
        clips = self.source_clips()
        if not clips:
            return

        def work():
            found = []
            for d in clips:
                path = clip_path(d)
                if path:
                    bpm, beats = audio_tools.detect_beats(path, float(d["start"]), float(d["end"]) - float(d["start"]))
                    found.append((bpm, [float(d["position"]) + b for b in beats]))
            return found

        def then(found):
            count = 0
            with self._Transaction():
                for _bpm, beats in found:
                    for position in beats:
                        marker = Marker()
                        marker.data = {"position": position, "icon": "blue.png", "vector": "blue"}
                        marker.save()
                        count += 1
            self.say("Added %d beat markers (about %.0f beats per minute)." % (count, found[0][0] if found else 0))

        self.run("Listening for the beat...", work, then)

    def cut_to_beat(self):
        music = self.source_clips()
        targets = [Clip.get(id=c) for c in self.window.selected_ids("clip")]
        targets = sorted((c for c in targets if c and c.data.get("layer") not in {m["layer"] for m in music}),
                         key=lambda c: c.data["position"])
        if not music or not targets:
            self.say("Choose the music as the source track and select the video clips to cut on the timeline.")
            return
        d = music[0]
        path = clip_path(d)
        per_cut = self.beats_spin.value()

        def work():
            return audio_tools.detect_beats(path, float(d["start"]), float(d["end"]) - float(d["start"]))

        def then(result):
            bpm, beats = result
            beats = [float(d["position"]) + b for b in beats]
            first = next((i for i, b in enumerate(beats) if b >= targets[0].data["position"] - 0.001), 0)
            used = 0
            with self._Transaction():
                for n, clip in enumerate(targets):
                    a, b = first + n * per_cut, first + (n + 1) * per_cut
                    if b >= len(beats):
                        break
                    length = beats[b] - beats[a]
                    start = float(clip.data["start"])
                    available = float(clip.data.get("duration", clip.data["end"])) - start
                    clip.data["position"] = beats[a]
                    clip.data["end"] = start + min(length, available if available > 0 else length)
                    clip.save()
                    used += 1
            self.window.timeline.geometry.mark_dirty()
            self.window.timeline.update()
            self.say("Cut %d clip(s) to %d-beat pieces (about %.0f bpm)." % (used, per_cut, bpm))

        self.run("Listening for the beat...", work, then)

    def cut_silences(self):
        clips = self.source_clips()
        if not clips:
            return
        db, length = self.silence_db.value(), self.silence_len.value()
        jobs = [(d, clip_path(d)) for d in clips if clip_path(d)]

        def work():
            return [(d, audio_tools.speech_ranges(path, float(d["end"]) - float(d["start"]), float(d["start"]), db, length))
                    for d, path in jobs]

        def then(results):
            removed = 0.0
            with self._Transaction():
                for d, ranges in results:
                    if not ranges:
                        continue
                    original = Clip.get(id=d["id"])
                    base_start, cursor = float(d["start"]), float(d["position"])
                    total = float(d["end"]) - base_start
                    removed += total - sum(b - a for a, b in ranges)
                    for index, (a, b) in enumerate(ranges):
                        if index == 0:
                            clip = original
                        else:
                            clip = Clip()
                            clip.data = copy.deepcopy(original.data)
                            clip.data.pop("id", None)
                        clip.data["start"], clip.data["end"], clip.data["position"] = base_start + a, base_start + b, cursor
                        clip.save()
                        cursor += b - a
            self.window.timeline.geometry.mark_dirty()
            self.window.timeline.update()
            self.say("Removed %.1f s of silence." % removed)

        self.run("Finding the silences...", work, then)
