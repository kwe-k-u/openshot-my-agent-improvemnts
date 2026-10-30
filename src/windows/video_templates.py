"""
 @file
 @brief "Templates" tab of the video side panel: title styles that drop onto the timeline

 Shows the same text styles as the thumbnail editor (the built-in TikTok-style ones and the ones the user saved,
 shared by all projects). Clicking one renders the title text in that style to a transparent picture, imports it
 into the project and puts it on the timeline at the playhead, ready to move and resize in the preview.
"""

import copy
import os
import re
import uuid

from qt_api import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt

from classes import info
from classes.app import get_app
from classes.logger import log
from classes.path_utils import media_paths_equal
from classes.query import File
from windows.thumbnail_editor import (ImageStore, TEXT_PRESETS, TemplateStore, load_brand_fonts,
                                      render_text_overlay, text_thumb_pixmap)


# ---- Video templates (CapCut style): a ready-made edit that the user's own clips and photos are poured into.
# Each template cuts the chosen media into `slots` pieces of `slot` seconds, adds a motion effect and a way
# of changing between pieces, and puts a title over the start.
VIDEO_TEMPLATES = [
    {"id": "quick-cuts", "name": "Quick Cuts", "slots": 6, "slot": 1.5, "overlap": 0.0, "effect": "zoom_in", "zoom": 0.12,
     "colors": ["#fe2c55", "#25f4ee"], "title": {"style": "builtin:tt-gold", "at": 0.0, "length": 2.0},
     "about": "Six fast cuts with a push-in on each"},
    {"id": "travel-fade", "name": "Travel Fade", "slots": 5, "slot": 3.0, "overlap": 0.8, "effect": "zoom_in", "zoom": 0.08,
     "colors": ["#f8973a", "#1204b5"], "title": {"style": "builtin:curved", "at": 0.3, "length": 2.7},
     "about": "Slow cross-fades with a gentle zoom and a curved title"},
    {"id": "zoom-out", "name": "Zoom Out Reveal", "slots": 4, "slot": 2.5, "overlap": 0.0, "effect": "zoom_out", "zoom": 0.2,
     "colors": ["#29a19c", "#3d5a80"], "title": {"style": "builtin:tt-label", "at": 0.0, "length": 2.5},
     "about": "Each clip starts close up and pulls back"},
    {"id": "slide-show", "name": "Slide Show", "slots": 5, "slot": 2.5, "overlap": 0.45, "effect": "slide", "zoom": 0.0,
     "colors": ["#f3a712", "#e4572e"], "title": {"style": "builtin:tt-gold", "at": 0.0, "length": 2.0},
     "about": "Clips slide in one after another"},
    {"id": "photo-burst", "name": "Photo Burst", "slots": 8, "slot": 0.9, "overlap": 0.0, "effect": "zoom_in", "zoom": 0.1,
     "colors": ["#c13584", "#f58529"], "title": None,
     "about": "Eight very quick shots, good for photos"},
]


def template_length(template):
    step = template["slot"] - template["overlap"]
    return template["slot"] + step * (template["slots"] - 1)


def template_icon(template, size=QtCore.QSize(100, 54)):
    """A small picture: one block per slot (alternating colours), a bar for the title."""
    pixmap = QtGui.QPixmap(size)
    pixmap.fill(QtGui.QColor("#262a33"))
    painter = QtGui.QPainter(pixmap)
    total, width, height = template_length(template), size.width() - 8, size.height()
    step = template["slot"] - template["overlap"]
    painter.setPen(QtCore.Qt.NoPen)
    for n in range(template["slots"]):
        painter.setBrush(QtGui.QColor(template["colors"][n % 2]))
        x = 4 + width * (n * step) / total
        painter.drawRect(QtCore.QRectF(x, 10 + (n % 2) * 14, width * template["slot"] / total, 22))
    if template["title"]:
        painter.setBrush(QtGui.QColor("#ffffff"))
        painter.drawRect(QtCore.QRectF(8, height - 12, width * 0.4, 5))
    painter.end()
    return pixmap


