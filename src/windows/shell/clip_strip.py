"""
 @file
 @brief Clip strip for the Colour workspace: every picture clip in timeline order, with a "Graded" badge.
        Click a clip to select it and jump to it; copy a grade from one clip and paste it onto others.
"""

import json

from qt_api import (QDockWidget, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem, QPushButton,
                    QSize, QTimer, QVBoxLayout, QWidget, Qt, QIcon, QPixmap, QPainter, QColor, QFont, QRectF)

from classes.app import get_app
from classes.logger import log
from classes.query import Clip
from themes.cosmic.tokens import t

GRADE_CLASSES = ("ColorGrade", "Hue", "Sharpen", "FilmGrain", "HslAdjust", "Vignette")


def _grade_effects(data):
    return [e for e in data.get("effects") or [] if isinstance(e, dict) and (
        e.get("class_name") in GRADE_CLASSES or e.get("ui-menu") in ("color-mask", "mask-preview"))]


def is_graded(data):
    return bool(_grade_effects(data) or data.get("color_mask"))


class ClipStrip(QWidget):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self.copied = None
        self._signature = None
        _ = get_app()._tr
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 8)
        layout.setSpacing(6)
        head = QHBoxLayout()
        self.summary = QLabel(self)
        self.summary.setStyleSheet("color: %s;" % t("text.faint"))
        head.addWidget(self.summary)
        head.addStretch(1)
        self.copy_button = QPushButton(_("Copy grade"), self)
        self.copy_button.setToolTip(_("Copy the selected clip's colour adjustments"))
        self.copy_button.clicked.connect(self.copy_grade)
        self.paste_button = QPushButton(_("Paste grade"), self)
        self.paste_button.setToolTip(_("Apply the copied adjustments to the selected clips"))
        self.paste_button.clicked.connect(self.paste_grade)
        self.paste_button.setEnabled(False)
        for button in (self.copy_button, self.paste_button):
            head.addWidget(button)
        layout.addLayout(head)
        self.list = QListWidget(self)
        self.list.setViewMode(QListView.IconMode)
        self.list.setFlow(QListView.LeftToRight)
        self.list.setWrapping(False)
        self.list.setMovement(QListView.Static)
        self.list.setIconSize(QSize(144, 81))
        self.list.setGridSize(QSize(160, 112))
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.list.itemClicked.connect(self._clicked)
        self.list.itemSelectionChanged.connect(self._selection_changed)
        layout.addWidget(self.list, 1)
        self.timer = QTimer(self)
        self.timer.setInterval(1200)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh(force=True)
        self.timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    # ---- data
    def _clips(self):
        timeline = getattr(self.window, "timeline", None)
        clips = []
        for clip in Clip.filter():
            try:
                if timeline is not None and not timeline._clip_has_visual(clip):
                    continue
            except Exception:    # pylint: disable=broad-except
                pass
            clips.append(clip)
        clips.sort(key=lambda c: (float(c.data.get("position", 0.0)), -int(c.data.get("layer", 0))))
        return clips

    def _icon(self, clip, graded):
        size = QSize(144, 81)
        pixmap = QPixmap(size)
        pixmap.fill(QColor(t("bg.field")))
        model = getattr(getattr(self.window, "files_model", None), "model", None)
        ids = getattr(getattr(self.window, "files_model", None), "model_ids", {})
        file_id = clip.data.get("file_id")
        if file_id not in ids:
            path = str((clip.data.get("reader") or {}).get("path") or "")
            try:
                from classes.query import File
                match = next((f for f in File.filter() if f.data.get("path") == path), None)
                file_id = match.id if match else file_id
            except Exception:    # pylint: disable=broad-except
                pass
        source = None
        if model is not None and file_id in ids and ids[file_id].isValid():
            icon = model.index(ids[file_id].row(), 0).data(Qt.DecorationRole)
            if isinstance(icon, QIcon) and not icon.isNull():
                source = icon.pixmap(size)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        if source is not None and not source.isNull():
            scaled = source.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            painter.drawPixmap((size.width() - scaled.width()) // 2, (size.height() - scaled.height()) // 2, scaled)
        if graded:
            badge = QRectF(size.width() - 52, 5, 46, 16)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#F2A65A"))
            painter.drawRoundedRect(badge, 3, 3)
            font = QFont(painter.font())
            font.setBold(True)
            font.setPointSizeF(7)
            painter.setFont(font)
            painter.setPen(QColor(t("bg.app")))
            painter.drawText(badge, Qt.AlignCenter, get_app()._tr("Graded"))
        painter.end()
        return QIcon(pixmap)

    def refresh(self, force=False):
        clips = self._clips()
        signature = tuple((c.id, round(float(c.data.get("position", 0.0)), 3), is_graded(c.data)) for c in clips)
        selected = set(getattr(self.window, "selected_clips", []) or [])
        if signature == self._signature and not force:
            self._sync_selection(selected)
            return
        self._signature = signature
        self.list.blockSignals(True)
        self.list.clear()
        graded = 0
        for number, clip in enumerate(clips, start=1):
            is_g = is_graded(clip.data)
            graded += 1 if is_g else 0
            title = clip.data.get("title") or (clip.data.get("reader") or {}).get("path", "").replace("\\", "/").split("/")[-1]
            item = QListWidgetItem(self._icon(clip, is_g), "%d  %s" % (number, title))
            item.setData(Qt.UserRole, clip.id)
            item.setToolTip(title)
            self.list.addItem(item)
        self.list.blockSignals(False)
        _ = get_app()._tr
        self.summary.setText(_("%(count)d on the timeline · %(graded)d graded") % {"count": len(clips), "graded": graded})
        self._sync_selection(selected)

    def _sync_selection(self, selected):
        self.list.blockSignals(True)
        for row in range(self.list.count()):
            item = self.list.item(row)
            item.setSelected(item.data(Qt.UserRole) in selected)
        self.list.blockSignals(False)

    # ---- interaction
    def _clicked(self, item):
        clip = Clip.get(id=item.data(Qt.UserRole))
        if clip is None:
            return
        try:
            fps = get_app().project.get("fps")
            frame = int(round(float(clip.data.get("position", 0.0)) * float(fps["num"]) / float(fps["den"]))) + 1
            self.window.SeekSignal.emit(frame, True)
        except Exception:    # pylint: disable=broad-except
            log.debug("Seek to clip failed", exc_info=True)

    def _selection_changed(self):
        ids = [item.data(Qt.UserRole) for item in self.list.selectedItems()]
        if not ids:
            return
        self.window.addSelection(ids[0], "clip", True)
        for clip_id in ids[1:]:
            self.window.addSelection(clip_id, "clip", False)

    def copy_grade(self):
        _ = get_app()._tr
        ids = list(getattr(self.window, "selected_clips", []) or [])
        clip = Clip.get(id=ids[0]) if ids else None
        if clip is None:
            self.summary.setText(_("Select a clip to copy its grade."))
            return
        if not is_graded(clip.data):
            self.summary.setText(_("That clip has no colour changes yet."))
            return
        self.copied = {"effects": json.loads(json.dumps(_grade_effects(clip.data))),
                      "color_mask": dict(clip.data.get("color_mask") or {})}
        self.paste_button.setEnabled(True)
        self.summary.setText(_("Grade copied. Select clips and press Paste grade."))

    def paste_grade(self):
        if not self.copied:
            return
        from windows.color_panel import ColorPanel
        for clip_id in list(getattr(self.window, "selected_clips", []) or []):
            clip = Clip.get(id=clip_id)
            if clip is None:
                continue
            before = json.loads(json.dumps(clip.data))
            effects = [e for e in clip.data.get("effects") or [] if e not in _grade_effects(clip.data)]
            for effect in self.copied["effects"]:
                copy = json.loads(json.dumps(effect))
                copy["id"] = get_app().project.generate_id()
                effects.append(copy)
            clip.data["effects"] = effects
            clip.data["color_mask"] = dict(self.copied["color_mask"])
            ColorPanel._send(clip, True, before)
        self.refresh(force=True)


def ensure_dock(window):
    dock = getattr(window, "dockClipStrip", None)
    if dock is None:
        dock = QDockWidget(get_app()._tr("Clips"), window)
        dock.setObjectName("dockClipStrip")
        dock.setWidget(ClipStrip(window, dock))
        dock.hide()
        window.dockClipStrip = dock
    return dock
