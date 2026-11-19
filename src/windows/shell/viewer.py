"""
 @file
 @brief Viewer bar: running timecode and length on the left, mark in / out around the transport,
        loop, volume and the viewer options on the right. In / out also limits loop playback and
        offers an "In to out" range in Export.
"""

from qt_api import (QAction, QHBoxLayout, QLabel, QObject, QShortcut, QKeySequence, QSlider, QTimer,
                    QToolButton, QWidget, Qt, QSize)

from classes.app import get_app
from classes.logger import log
from classes.time_parts import secondsToTime
from themes.cosmic.tokens import t
from . import icons


class ViewerBar(QObject):
    def __init__(self, window, shell):
        super().__init__(window)
        self.window, self.shell = window, shell
        _ = get_app()._tr
        self.in_frame = None
        self.out_frame = None
        window.shell_play_range = None

        # ---- timecode
        self.clock = QWidget(window)
        row = QHBoxLayout(self.clock)
        row.setContentsMargins(4, 0, 0, 0)
        row.setSpacing(6)
        self.timecode = QLabel("00:00:00:00", self.clock)
        self.timecode.setObjectName("shellTimecode")
        self.timecode.setToolTip(_("Playhead position (hours:minutes:seconds:frames)"))
        self.duration = QLabel("/ 00:00:00:00", self.clock)
        self.duration.setObjectName("shellDuration")
        row.addWidget(self.timecode)
        row.addWidget(self.duration)

        # ---- actions
        def make(name, text, tip, icon_name, slot, checkable=False):
            action = QAction(icons.icon(icon_name, t("text.muted"), t("accent.soft"), size=18), text, window)
            action.setObjectName(name)
            action.setToolTip(tip)
            action.setCheckable(checkable)
            action.triggered.connect(slot)
            setattr(window, name, action)
            return action

        self.actionMarkIn = make("actionMarkIn", _("Mark In"), _("Mark in at the playhead (I)"), "mark_in",
                                 lambda checked=False: self.mark_in())
        self.actionMarkOut = make("actionMarkOut", _("Mark Out"), _("Mark out at the playhead (O)"), "mark_out",
                                  lambda checked=False: self.mark_out())
        self.actionClearInOut = QAction(_("Clear In and Out"), window)
        self.actionClearInOut.setObjectName("actionClearInOut")
        self.actionClearInOut.setToolTip(_("Remove the in and out marks (Alt+X)"))
        self.actionClearInOut.triggered.connect(lambda checked=False: self.clear())
        window.actionClearInOut = self.actionClearInOut
        self.actionLoop = make("actionLoopPlayback", _("Loop"), _("Loop playback between in and out (or the whole project)"),
                               "loop", lambda checked=False: None, checkable=True)
        self.shortcuts = []
        for key, slot in (("I", self.mark_in), ("O", self.mark_out), ("Alt+X", self.clear)):
            shortcut = QShortcut(QKeySequence(key), window)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.activated.connect(slot)
            self.shortcuts.append(shortcut)

        # ---- volume
        self.volume = QWidget(window)
        row = QHBoxLayout(self.volume)
        row.setContentsMargins(6, 0, 6, 0)
        row.setSpacing(4)
        self.mute_button = QToolButton(self.volume)
        self.mute_button.setCheckable(True)
        self.mute_button.setAutoRaise(True)
        self.mute_button.setIcon(icons.icon("volume", t("text.muted"), t("text.muted"), size=16))
        self.mute_button.setToolTip(_("Mute the preview (export is not affected)"))
        self.mute_button.toggled.connect(self._mute_toggled)
        self.slider = QSlider(Qt.Horizontal, self.volume)
        self.slider.setObjectName("shellVolume")
        self.slider.setRange(0, 150)
        self.slider.setValue(100)
        self.slider.setFixedWidth(76)
        self.slider.setToolTip(_("Preview volume"))
        self.slider.valueChanged.connect(self._apply_volume)
        row.addWidget(self.mute_button)
        row.addWidget(self.slider)

        # ---- header row (replaces the dock title): viewer options live here, the bar below keeps the transport
        window.videoToolbar.clear()   # release the option widgets before they move into the header
        self.header = QWidget()
        self.header.setObjectName("shellViewerHeader")
        self.header.setAttribute(Qt.WA_StyledBackground, True)
        head = QHBoxLayout(self.header)
        head.setContentsMargins(12, 4, 8, 4)
        head.setSpacing(6)
        title = QLabel(_("Viewer"), self.header)
        title.setObjectName("shellViewerTitle")
        head.addWidget(title)
        head.addStretch(1)
        for name in ("previewQualityButton", "safeZonesButton", "snapAnglesCheck"):
            widget = getattr(window, name, None)
            if widget is not None:
                head.addWidget(widget)
                widget.setVisible(True)
        expand = getattr(window, "actionExpandVideo", None)
        if expand is not None:
            self.expand_button = QToolButton(self.header)
            self.expand_button.setObjectName("shellViewerExpand")
            self.expand_button.setDefaultAction(expand)
            self.expand_button.setIcon(icons.icon("fullscreen", t("text.muted"), t("accent.soft"), size=15))
            self.expand_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            head.addWidget(self.expand_button)

        self._last_frame = None
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh_duration)
        self.timer.start()

        # follow the playhead (wrap the window's callback so loop playback can jump back)
        original = window.movePlayhead

        def move_playhead(position_frames, _original=original):
            _original(position_frames)
            self.on_frame(position_frames)
        window.movePlayhead = move_playhead
        window.SeekSignal.connect(lambda frame, *_a: self.on_frame(frame, seeking=True))

    # ---- toolbar layout (used by the theme when it builds the viewer toolbar)
    def toolbar_settings(self, transport):
        window = self.window
        mid = [s for s in transport if not s.get("expand")]
        settings = [{"widget": self.clock}, {"expand": True}, {"action": self.actionMarkIn, "style": Qt.ToolButtonIconOnly}]
        settings += mid
        settings += [{"action": self.actionMarkOut, "style": Qt.ToolButtonIconOnly}, {"expand": True},
                     {"action": self.actionLoop, "style": Qt.ToolButtonIconOnly}, {"widget": self.volume}]
        return settings

    # ---- playhead
    def _fps(self):
        try:
            fps = get_app().project.get("fps")
            return int(fps["num"]), int(fps["den"] or 1)
        except Exception:    # pylint: disable=broad-except
            return 30, 1

    def _format(self, frame):
        num, den = self._fps()
        fps = float(num) / float(den)
        tt = secondsToTime(max(0.0, (max(1, int(frame)) - 1) / fps), num, den)
        return "%s:%s:%s:%s" % (tt["hour"], tt["min"], tt["sec"], tt["frame"])

    def current_frame(self):
        thread = getattr(self.window, "preview_thread", None)
        return int(getattr(thread, "current_frame", 1) or 1)

    def on_frame(self, frame, seeking=False):
        frame = int(frame or 1)
        if frame != self._last_frame:
            self._last_frame = frame
            self.timecode.setText(self._format(frame))
        if seeking or not self.actionLoop.isChecked():
            return
        out_frame = self.out_frame or self._last_project_frame()
        if out_frame and frame >= out_frame:
            QTimer.singleShot(0, lambda: self.window.SeekSignal.emit(self.in_frame or 1, True))

    def _last_project_frame(self):
        try:
            num, den = self._fps()
            return int(float(get_app().project.get("duration") or 0) * num / den)
        except Exception:    # pylint: disable=broad-except
            return None

    def refresh_duration(self):
        last = self._last_project_frame() or 1
        text = "/ " + self._format(last + 1)
        if self.duration.text() != text:
            self.duration.setText(text)

    # ---- in / out
    def mark_in(self):
        self.in_frame = self.current_frame()
        if self.out_frame and self.out_frame <= self.in_frame:
            self.out_frame = None
        self._publish()

    def mark_out(self):
        self.out_frame = self.current_frame()
        if self.in_frame and self.in_frame >= self.out_frame:
            self.in_frame = None
        self._publish()

    def clear(self):
        self.in_frame = self.out_frame = None
        self._publish()

    def range_seconds(self):
        """(start, end) of the in / out range in seconds, or None."""
        if not (self.in_frame or self.out_frame):
            return None
        num, den = self._fps()
        fps = float(num) / float(den)
        start = ((self.in_frame or 1) - 1) / fps
        end = ((self.out_frame or (self._last_project_frame() or 1)) - 1) / fps
        return start, end

    def _publish(self):
        rng = (self.in_frame, self.out_frame) if (self.in_frame or self.out_frame) else None
        self.window.shell_play_range = rng
        _ = get_app()._tr
        if rng:
            text = _("In %s · Out %s") % (self._format(self.in_frame) if self.in_frame else "—",
                                         self._format(self.out_frame) if self.out_frame else "—")
            self.window.statusBar.showMessage(text, 3000)
        timeline = getattr(self.window, "timeline", None)
        if timeline is not None:
            timeline.update()

    # ---- volume
    def _player(self):
        thread = getattr(self.window, "preview_thread", None)
        return getattr(thread, "player", None)

    def _apply_volume(self, value):
        player = self._player()
        if player is None:
            return
        try:
            player.Volume(0.0 if self.mute_button.isChecked() else value / 100.0)
        except Exception:    # pylint: disable=broad-except
            log.debug("Preview volume not supported", exc_info=True)

    def _mute_toggled(self, muted):
        self.mute_button.setIcon(icons.icon("mute" if muted else "volume",
                                            t("warning") if muted else t("text.muted"),
                                            t("warning") if muted else t("text.muted"), size=16))
        self._apply_volume(self.slider.value())