def _curve(points):
    """Keyframes for libopenshot: [(frame, value), ...] joined by straight lines."""
    return {"Points": [{"co": {"X": int(frame), "Y": float(value)}, "interpolation": 1} for frame, value in points]}


def clip_motion(template, fps, length):
    """Keyframed properties for one slot (fade-in, zoom or slide), as clip-data entries."""
    frames = max(2, int(round(length * fps)))
    data = {}
    overlap = int(round(template["overlap"] * fps))
    if overlap > 0 and template["effect"] != "slide":
        data["alpha"] = _curve([(1, 0.0), (1 + overlap, 1.0)])
    zoom = template["zoom"]
    if template["effect"] == "zoom_in":
        data["scale_x"] = _curve([(1, 1.0), (frames, 1.0 + zoom)])
        data["scale_y"] = _curve([(1, 1.0), (frames, 1.0 + zoom)])
    elif template["effect"] == "zoom_out":
        data["scale_x"] = _curve([(1, 1.0 + zoom), (frames, 1.0)])
        data["scale_y"] = _curve([(1, 1.0 + zoom), (frames, 1.0)])
    elif template["effect"] == "slide":
        move = max(2, overlap or int(0.4 * fps))
        data["location_x"] = _curve([(1, 1.0), (1 + move, 0.0)])
    return data


def apply_video_template(window, template, files, title_text, position=None):
    """Put `files` (cycled to fill the slots) on the timeline following `template`. One undo step.
    Returns the number of items created (0 if nothing could be added)."""
    from qt_api import QPointF
    from classes.query import Clip
    app = get_app()
    layers = window.top_unlocked_layers(3)
    if not files or not layers:
        return 0
    fps_info = app.project.get("fps")
    fps = float(fps_info["num"]) / float(fps_info["den"])
    if position is None:
        position = max(0, window.preview_thread.current_frame - 1) / fps
    media_layers = layers[1:3] if len(layers) >= 3 else layers[-1:] * 2
    text_layer = layers[0]
    step = template["slot"] - template["overlap"]
    previous_transaction, previous_ids = app.updates.transaction_id, window.timeline.item_ids
    app.updates.transaction_id = str(uuid.uuid4())
    window.timeline.item_ids = []
    created = []
    try:
        for n in range(template["slots"]):
            file = files[n % len(files)]
            item = window.timeline.addClip(file.id, QPointF(position + n * step, 0),
                                           media_layers[n % len(media_layers)], call_manual_move=False)
            if not item:
                continue
            clip = Clip.get(id=item["id"])
            data = clip.data
            source_start = float(data.get("start", 0.0))
            available = float(data.get("end", 0.0)) - source_start
            is_still = (data.get("reader") or {}).get("media_type") == "image" or available <= 0
            length = template["slot"] if is_still else min(template["slot"], max(available, 1.0 / fps))
            data["end"] = source_start + length
            data["scale"] = 0    # crop to fill the frame
            data.update(clip_motion(template, fps, length))
            clip.save()
            created.append(item["id"])
        title = template.get("title")
        if title and created:
            from windows.thumbnail_editor import TEXT_PRESETS, render_text_overlay
            preset = next((p for p in TEXT_PRESETS if p["id"] == title["style"]), TEXT_PRESETS[0])
            path = os.path.join(info.USER_PATH, "title_overlays", "%s-%s.png" % (template["id"], uuid.uuid4().hex[:8]))
            width = int(app.project.get("width") or 1920)
            if render_text_overlay(preset["style"], title_text or preset["sample"], True, width, path):
                item = window.add_picture_to_timeline(path, position + title["at"], text_layer, title["length"],
                                                      own_transaction=False)
                if item:
                    created.append(item["id"])
        if created:
            window.addSelection(created[0], "clip", clear_existing=True)
            window.timeline.geometry.mark_dirty()
            window.timeline.update()
    finally:
        app.updates.transaction_id = previous_transaction
        window.timeline.item_ids = previous_ids
    return len(created)


