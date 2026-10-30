"""
 @file
 @brief "Templates" tab of the video side panel: title styles that drop onto the timeline

 Shows the same text styles as the thumbnail editor (the built-in TikTok-style ones and the ones the user saved,
 shared by all projects). Clicking one renders the title text in that style to a transparent picture, imports it
 into the project and puts it on the timeline at the playhead, ready to move and resize in the preview.
"""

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
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Search styles...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.refresh())
        col.addWidget(self.search)
        self.filter = QtWidgets.QComboBox()
        self.filter.addItems(["All styles", "Recently used", "My saved styles"])
        self.filter.currentIndexChanged.connect(lambda _i: self.refresh())
        col.addWidget(self.filter)
        self.gallery = QtWidgets.QListWidget()
        self.gallery.setViewMode(QtWidgets.QListView.IconMode)
        self.gallery.setIconSize(QtCore.QSize(100, 54))
        self.gallery.setGridSize(QtCore.QSize(114, 82))
        self.gallery.setResizeMode(QtWidgets.QListView.Adjust)
        self.gallery.setMovement(QtWidgets.QListView.Static)
        self.gallery.setWordWrap(True)
        self.gallery.itemClicked.connect(lambda item: self.add_title(item.data(Qt.UserRole)))
        col.addWidget(self.gallery, 1)
        picture = QtWidgets.QPushButton("Picture templates (Thumbnail mode)...")
        picture.clicked.connect(self.open_picture_templates)
        col.addWidget(picture)

    def showEvent(self, event):
        super().showEvent(event)
        self.templates = TemplateStore()    # pick up styles saved since last time
        self.refresh()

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
            self.window.statusBar().showMessage("Could not create the title picture.", 4000)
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
