"""
 @file
 @brief Export dialog additions: a preset sidebar (social, web, archive, audio), a "What to export" range
        (whole project, in to out, selected clips) and a live length / size estimate. The sidebar only drives the
        dialog's existing controls, so everything the dialog already does (validation, queue, advanced) still works.
"""

from qt_api import (QButtonGroup, QFrame, QLabel, QListWidget, QListWidgetItem, QRadioButton, QTimer,
                    QVBoxLayout, QWidget, Qt, QSize)

from classes.app import get_app
from classes.logger import log
from themes.cosmic.tokens import t

# (group, label, preset title in the Target list, note)
PRESETS = (
    ("Social", "Instagram Reels", "Instagram Reels", "MP4 · 9:16 vertical"),
    ("Social", "TikTok", "TikTok", "MP4 · 9:16 vertical"),
    ("Social", "YouTube Shorts", "YouTube Shorts", "MP4 · 9:16 vertical"),
    ("Social", "Instagram post", "Instagram", "MP4"),
    ("Social", "X / Twitter", "Twitter / X", "MP4 · 16:9"),
    ("Web", "YouTube HD", "YouTube", "MP4 · 16:9"),
    ("Web", "YouTube 4K", "YouTube (4K)", "MP4 · 3840 × 2160"),
    ("Web", "Vimeo", "Vimeo", "MP4 · 16:9"),
    ("General", "MP4 (H.264)", "MP4 (h.264)", "Plays everywhere"),
    ("Archive", "Master (ProRes)", "MOV (ProRes 422)", "Large, best for re-editing"),
    ("Audio", "Audio only (MP3)", "MP3 (audio only)", "Sound track only"),
)


