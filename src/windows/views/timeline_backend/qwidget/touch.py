"""
 @file
 @brief Touch screen on the timeline: two fingers (or thumbs) pan the view, one finger works like the mouse

 Without this, Windows turns the first finger of a two-finger swipe into a mouse drag, which moves the playhead
 (or a clip) instead of the view. The timeline now takes touch itself:

 * two or more fingers: the timeline follows them, sideways through time and up / down through the tracks;
 * one finger: after a short moment (so a second finger can still land) it acts as the mouse, so tapping, dragging
   clips and moving the playhead by touch still work as before.
"""

from qt_api import QEvent, QMouseEvent, QPointF, QTimer, Qt

PAN_WAIT_MS = 90        # a second finger landing within this time makes it a two-finger pan, not a mouse press
MOVE_SLOP = 8.0         # a single finger moving this far before the wait ends starts the mouse drag at once
TOUCH_EVENTS = (QEvent.TouchBegin, QEvent.TouchUpdate, QEvent.TouchEnd, QEvent.TouchCancel)


def _centroid(points):
    x = sum(p.pos().x() for p in points) / len(points)
    y = sum(p.pos().y() for p in points) / len(points)
    return QPointF(x, y)


class TouchPanMixin:
    """Mixed into the timeline widget (before QWidget): call `_init_touch()` once."""

    def _init_touch(self):
        self.setAttribute(Qt.WA_AcceptTouchEvents, True)
        self._touch = None
        self._touch_mouse_down = False
        self._touch_timer = QTimer(self)
        self._touch_timer.setSingleShot(True)
        self._touch_timer.setInterval(PAN_WAIT_MS)
        self._touch_timer.timeout.connect(self._touch_start_mouse)

    def event(self, event):
        if event.type() in TOUCH_EVENTS and getattr(self, "_touch_timer", None) is not None:
            self._touch_event(event)
            event.accept()
            return True
        return super().event(event)

    # ------------------------------------------------------------------ touch sequence
    def _touch_event(self, event):
        kind = event.type()
        points = [p for p in event.touchPoints() if p.state() != Qt.TouchPointReleased]
        state = self._touch
        if kind == QEvent.TouchBegin or state is None:
            state = self._touch = {"mode": "pending", "start": QPointF(event.touchPoints()[0].pos()),
                                   "last": QPointF(event.touchPoints()[0].pos())}
            if len(points) >= 2:
                self._touch_begin_pan(points)
            else:
                self._touch_timer.start()
            if kind == QEvent.TouchBegin:
                return

        if kind in (QEvent.TouchEnd, QEvent.TouchCancel):
            self._touch_timer.stop()
            mode = state["mode"]
            if mode == "pending" and kind == QEvent.TouchEnd:
                # a quick tap: a click where the finger was
                self._touch_mouse("press", state["start"])
                self._touch_mouse("release", state["start"])
            elif mode == "mouse":
                self._touch_mouse("release", state["last"])
            self._touch = None
            return

        # TouchUpdate
        if state["mode"] == "pending":
            if len(points) >= 2:
                self._touch_timer.stop()
                self._touch_begin_pan(points)
                return
            if points:
                pos = QPointF(points[0].pos())
                moved = pos - state["start"]
                if abs(moved.x()) + abs(moved.y()) > MOVE_SLOP:
                    self._touch_timer.stop()
                    self._touch_start_mouse()
                    if self._touch is not None:
                        self._touch["last"] = pos
                        self._touch_mouse("move", pos)
            return
        if state["mode"] == "mouse":
            if points:
                pos = QPointF(points[0].pos())
                state["last"] = pos
                self._touch_mouse("move", pos)
            return
        if state["mode"] == "pan" and len(points) >= 2:
            centre = _centroid(points)
            delta = centre - state["pan_last"]
            state["pan_last"] = centre
            self._touch_pan_by(delta.x(), delta.y())

    def _touch_begin_pan(self, points):
        self._touch["mode"] = "pan"
        self._touch["pan_last"] = _centroid(points)
        self.is_auto_center = False

    def _touch_start_mouse(self):
        state = self._touch
        if state is None or state["mode"] != "pending":
            return
        state["mode"] = "mouse"
        self._touch_mouse("press", state["start"])

    def _touch_mouse(self, what, pos):
        """Hand a finger to the timeline's own mouse handling."""
        local = QPointF(pos)
        screen = QPointF(self.mapToGlobal(local.toPoint()))
        if what == "press":
            self._touch_mouse_down = True
            event = QMouseEvent(QEvent.MouseButtonPress, local, screen, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
            self.mousePressEvent(event)
        elif what == "move":
            event = QMouseEvent(QEvent.MouseMove, local, screen, Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
            self.mouseMoveEvent(event)
        else:
            event = QMouseEvent(QEvent.MouseButtonRelease, local, screen, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
            try:
                self.mouseReleaseEvent(event)
            finally:
                self._touch_mouse_down = False

    # ------------------------------------------------------------------ panning
    def _touch_pan_by(self, dx, dy):
        """The content follows the fingers: moving them right shows earlier time, down shows higher tracks."""
        if dx:
            self._scroll_view_by(-dx)
        if dy:
            self._scroll_tracks_by(-dy)

    def _scroll_tracks_by(self, pixels):
        pos = self.v_scrollbar_position
        view_h = float(pos[3] or 0.0)
        total_h = float(pos[2] or 0.0)
        if view_h <= 0.0 or total_h <= view_h:
            return False
        ratio = pos[1] - pos[0]
        top = max(0.0, min(pos[0] + pixels / total_h, 1.0 - ratio))
        if abs(top - pos[0]) < 1e-9:
            return False
        pos[0], pos[1] = top, top + ratio
        self.geometry.mark_dirty()
        self._update_scrollbar_handles()
        self.update()
        return True