# ---- Templates made from the user's own timelines
MOTION_KEYS = ("alpha", "scale_x", "scale_y", "location_x", "location_y", "rotation", "shear_x", "shear_y",
               "volume", "scale", "gravity")


def _is_text(data):
    return bool(data.get("direct_text"))


def save_timeline_template(window, name, clip_ids=None):
    """Store the timing, motion and text of the timeline's clips (the selected ones, if any are given) as a
    template. Media clips become slots that other media is poured into; text clips stay editable text."""
    from classes.query import Clip
    clips = [Clip.get(id=c) for c in clip_ids] if clip_ids else Clip.filter()
    clips = [c for c in clips if c and not c.data.get("caption")]
    if not clips:
        return None
    t0 = min(float(c.data["position"]) for c in clips)
    ranks = {layer: n for n, layer in enumerate(sorted({c.data["layer"] for c in clips}))}
    items, total = [], 0.0
    for clip in sorted(clips, key=lambda c: (c.data["position"], c.data["layer"])):
        data = clip.data
        length = float(data["end"]) - float(data["start"])
        item = {"offset": float(data["position"]) - t0, "length": length, "rank": ranks[data["layer"]],
                "props": {k: copy.deepcopy(data[k]) for k in MOTION_KEYS if k in data}}
        if _is_text(data):
            item.update(kind="text", style=copy.deepcopy(data["direct_text"]))
        else:
            reader = data.get("reader") or {}
            item.update(kind="media", audio_only=bool(reader.get("has_audio")) and not reader.get("has_video", True),
                        still=reader.get("media_type") == "image")
        items.append(item)
        total = max(total, item["offset"] + length)
    return {"name": name, "items": items, "length": total, "ranks": len(ranks)}


def user_template_icon(entry, size=QtCore.QSize(100, 54)):
    pixmap = QtGui.QPixmap(size)
    pixmap.fill(QtGui.QColor("#262a33"))
    painter = QtGui.QPainter(pixmap)
    painter.setPen(QtCore.Qt.NoPen)
    total = max(entry.get("length", 1.0), 0.1)
    ranks = max(entry.get("ranks", 1), 1)
    band = (size.height() - 12) / ranks
    for item in entry["items"]:
        painter.setBrush(QtGui.QColor("#ffffff" if item["kind"] == "text" else ("#29a19c", "#f8973a")[item["rank"] % 2]))
        x = 4 + (size.width() - 8) * item["offset"] / total
        w = max(2.0, (size.width() - 8) * item["length"] / total - 1)
        painter.drawRect(QtCore.QRectF(x, 6 + (ranks - 1 - item["rank"]) * band, w, max(3.0, band - 2)))
    painter.end()
    return pixmap


def _layers_for(window, count):
    """`count` timeline tracks, lowest first: the top unlocked ones, plus new tracks if the timeline has too few."""
    from classes.query import Track
    layers = sorted(window.top_unlocked_layers(count))
    while len(layers) < count:
        number = max([t.data["number"] for t in Track.filter()] + [0]) + 1000000
        track = Track()
        track.data = {"number": number, "y": 0, "label": "", "lock": False}
        track.save()
        layers.append(number)
    return layers