class ExportSidebar(QFrame):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        _ = get_app()._tr
        self.setObjectName("shellExportSidebar")
        self.setMinimumWidth(240)
        self.setMaximumWidth(280)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 12, 0)
        layout.setSpacing(8)

        heading = QLabel(_("Presets"), self)
        heading.setObjectName("shellExportHeading")
        layout.addWidget(heading)
        self.list = QListWidget(self)
        self.list.setObjectName("shellExportPresets")
        self.list.setIconSize(QSize(1, 1))
        self.list.setSpacing(1)
        current_group = None
        for group, label, target, note in PRESETS:
            if group != current_group:
                current_group = group
                header = QListWidgetItem(_(group).upper())
                header.setFlags(Qt.NoItemFlags)
                header.setForeground(Qt.gray)
                self.list.addItem(header)
            item = QListWidgetItem("%s\n%s" % (_(label), _(note)))
            item.setData(Qt.UserRole, target)
            item.setSizeHint(QSize(220, 44))
            self.list.addItem(item)
        self.list.itemClicked.connect(self._picked)
        layout.addWidget(self.list, 1)

        range_heading = QLabel(_("What to export"), self)
        range_heading.setObjectName("shellExportHeading")
        layout.addWidget(range_heading)
        self.range_group = QButtonGroup(self)
        self.range_buttons = {}
        for key, label in (("all", _("Whole project")), ("inout", _("In to out")), ("selected", _("Selected clips"))):
            button = QRadioButton(label, self)
            self.range_group.addButton(button)
            self.range_buttons[key] = button
            button.toggled.connect(lambda on, k=key: on and self.apply_range(k))
            layout.addWidget(button)
        window = get_app().window
        viewer = getattr(getattr(window, "shell", None), "viewer", None)
        has_range = bool(viewer and viewer.range_seconds())
        self.range_buttons["inout"].setEnabled(has_range)
        if not has_range:
            self.range_buttons["inout"].setToolTip(_("Mark in (I) and out (O) in the viewer first"))
        self.range_buttons["selected"].setEnabled(bool(getattr(window, "selected_clips", [])))

        self.estimate = QLabel(self)
        self.estimate.setObjectName("shellExportEstimate")
        self.estimate.setWordWrap(True)
        layout.addWidget(self.estimate)

        self.range_key = "all"
        for spin in (dialog.txtFrameRateNum, dialog.txtFrameRateDen):
            spin.valueChanged.connect(lambda *_a: QTimer.singleShot(0, self.reapply_range))
        self.timer = QTimer(self)
        self.timer.setInterval(700)
        self.timer.timeout.connect(self.update_estimate)
        self.timer.start()
        self.update_estimate()
        if has_range:
            QTimer.singleShot(0, lambda: self.range_buttons["inout"].setChecked(True))

    # ---- presets
    def _picked(self, item):
        target = item.data(Qt.UserRole)
        if not target:
            return
        d = self.dialog
        try:
            _ = get_app()._tr
            names = (_(target), target)
            # Targets are grouped by project type ("All Formats", "Web", "Device"...): look in each
            order = [d.cboSimpleProjectType.currentIndex()] + [i for i in range(d.cboSimpleProjectType.count())
                                                               if i != d.cboSimpleProjectType.currentIndex()]
            for type_index in order:
                if d.cboSimpleProjectType.currentIndex() != type_index:
                    d.cboSimpleProjectType.setCurrentIndex(type_index)
                index = next((d.cboSimpleTarget.findText(n) for n in names if d.cboSimpleTarget.findText(n) >= 0), -1)
                if index >= 0:
                    d.cboSimpleTarget.setCurrentIndex(index)
                    break
            else:
                log.info("Export preset %s is not available here", target)
            QTimer.singleShot(0, self.reapply_range)
            self.update_estimate()
        except Exception:    # pylint: disable=broad-except
            log.error("Could not apply the export preset", exc_info=True)

    # ---- range
    def _export_frame(self, project_seconds):
        d = self.dialog
        fps = float(d.txtFrameRateNum.value()) / float(d.txtFrameRateDen.value() or 1)
        return int(round(project_seconds * fps)) + 1

    def reapply_range(self):
        if self.range_key != "all":
            self.apply_range(self.range_key)

    def apply_range(self, key):
        self.range_key = key
        d = self.dialog
        window = get_app().window
        try:
            if key == "all":
                d.updateFrameRate()
            elif key == "inout":
                rng = window.shell.viewer.range_seconds()
                if rng:
                    d.txtStartFrame.setValue(self._export_frame(rng[0]))
                    d.txtEndFrame.setValue(self._export_frame(rng[1]))
            elif key == "selected":
                from classes.query import Clip
                spans = []
                for clip_id in getattr(window, "selected_clips", []) or []:
                    clip = Clip.get(id=clip_id)
                    if clip:
                        start = float(clip.data.get("position", 0.0))
                        spans.append((start, start + float(clip.data.get("end", 0.0)) - float(clip.data.get("start", 0.0))))
                if spans:
                    d.txtStartFrame.setValue(self._export_frame(min(s for s, _e in spans)))
                    d.txtEndFrame.setValue(self._export_frame(max(e for _s, e in spans)))
        except Exception:    # pylint: disable=broad-except
            log.error("Could not set the export range", exc_info=True)
        self.update_estimate()

    # ---- estimate
    def update_estimate(self):
        d = self.dialog
        _ = get_app()._tr
        try:
            fps = float(d.txtFrameRateNum.value()) / float(d.txtFrameRateDen.value() or 1)
            frames = max(0, int(d.txtEndFrame.value()) - int(d.txtStartFrame.value()) + 1)
            seconds = frames / fps if fps else 0.0
            video_bits = float(d.convert_to_bytes(d.txtVideoBitRate.text()) or 0)
            audio_bits = float(d.convert_to_bytes(d.txtAudioBitrate.text()) or 0)
            size_mb = (video_bits + audio_bits) * seconds / 8.0 / 1000000.0
            size = ("%.0f MB" % size_mb) if size_mb >= 10 else ("%.1f MB" % size_mb)
            rate_text = d.txtVideoBitRate.text().lower()
            if frames <= 1:
                size_line = _("Nothing to export yet: this timeline is empty")
            elif any(word in rate_text for word in ("crf", "qp", "cqp")) or video_bits <= 0:
                # quality-based encoding: the size follows the picture, so there's no honest number to give
                size_line = _("Size depends on the picture (quality-based)")
            else:
                size_line = _("About %s (estimate)") % size
            text = _("%(len)s · %(w)d × %(h)d · %(fps)g fps") % {
                "len": "%d:%02d" % (int(seconds) // 60, int(seconds) % 60), "w": d.txtWidth.value(),
                "h": d.txtHeight.value(), "fps": round(fps, 3)} + "\n" + size_line
        except Exception:    # pylint: disable=broad-except
            text = ""
        if self.estimate.text() != text:
            self.estimate.setText(text)


def install(dialog):
    """Put the sidebar in a new first column of the dialog's grid."""
    try:
        layout = dialog.layout()
        items = []
        for index in reversed(range(layout.count())):
            position = layout.getItemPosition(index)
            items.append((layout.takeAt(index), position))
        rows = 1
        for item, (row, col, row_span, col_span) in reversed(items):
            layout.addItem(item, row, col + 1, row_span, col_span)
            rows = max(rows, row + row_span)
        dialog.shell_sidebar = ExportSidebar(dialog)
        layout.addWidget(dialog.shell_sidebar, 0, 0, rows, 1)
        layout.setColumnStretch(0, 0)
        layout.setColumnStretch(1, 1)
        dialog.resize(max(dialog.width(), 1040), max(dialog.height(), 720))
    except Exception:    # pylint: disable=broad-except
        log.error("Could not add the export sidebar", exc_info=True)
    try:
        from classes import smart_startup
        smart_startup.watch_export(dialog)
    except Exception:    # pylint: disable=broad-except
        log.error("Could not watch the export for smart startup", exc_info=True)
