"""
 @file
 @brief Draw and edit masks on the video preview (squares and the pen tool)

 The editor sits on top of the VideoWidget.  While it is active it takes the mouse and keyboard, shows the clip's
 picture with everything outside the mask dimmed, and writes the mask to the project when a shape is finished or
 changed (see classes/shape_mask_ops.py).  Shapes are kept in 0..1 coordinates of the clip's own picture, so they
 follow the clip when it is moved, scaled or rotated.
"""

import copy
import math

from qt_api import Qt, QObject, QEvent, QPointF, QRectF, QPen, QBrush, QColor, QPainter, QPainterPath, QCursor
from qt_api import QApplication, QLineEdit, pyqtSignal, QFontMetrics

from classes.app import get_app
from classes.logger import log
from classes.query import Clip
from classes import shape_mask_ops as ops
from classes import shape_masks

HANDLE = 5.0            # handle half size (screen pixels)
PICK = 9.0              # how close the pointer must be to grab a handle
MIN_SIZE = 0.01         # smallest square (fraction of the picture)
FREEHAND_STEP = 9.0     # screen distance between points while drawing freehand
RECT_HANDLES = ("tl", "t", "tr", "r", "br", "b", "bl", "l")


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


class MaskEditor(QObject):
    """State machine for drawing masks.  `tool` is "rect", "pen" or None (editing what is there)."""

    changed = pyqtSignal()

    def __init__(self, widget):
        super().__init__(widget)
        self.vw = widget
        self.active = False
        self.clip_id = None
        self.effect_id = None
        self.mask = ops.empty_mask()
        self.tool = None
        self.sel = -1
        self.transform = None
        self.inverse = None
        self.size = (1.0, 1.0)
        # gestures in progress
        self.rect_start = None
        self.rect_now = None
        self.pen_points = []
        self.pen_down = None
        self.pen_free = False
        self.pen_cursor = None
        self.drag = None
        self._filter_installed = False

    # ------------------------------------------------------------------ session
    def start(self, clip_id, effect_id=None, tool=None):
        """Begin editing the mask of a clip (cut-out) or of one of its effects."""
        self.clip_id, self.effect_id = clip_id, effect_id
        self.mask = ops.get_mask(clip_id, effect_id) or ops.empty_mask()
        self.sel = len(self.mask["shapes"]) - 1 if self.mask["shapes"] else -1
        self.active = True
        self._geom_key = None
        self._cancel_gesture()
        self.tool = tool
        self._install_filter(True)
        self._cursor()
        self.vw.update()
        self.changed.emit()

    def stop(self):
        if not self.active:
            return
        self._cancel_gesture()
        self.active = False
        self.tool = None
        self._install_filter(False)
        self.vw.unsetCursor()
        self.vw.update()
        self.changed.emit()

    def set_tool(self, tool):
        self._cancel_gesture()
        self.tool = tool
        if tool:
            self.sel = -1
        self._cursor()
        self.vw.update()
        self.changed.emit()

    def set_feather(self, value):
        self.mask["feather"] = float(value)
        self.commit()

    def set_invert(self, value):
        self.mask["invert"] = bool(value)
        self.commit()

    def delete_selected(self):
        if 0 <= self.sel < len(self.mask["shapes"]):
            del self.mask["shapes"][self.sel]
            self.sel = len(self.mask["shapes"]) - 1
            self.commit()
            self.vw.update()

    def remove_mask(self):
        self.mask["shapes"] = []
        self.sel = -1
        self._cancel_gesture()
        self.commit()
        self.vw.update()

    def commit(self):
        """Save the mask to the project."""
        self._geom_key = None
        try:
            ops.apply_mask(self.clip_id, self.effect_id, self.mask)
        except Exception:
            log.error("Could not save the mask", exc_info=True)
        # a cut-out mask that was just removed (or created) changes which effect the target is
        self.changed.emit()

    def _cancel_gesture(self):
        self.rect_start = self.rect_now = None
        self.pen_points = []
        self.pen_down = None
        self.pen_free = False
        self.pen_cursor = None
        self.drag = None

    def _cursor(self):
        if self.active and self.tool:
            self.vw.setCursor(QCursor(Qt.CrossCursor))
        else:
            self.vw.unsetCursor()

    # ------------------------------------------------------------------ geometry
    def invalidate(self):
        """Forget the cached clip placement (a new frame was shown, or the clip changed)."""
        self._geom_key = None

    def _geometry(self):
        vw = self.vw
        # Placement only changes with a new frame (VideoWidget.present invalidates), the widget size or pan/zoom
        key = (self.clip_id, vw.width(), vw.height(), getattr(vw, "zoom", 1.0),
               getattr(vw, "pan_x", 0.0), getattr(vw, "pan_y", 0.0))
        if key == getattr(self, "_geom_key", None) and self.transform is not None:
            return True
        try:
            clip = Clip.get(id=self.clip_id)
            obj = get_app().window.timeline_sync.timeline.GetClip(self.clip_id)
            if not clip or not obj:
                return False
            fps = get_app().project.get("fps")
            fps_float = float(fps["num"]) / float(fps["den"])
            viewport = vw.centeredViewport(vw.width(), vw.height())
            frame = vw._get_clip_frame_number(clip, fps_float)
            rect, props = vw._clip_rect(clip, obj, viewport, frame)
            transform = vw._build_clip_transform(rect.x(), rect.y(), rect.width(), rect.height(), props)[0]
            inverse, ok = transform.inverted()
            if not ok:
                return False
            self.transform, self.inverse = transform, inverse
            self.size = (max(rect.width(), 1e-6), max(rect.height(), 1e-6))
            self._geom_key = key
            return True
        except Exception:
            log.debug("Mask editor geometry failed", exc_info=True)
            return False

    def to_screen(self, nx, ny):
        return self.transform.map(QPointF(nx * self.size[0], ny * self.size[1]))

    def to_norm(self, pos):
        local = self.inverse.map(QPointF(pos))
        return local.x() / self.size[0], local.y() / self.size[1]

    @staticmethod
    def _dist(a, b):
        return math.hypot(a.x() - b.x(), a.y() - b.y())

    # ------------------------------------------------------------------ shape helpers
    def _selected(self):
        if 0 <= self.sel < len(self.mask["shapes"]):
            return self.mask["shapes"][self.sel]
        return None

    @staticmethod
    def _rect_handle_points(shape):
        x, y, w, h = shape["x"], shape["y"], shape["w"], shape["h"]
        return {"tl": (x, y), "t": (x + w / 2, y), "tr": (x + w, y), "r": (x + w, y + h / 2),
                "br": (x + w, y + h), "b": (x + w / 2, y + h), "bl": (x, y + h), "l": (x, y + h / 2)}

    def _hit_handle(self, shape, pos):
        """Handle of the selected shape under `pos`: ("rect", name) or ("point", index)."""
        if shape is None:
            return None
        if shape["type"] == "rect":
            for name, (nx, ny) in self._rect_handle_points(shape).items():
                if self._dist(self.to_screen(nx, ny), pos) <= PICK:
                    return ("rect", name)
        else:
            for index, (nx, ny) in enumerate(shape["points"]):
                if self._dist(self.to_screen(nx, ny), pos) <= PICK:
                    return ("point", index)
        return None

    def _hit_edge(self, shape, pos):
        """For pen shapes: index where a new point would go if the pointer is on an edge."""
        pts = shape["points"]
        count = len(pts)
        for i in range(count):
            a = self.to_screen(*pts[i])
            b = self.to_screen(*pts[(i + 1) % count])
            dx, dy = b.x() - a.x(), b.y() - a.y()
            length = dx * dx + dy * dy
            if length < 1e-6:
                continue
            t = _clamp(((pos.x() - a.x()) * dx + (pos.y() - a.y()) * dy) / length)
            closest = QPointF(a.x() + t * dx, a.y() + t * dy)
            if self._dist(closest, pos) <= 6.0:
                return i + 1
        return None

    def _shape_at(self, nx, ny):
        for index in range(len(self.mask["shapes"]) - 1, -1, -1):
            path = shape_masks.shape_path(self.mask["shapes"][index], 1.0, 1.0)
            if path.contains(QPointF(nx, ny)):
                return index
        return -1

    # ------------------------------------------------------------------ finishing shapes
    def _finish_rect(self):
        if self.rect_start is None or self.rect_now is None:
            return
        x0, y0 = self.rect_start
        x1, y1 = self.rect_now
        shape = {"type": "rect", "x": min(x0, x1), "y": min(y0, y1), "w": abs(x1 - x0), "h": abs(y1 - y0), "corner": 0}
        self.rect_start = self.rect_now = None
        if shape["w"] >= MIN_SIZE and shape["h"] >= MIN_SIZE:
            self.mask["shapes"].append(shape)
            self.sel = len(self.mask["shapes"]) - 1
            self.tool = None
            self._cursor()
            self.commit()

    def _finish_pen(self, smooth=False):
        points = [list(p) for p in self.pen_points]
        self.pen_points = []
        self.pen_down = None
        self.pen_free = False
        self.pen_cursor = None
        if len(points) >= 3:
            self.mask["shapes"].append({"type": "pen", "points": points, "smooth": bool(smooth)})
            self.sel = len(self.mask["shapes"]) - 1
            self.tool = None
            self._cursor()
            self.commit()
        self.vw.update()

    # ------------------------------------------------------------------ mouse
    def handle_press(self, event):
        if not self.active or not self._geometry():
            return False
        pos = event.pos()
        nx, ny = self.to_norm(pos)
        nxc, nyc = _clamp(nx), _clamp(ny)
        if event.button() == Qt.RightButton:
            shape = self._selected()
            hit = self._hit_handle(shape, pos)
            if hit and hit[0] == "point" and len(shape["points"]) > 3:
                del shape["points"][hit[1]]
                self.commit()
                self.vw.update()
            return True
        if event.button() != Qt.LeftButton:
            return True

        if self.tool == "rect":
            self.rect_start = (nxc, nyc)
            self.rect_now = (nxc, nyc)
        elif self.tool == "pen":
            if len(self.pen_points) >= 3 and self._dist(self.to_screen(*self.pen_points[0]), pos) <= PICK:
                self._finish_pen(smooth=False)
                return True
            self.pen_points.append((nxc, nyc))
            self.pen_down = QPointF(pos)
            self.pen_free = False
        else:
            shape = self._selected()
            hit = self._hit_handle(shape, pos)
            if hit:
                self.drag = {"kind": hit[0], "which": hit[1], "start": (nxc, nyc), "orig": copy.deepcopy(shape)}
            else:
                index = self._shape_at(nx, ny)
                if index >= 0:
                    self.sel = index
                    self.drag = {"kind": "move", "start": (nxc, nyc), "orig": copy.deepcopy(self.mask["shapes"][index])}
                    self.changed.emit()
                else:
                    shape = self._selected()
                    edge = self._hit_edge(shape, pos) if shape and shape["type"] == "pen" else None
                    if edge is not None:
                        shape["points"].insert(edge, [nxc, nyc])
                        self.drag = {"kind": "point", "which": edge, "start": (nxc, nyc), "orig": copy.deepcopy(shape)}
                    else:
                        self.sel = -1
                        self.changed.emit()
        self.vw.update()
        return True

    def handle_move(self, event):
        if not self.active:
            return False
        if not self._geometry():
            return False
        pos = event.pos()
        nx, ny = self.to_norm(pos)
        nxc, nyc = _clamp(nx), _clamp(ny)
        buttons = event.buttons()
        if self.tool == "rect" and self.rect_start is not None:
            self.rect_now = (nxc, nyc)
        elif self.tool == "pen":
            self.pen_cursor = (nxc, nyc)
            if self.pen_down is not None and (buttons & Qt.LeftButton):
                if not self.pen_free and self._dist(self.pen_down, pos) > FREEHAND_STEP:
                    self.pen_free = True
                if self.pen_free:
                    last = self.to_screen(*self.pen_points[-1])
                    if self._dist(last, pos) >= FREEHAND_STEP:
                        self.pen_points.append((nxc, nyc))
        elif self.drag is not None and (buttons & Qt.LeftButton):
            self._apply_drag(nxc, nyc)
        else:
            hit = self._hit_handle(self._selected(), pos) if self.tool is None else None
            if hit:
                self.vw.setCursor(QCursor(Qt.SizeAllCursor if hit[0] == "point" else Qt.PointingHandCursor))
            elif self.tool is None and self._shape_at(nx, ny) >= 0:
                self.vw.setCursor(QCursor(Qt.SizeAllCursor))
            else:
                self._cursor()
        self.vw.update()
        return True

    def handle_release(self, event):
        if not self.active:
            return False
        if event.button() != Qt.LeftButton:
            return True
        if self.tool == "rect" and self.rect_start is not None:
            self._finish_rect()
        elif self.tool == "pen":
            if self.pen_free and len(self.pen_points) >= 3:
                self._finish_pen(smooth=True)
            self.pen_down = None
            self.pen_free = False
        elif self.drag is not None:
            self.drag = None
            self.commit()
        self.vw.update()
        return True

    def handle_double_click(self, event):
        if not self.active:
            return False
        if self.tool == "pen" and len(self.pen_points) >= 3:
            self.pen_points.pop()      # the second click of the double-click added a duplicate point
            self._finish_pen(smooth=False)
        return True

    # ------------------------------------------------------------------ dragging existing shapes
    def _apply_drag(self, nx, ny):
        drag = self.drag
        shape = self._selected()
        if shape is None:
            return
        orig = drag["orig"]
        dx, dy = nx - drag["start"][0], ny - drag["start"][1]
        if drag["kind"] == "move":
            if orig["type"] == "rect":
                shape["x"] = _clamp(orig["x"] + dx, 0.0, 1.0 - orig["w"])
                shape["y"] = _clamp(orig["y"] + dy, 0.0, 1.0 - orig["h"])
            else:
                xs = [p[0] for p in orig["points"]]
                ys = [p[1] for p in orig["points"]]
                dx = _clamp(dx, -min(xs), 1.0 - max(xs))
                dy = _clamp(dy, -min(ys), 1.0 - max(ys))
                shape["points"] = [[p[0] + dx, p[1] + dy] for p in orig["points"]]
        elif drag["kind"] == "point":
            shape["points"][drag["which"]] = [nx, ny]
        elif drag["kind"] == "rect":
            left, top = orig["x"], orig["y"]
            right, bottom = left + orig["w"], top + orig["h"]
            name = drag["which"]
            if "l" in name:
                left = _clamp(nx, 0.0, right - MIN_SIZE)
            if "r" in name:
                right = _clamp(nx, left + MIN_SIZE, 1.0)
            if name in ("tl", "t", "tr"):
                top = _clamp(ny, 0.0, bottom - MIN_SIZE)
            if name in ("bl", "b", "br"):
                bottom = _clamp(ny, top + MIN_SIZE, 1.0)
            shape.update(x=left, y=top, w=right - left, h=bottom - top)

    # ------------------------------------------------------------------ keyboard (installed app-wide while editing)
    def _install_filter(self, on):
        app = QApplication.instance()
        if app is None:
            return
        if on and not self._filter_installed:
            app.installEventFilter(self)
            self._filter_installed = True
        elif not on and self._filter_installed:
            app.removeEventFilter(self)
            self._filter_installed = False

    def eventFilter(self, obj, event):
        if not self.active or event.type() != QEvent.KeyPress:
            return False
        if isinstance(QApplication.focusWidget(), QLineEdit):
            return False
        key = event.key()
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if self.tool == "pen" and len(self.pen_points) >= 3:
                self._finish_pen(smooth=False)
            else:
                self.stop()
            return True
        if key == Qt.Key_Escape:
            if self.rect_start is not None or self.pen_points:
                self._cancel_gesture()
                self.vw.update()
            elif self.tool:
                self.set_tool(None)
            else:
                self.stop()
            return True
        if key == Qt.Key_Backspace and self.tool == "pen" and self.pen_points:
            self.pen_points.pop()
            self.vw.update()
            return True
        if key in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_selected()
            return True
        return False

    # ------------------------------------------------------------------ painting
    def paint(self, painter):
        """Overlay: dim everything outside the mask, outline the shapes, handles on the selected one."""
        if not self.active or not self._geometry():
            return
        sw, sh = self.size
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setTransform(self.transform)

        shapes = self.mask["shapes"]
        union = QPainterPath()
        for shape in shapes:
            union = union.united(shape_masks.shape_path(shape, sw, sh))
        full = QPainterPath()
        full.addRect(QRectF(0, 0, sw, sh))
        dim = full.subtracted(union) if shapes else QPainterPath()
        if shapes and self.mask.get("invert"):
            dim = union
        if shapes:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(0, 0, 0, 120)))
            painter.drawPath(dim)

        accent = QColor("#2f8cff")
        outline = QPen(accent, 1.6)
        outline.setCosmetic(True)
        for index, shape in enumerate(shapes):
            painter.setPen(outline)
            painter.setBrush(QBrush(QColor(47, 140, 255, 40 if index == self.sel else 0)))
            painter.drawPath(shape_masks.shape_path(shape, sw, sh))

        dash = QPen(QColor("white"), 1.4, Qt.DashLine)
        dash.setCosmetic(True)
        if self.rect_start is not None and self.rect_now is not None:
            x0, y0 = self.rect_start
            x1, y1 = self.rect_now
            painter.setPen(dash)
            painter.setBrush(QBrush(QColor(47, 140, 255, 50)))
            painter.drawRect(QRectF(QPointF(x0 * sw, y0 * sh), QPointF(x1 * sw, y1 * sh)).normalized())
        if self.pen_points:
            pts = [QPointF(x * sw, y * sh) for x, y in self.pen_points]
            painter.setPen(dash)
            painter.setBrush(Qt.NoBrush)
            for a, b in zip(pts, pts[1:]):
                painter.drawLine(a, b)
            if self.pen_cursor is not None and self.pen_down is None:
                painter.drawLine(pts[-1], QPointF(self.pen_cursor[0] * sw, self.pen_cursor[1] * sh))

        # handles and point markers are drawn in screen space so they keep their size
        painter.resetTransform()
        painter.setPen(QPen(accent, 1.5))
        painter.setBrush(QBrush(QColor("white")))
        shape = self._selected()
        if shape is not None and self.tool is None:
            if shape["type"] == "rect":
                for nx, ny in self._rect_handle_points(shape).values():
                    p = self.to_screen(nx, ny)
                    painter.drawRect(QRectF(p.x() - HANDLE, p.y() - HANDLE, 2 * HANDLE, 2 * HANDLE))
            else:
                for nx, ny in shape["points"]:
                    p = self.to_screen(nx, ny)
                    painter.drawEllipse(p, HANDLE, HANDLE)
        if self.pen_points:
            for i, (nx, ny) in enumerate(self.pen_points):
                p = self.to_screen(nx, ny)
                painter.setBrush(QBrush(accent if i == 0 else QColor("white")))
                painter.drawEllipse(p, HANDLE if i == 0 else HANDLE - 1.5, HANDLE if i == 0 else HANDLE - 1.5)
        self._paint_hint(painter)
        painter.restore()

    def _hint(self):
        _ = get_app()._tr
        if self.tool == "rect":
            return _("Square: drag on the picture. Esc cancels.")
        if self.tool == "pen":
            return _("Pen: click to add points, or drag to draw freehand. Click the first point, double-click or press Enter to close. Backspace removes a point. Esc cancels.")
        if self.mask["shapes"]:
            return _("Drag a handle to reshape, drag inside a shape to move it, right-click a pen point to delete it. Delete removes the shape. Esc or Enter when finished.")
        return _("Choose Square or Pen to draw the mask.")

    def _paint_hint(self, painter):
        text = self._hint()
        metrics = QFontMetrics(painter.font())
        width = min(self.vw.width() - 20, metrics.horizontalAdvance(text) + 20)
        if width < metrics.horizontalAdvance(text) + 20:
            text = metrics.elidedText(text, Qt.ElideRight, width - 20)
        rect = QRectF(10, self.vw.height() - 34, width, 24)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor(0, 0, 0, 170)))
        painter.drawRoundedRect(rect, 6, 6)
        painter.setPen(QColor("white"))
        painter.drawText(rect, Qt.AlignVCenter | Qt.AlignHCenter, text)