def apply_user_template(window, entry, files, position=None):
    """Recreate a saved timeline: media slots filled with `files` in order (cycled), text clips as editable text."""
    import copy as _copy
    from qt_api import QPointF
    from classes.query import Clip
    from classes.direct_text import new_text_clip, save_text_asset
    app = get_app()
    project = app.project
    fps_info = project.get("fps")
    fps = float(fps_info["num"]) / float(fps_info["den"])
    if position is None:
        position = max(0, window.preview_thread.current_frame - 1) / fps
    layers = _layers_for(window, max(entry.get("ranks", 1), 1))
    media = [i for i in entry["items"] if i["kind"] == "media"]
    if media and not files:
        return 0
    previous_transaction, previous_ids = app.updates.transaction_id, window.timeline.item_ids
    app.updates.transaction_id = str(uuid.uuid4())
    window.timeline.item_ids = []
    created, slot = [], 0
    try:
        for item in entry["items"]:
            layer = layers[min(item["rank"], len(layers) - 1)]
            at = position + item["offset"]
            if item["kind"] == "media":
                file = files[slot % len(files)]
                slot += 1
                made = window.timeline.addClip(file.id, QPointF(at, 0), layer, call_manual_move=False)
                if not made:
                    continue
                clip = Clip.get(id=made["id"])
                data = clip.data
                begin = float(data.get("start", 0.0))
                available = float(data.get("end", 0.0)) - begin
                is_still = (data.get("reader") or {}).get("media_type") == "image" or available <= 0
                data["end"] = begin + (item["length"] if is_still else min(item["length"], max(available, 1.0 / fps)))
                data.update(_copy.deepcopy(item["props"]))
                clip.save()
                created.append(made["id"])
            else:
                data = new_text_clip(_copy.deepcopy(item["style"]), None, at, layer, item["length"])
                data["id"] = project.generate_id()
                data.update(_copy.deepcopy(item["props"]))
                asset = save_text_asset(data["direct_text"])
                data["file_id"] = asset.id
                data["reader"] = _copy.deepcopy(asset.data)
                window.timeline.update_clip_data(data, only_basic_props=False, ignore_reader=False)
                created.append(data["id"])
        if created:
            window.timeline.geometry.mark_dirty()
            window.timeline.update()
    finally:
        app.updates.transaction_id = previous_transaction
        window.timeline.item_ids = previous_ids
    return len(created)


class VideoTemplatesPanel(QtWidgets.QWidget):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        load_brand_fonts()
        self.window = window
        self.templates = TemplateStore()
        self.store = ImageStore()
        self.thumbs = {}
        self._built = False
        col = QtWidgets.QVBoxLayout(self)
        col.setContentsMargins(6, 6, 6, 6)
        hint = QtWidgets.QLabel("Click a title style to put it on the timeline at the playhead. "
                                "Move and resize it in the preview. Styles you save in Thumbnail mode show here too.")
        hint.setWordWrap(True)
        col.addWidget(hint)
        self.text_input = QtWidgets.QLineEdit("Your title")
        self.text_input.setPlaceholderText("Title text")
        self.text_input.setToolTip("The words used on the title you add")
        col.addWidget(self.text_input)
        self.tabs = QtWidgets.QTabWidget()
        col.addWidget(self.tabs, 1)
        self.video_list = QtWidgets.QListWidget()
        self.video_list.setViewMode(QtWidgets.QListView.IconMode)
        self.video_list.setIconSize(QtCore.QSize(100, 54))
        self.video_list.setGridSize(QtCore.QSize(120, 96))
        self.video_list.setResizeMode(QtWidgets.QListView.Adjust)
        self.video_list.setMovement(QtWidgets.QListView.Static)
        self.video_list.setWordWrap(True)
        self.video_list.itemClicked.connect(lambda item: self.use_video_template(item.data(Qt.UserRole)))
        self.video_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.video_list.customContextMenuRequested.connect(self.video_menu)
        video_page = QtWidgets.QWidget()
        video_col = QtWidgets.QVBoxLayout(video_page)
        video_col.setContentsMargins(0, 6, 0, 0)
        video_hint = QtWidgets.QLabel("Select your clips or photos in Project Files (in the order you want), "
                                      "then click a template. They are cut, moved and titled for you at the playhead. "
                                      "Everything stays editable on the timeline.")
        video_hint.setWordWrap(True)
        video_col.addWidget(video_hint)
        video_col.addWidget(self.video_list, 1)
        save_button = QtWidgets.QPushButton("Save my timeline as a template...")
        save_button.setToolTip("Saves the selected timeline clips (or all of them) with their timing, motion and text")
        save_button.clicked.connect(self.save_template)
        video_col.addWidget(save_button)
        self.tabs.addTab(video_page, "Video templates")
        title_page = QtWidgets.QWidget()
        title_col = QtWidgets.QVBoxLayout(title_page)
        title_col.setContentsMargins(0, 6, 0, 0)
        self.tabs.addTab(title_page, "Title styles")
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Search styles...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.refresh())
        title_col.addWidget(self.search)
        self.filter = QtWidgets.QComboBox()
        self.filter.addItems(["All styles", "Recently used", "My saved styles"])
        self.filter.currentIndexChanged.connect(lambda _i: self.refresh())
        title_col.addWidget(self.filter)
        self.gallery = QtWidgets.QListWidget()
        self.gallery.setViewMode(QtWidgets.QListView.IconMode)
        self.gallery.setIconSize(QtCore.QSize(100, 54))
        self.gallery.setGridSize(QtCore.QSize(114, 82))
        self.gallery.setResizeMode(QtWidgets.QListView.Adjust)
        self.gallery.setMovement(QtWidgets.QListView.Static)
        self.gallery.setWordWrap(True)
        self.gallery.itemClicked.connect(lambda item: self.add_title(item.data(Qt.UserRole)))
        title_col.addWidget(self.gallery, 1)
        picture = QtWidgets.QPushButton("Picture templates (Thumbnail mode)...")
        picture.clicked.connect(self.open_picture_templates)
        col.addWidget(picture)

    def refresh_video_templates(self):
        self.video_list.clear()
        for template in VIDEO_TEMPLATES:
            card = QtWidgets.QListWidgetItem("%s\n%d clips, %.0f s" % (template["name"], template["slots"], template_length(template)))
            card.setIcon(QtGui.QIcon(template_icon(template)))
            card.setToolTip(template["about"])
            card.setData(Qt.UserRole, template["id"])
            self.video_list.addItem(card)
        for entry in self.templates.entries("video"):
            slots = len([i for i in entry["items"] if i["kind"] == "media"])
            card = QtWidgets.QListWidgetItem("%s *\n%d clips, %.0f s" % (entry["name"], slots, entry["length"]))
            card.setIcon(QtGui.QIcon(user_template_icon(entry)))
            card.setToolTip("Saved from your timeline. Right-click to rename or delete.")
            card.setData(Qt.UserRole, entry["id"])
            self.video_list.addItem(card)

    def save_template(self):
        selected = [c for c in self.window.selected_ids("clip")]
        name, ok = QtWidgets.QInputDialog.getText(self, "Save timeline as template", "Template name",
                                                  text="My template %d" % (len(self.templates.entries("video")) + 1))
        if not ok or not name.strip():
            return
        entry = save_timeline_template(self.window, name.strip(), selected or None)
        if entry is None:
            self.window.statusBar.showMessage("There are no clips on the timeline to save.", 5000)
            return
        self.templates.add("video", entry)
        self.refresh_video_templates()
        self.window.statusBar.showMessage("Saved the template '%s' (%d items)." % (name.strip(), len(entry["items"])), 5000)

    def video_menu(self, pos):
        card = self.video_list.itemAt(pos)
        entry = self.templates.get("video", card.data(Qt.UserRole)) if card else None
        if entry is None:
            return
        menu = QtWidgets.QMenu(self)
        rename = menu.addAction("Rename...")
        delete = menu.addAction("Delete")
        chosen = menu.exec_(self.video_list.mapToGlobal(pos))
        if chosen is rename:
            name, ok = QtWidgets.QInputDialog.getText(self, "Rename template", "Name", text=entry["name"])
            if ok:
                self.templates.rename("video", entry["id"], name)
        elif chosen is delete:
            self.templates.delete("video", entry["id"])
        self.refresh_video_templates()

    def use_video_template(self, tid):
        template = next((t for t in VIDEO_TEMPLATES if t["id"] == tid), None)
        files = self.window.selected_files()
        entry = self.templates.get("video", tid)
        if entry is not None:
            if entry["items"] and any(i["kind"] == "media" for i in entry["items"]) and not files:
                self.window.statusBar.showMessage("Select your clips or photos in Project Files first, then click the template.", 6000)
                return
            added = apply_user_template(self.window, entry, files)
            self.window.statusBar.showMessage("Added %s: %d items on the timeline." % (entry["name"], added), 5000)
            return
        if template is None:
            return
        if not files:
            self.window.statusBar.showMessage("Select your clips or photos in Project Files first, then click a template.", 6000)
            return
        added = apply_video_template(self.window, template, files, self.text_input.text().strip())
        self.window.statusBar.showMessage(
            "Added %s: %d items on the timeline." % (template["name"], added) if added else "Could not add the template.", 5000)

    def showEvent(self, event):
        super().showEvent(event)
        self.templates = TemplateStore()    # pick up styles saved since last time
        self.refresh()
        self.refresh_video_templates()

    def entries(self):
        entries = [(p["id"], p["name"], p["tags"], p["style"], p["sample"], False) for p in TEXT_PRESETS]
        entries += [(e["id"], e["name"], "", e["style"], e.get("sample", "Aa Text"), True)
                    for e in self.templates.entries("text")]
        mode = self.filter.currentIndex()
        if mode == 1:
            order = self.templates.data["recent_text"]
            entries = sorted((e for e in entries if e[0] in order), key=lambda e: order.index(e[0]))
        elif mode == 2:
            entries = [e for e in entries if e[5]]
        query = self.search.text().strip().lower()
        if query:
            entries = [e for e in entries if query in (e[1] + " " + e[2]).lower()]
        return entries

    def refresh(self):
        self.gallery.clear()
        for tid, name, _tags, style, sample, is_user in self.entries():
            card = QtWidgets.QListWidgetItem(name + (" *" if is_user else ""))
            key = (tid, sample)
            if key not in self.thumbs:
                self.thumbs[key] = text_thumb_pixmap(style, sample, self.store)
            card.setIcon(QtGui.QIcon(self.thumbs[key]))
            card.setData(Qt.UserRole, tid)
            self.gallery.addItem(card)

    def find(self, tid):
        for entry in self.entries_all():
            if entry[0] == tid:
                return entry
        return None

    def entries_all(self):
        entries = [(p["id"], p["name"], p["tags"], p["style"], p["sample"], False) for p in TEXT_PRESETS]
        entries += [(e["id"], e["name"], "", e["style"], e.get("sample", "Aa Text"), True)
                    for e in self.templates.entries("text")]
        return entries

    def add_title(self, tid):
        found = self.find(tid)
        if found is None:
            return
        _tid, name, _tags, style, sample, is_user = found
        text = self.text_input.text().strip() or sample
        folder = os.path.join(info.USER_PATH, "title_overlays")
        slug = re.sub(r"[^a-z]+", "-", name.lower()).strip("-") or "title"
        path = os.path.join(folder, "%s-%s.png" % (slug, uuid.uuid4().hex[:8]))
        width = int(get_app().project.get("width") or 1920)
        if not render_text_overlay(style, text, not is_user, width, path):
            self.window.statusBar.showMessage("Could not create the title picture.", 4000)
            return
        self.templates.touch_recent(tid)
        if self.filter.currentIndex() == 1:
            self.refresh()
        self.window.add_picture_to_timeline(path)

    def open_picture_templates(self):
        self.window.set_ui_mode("thumbnail")
        editor = self.window.thumbnail_editor
        if editor is not None:
            editor.rail_group.button(editor._rail_names.index("Templates")).click()


def find_file_for_path(path):
    return next((f for f in File.filter() if media_paths_equal(f.data.get("path"), path)), None)
