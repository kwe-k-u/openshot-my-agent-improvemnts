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
        self.curve_nodes = []       # curve pen: nodes placed so far ({"p", "i", "o"} in 0..1)
        self.curve_pulling = False  # the button is held after placing a node: dragging out its handles
        self.drag = None
        self._filter_installed = False

    # ------------------------------------------------------------------ session
    def start(self, clip_id, effect_id=None, tool=None):
        """Begin editing the mask of a clip (cut-out) or of one of its effects."""
        self.clip_id, self.effect_id = clip_id, effect_id
        self.mask = ops.mask_or_settings(clip_id, effect_id)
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
        self.curve_nodes = []
        self.curve_pulling = False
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
        """Handle of the selected shape under `pos`: ("rect", name), ("point", index), or for a curve
        ("in" | "out" | "anchor", index)."""
        if shape is None:
            return None
        if shape["type"] == "curve":
            nodes = shape.get("nodes") or []
            for index, node in enumerate(nodes):       # handles first: they sit on top of the anchors
                for which in ("o", "i"):
                    if node[which] != node["p"] and self._dist(self.to_screen(*node[which]), pos) <= PICK:
                        return ("out" if which == "o" else "in", index)
            for index, node in enumerate(nodes):
                if self._dist(self.to_screen(*node["p"]), pos) <= PICK:
                    return ("anchor", index)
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

    @staticmethod
    def _bezier(p0, p1, p2, p3, t):
        u = 1.0 - t
        return [u * u * u * p0[k] + 3 * u * u * t * p1[k] + 3 * u * t * t * p2[k] + t * t * t * p3[k] for k in (0, 1)]

    def _hit_curve_edge(self, shape, pos):
        """(segment index, t) of the curve edge under `pos`, or None."""
        nodes = shape.get("nodes") or []
        count = len(nodes)
        best = None
        for index in range(count):
            a, b = nodes[index], nodes[(index + 1) % count]
            for step in range(25):
                t = step / 24.0
                point = self._bezier(a["p"], a["o"], b["i"], b["p"], t)
                dist = self._dist(self.to_screen(*point), pos)
                if dist <= 6.0 and (best is None or dist < best[0]):
                    best = (dist, index, t)
        return (best[1], best[2]) if best else None

    @staticmethod
    def _split_curve(shape, index, t):
        """Add a node on segment `index` at `t` without changing the curve's shape (de Casteljau)."""
        nodes = shape["nodes"]
        a, b = nodes[index], nodes[(index + 1) % len(nodes)]
        lerp = lambda u, v: [u[0] + (v[0] - u[0]) * t, u[1] + (v[1] - u[1]) * t]
        p01, p12, p23 = lerp(a["p"], a["o"]), lerp(a["o"], b["i"]), lerp(b["i"], b["p"])
        p012, p123 = lerp(p01, p12), lerp(p12, p23)
        point = lerp(p012, p123)
        a["o"], b["i"] = p01, p23
        nodes.insert(index + 1, {"p": point, "i": p012, "o": p123})
        return index + 1

    @staticmethod
    def _toggle_corner(shape, index):
        """Double-click on a curve anchor: a corner gets smooth handles, a smooth node becomes a corner."""
        nodes = shape["nodes"]
        node = nodes[index]
        if node["i"] != node["p"] or node["o"] != node["p"]:
            node["i"], node["o"] = list(node["p"]), list(node["p"])
            return
        prev, nxt = nodes[index - 1]["p"], nodes[(index + 1) % len(nodes)]["p"]
        dx, dy = nxt[0] - prev[0], nxt[1] - prev[1]
        length = math.hypot(dx, dy) or 1.0
        reach = min(math.hypot(nxt[0] - node["p"][0], nxt[1] - node["p"][1]),
                    math.hypot(prev[0] - node["p"][0], prev[1] - node["p"][1])) / 3.0
        ux, uy = dx / length * reach, dy / length * reach
        node["o"] = [node["p"][0] + ux, node["p"][1] + uy]
        node["i"] = [node["p"][0] - ux, node["p"][1] - uy]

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

    def _finish_curve(self):
        nodes = [copy.deepcopy(n) for n in self.curve_nodes]
        self.curve_nodes = []
        self.curve_pulling = False
        self.pen_cursor = None
        if len(nodes) >= 2:
            self.mask["shapes"].append({"type": "curve", "nodes": nodes})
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
            elif hit and hit[0] == "anchor" and len(shape["nodes"]) > 2:
                del shape["nodes"][hit[1]]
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
        elif self.tool == "curve":
            if len(self.curve_nodes) >= 2 and self._dist(self.to_screen(*self.curve_nodes[0]["p"]), pos) <= PICK:
                self._finish_curve()
                return True
            self.curve_nodes.append({"p": [nxc, nyc], "i": [nxc, nyc], "o": [nxc, nyc]})
            self.curve_pulling = True
        else:
            shape = self._selected()
            hit = self._hit_handle(shape, pos)
            # On the selected shape's edge: add a point there (checked before "inside", since the edge is inside too)
            curve_edge = self._hit_curve_edge(shape, pos) if not hit and shape and shape["type"] == "curve" else None
            edge = self._hit_edge(shape, pos) if not hit and shape and shape["type"] == "pen" else None
            if hit:
                self.drag = {"kind": hit[0], "which": hit[1], "start": (nxc, nyc), "orig": copy.deepcopy(shape)}
            elif curve_edge is not None:
                index = self._split_curve(shape, *curve_edge)
                self.drag = {"kind": "anchor", "which": index, "start": (nxc, nyc), "orig": copy.deepcopy(shape)}
            elif edge is not None:
                shape["points"].insert(edge, [nxc, nyc])
                self.drag = {"kind": "point", "which": edge, "start": (nxc, nyc), "orig": copy.deepcopy(shape)}
            else:
                index = self._shape_at(nx, ny)
                if index >= 0:
                    self.sel = index
                    self.drag = {"kind": "move", "start": (nxc, nyc), "orig": copy.deepcopy(self.mask["shapes"][index])}
                    self.changed.emit()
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
        elif self.tool == "curve":
            self.pen_cursor = (nxc, nyc)
            if self.curve_pulling and self.curve_nodes and (buttons & Qt.LeftButton):
                # Dragging after a click pulls out the node's handles, mirrored on both sides
                node = self.curve_nodes[-1]
                px, py = node["p"]
                if self._dist(self.to_screen(px, py), pos) > 2.0:
                    node["o"] = [nx, ny]
                    node["i"] = [2 * px - nx, 2 * py - ny]
        elif self.drag is not None and (buttons & Qt.LeftButton):
            self._apply_drag(nxc, nyc, nx, ny, event.modifiers())
        else:
            hit = self._hit_handle(self._selected(), pos) if self.tool is None else None
            if hit:
                self.vw.setCursor(QCursor(Qt.PointingHandCursor if hit[0] == "rect" else Qt.SizeAllCursor))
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
        elif self.tool == "curve":
            self.curve_pulling = False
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
        elif self.tool == "curve":
            nodes = self.curve_nodes
            if len(nodes) >= 2 and self._dist(self.to_screen(*nodes[-1]["p"]), self.to_screen(*nodes[-2]["p"])) <= PICK:
                nodes.pop()            # the second click of the double-click added the same node again
            self._finish_curve()
        elif self.tool is None and self._geometry():
            shape = self._selected()
            hit = self._hit_handle(shape, event.pos())
            if hit and hit[0] == "anchor":
                self.drag = None
                self._toggle_corner(shape, hit[1])
                self.commit()
                self.vw.update()
        return True

    # ------------------------------------------------------------------ dragging existing shapes
    def _apply_drag(self, nx, ny, raw_x=None, raw_y=None, modifiers=Qt.NoModifier):
        drag = self.drag
        shape = self._selected()
        if shape is None:
            return
        orig = drag["orig"]
        raw_x = nx if raw_x is None else raw_x
        raw_y = ny if raw_y is None else raw_y
        dx, dy = nx - drag["start"][0], ny - drag["start"][1]
        if orig["type"] == "curve" and drag["kind"] in ("move", "anchor", "in", "out"):
            self._drag_curve(shape, orig, drag, nx, ny, raw_x, raw_y, dx, dy, modifiers)
            return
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

    @staticmethod
    def _drag_curve(shape, orig, drag, nx, ny, raw_x, raw_y, dx, dy, modifiers):
        """Move a whole curve, one anchor (its handles come along) or one handle. A handle keeps the opposite one
        in line (a smooth curve) unless Alt is held, which breaks them apart for a sharp turn."""
        shift = lambda point, ax, ay: [point[0] + ax, point[1] + ay]
        nodes = orig["nodes"]
        if drag["kind"] == "move":
            xs = [n["p"][0] for n in nodes]
            ys = [n["p"][1] for n in nodes]
            dx = _clamp(dx, -min(xs), 1.0 - max(xs))
            dy = _clamp(dy, -min(ys), 1.0 - max(ys))
            shape["nodes"] = [{k: shift(v, dx, dy) for k, v in n.items()} for n in nodes]
            return
        index = drag["which"]
        if index >= len(nodes) or index >= len(shape["nodes"]):
            return
        node = nodes[index]
        target = shape["nodes"][index]
        if drag["kind"] == "anchor":
            ax, ay = nx - node["p"][0], ny - node["p"][1]
            shape["nodes"][index] = {k: shift(v, ax, ay) for k, v in node.items()}
            return
        mine, other = ("o", "i") if drag["kind"] == "out" else ("i", "o")
        px, py = node["p"]
        target[mine] = [raw_x, raw_y]
        if not (modifiers & Qt.AltModifier):
            ox, oy = node[other][0] - px, node[other][1] - py
            other_len = math.hypot(ox, oy)
            if other_len > 1e-6:
                vx, vy = raw_x - px, raw_y - py
                length = math.hypot(vx, vy)
                if length > 1e-6:
                    target[other] = [px - vx / length * other_len, py - vy / length * other_len]
            else:
                target[other] = list(node[other])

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
            elif self.tool == "curve" and len(self.curve_nodes) >= 2:
                self._finish_curve()
            else:
                self.stop()
            return True
        if key == Qt.Key_Backspace and self.tool == "curve" and self.curve_nodes:
            self.curve_nodes.pop()
            self.curve_pulling = False
            self.vw.update()
            return True
        if key == Qt.Key_Escape:
            if self.rect_start is not None or self.pen_points or self.curve_nodes:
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
        if self.curve_nodes:
            painter.setPen(dash)
            painter.setBrush(QBrush(QColor(47, 140, 255, 40)) if len(self.curve_nodes) >= 2 else Qt.NoBrush)
            painter.drawPath(shape_masks.curve_path(self.curve_nodes, sw, sh, closed=False))
            if self.pen_cursor is not None and not self.curve_pulling:
                last = self.curve_nodes[-1]
                rubber = QPainterPath(QPointF(last["p"][0] * sw, last["p"][1] * sh))
                rubber.cubicTo(QPointF(last["o"][0] * sw, last["o"][1] * sh),
                               QPointF(self.pen_cursor[0] * sw, self.pen_cursor[1] * sh),
                               QPointF(self.pen_cursor[0] * sw, self.pen_cursor[1] * sh))
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(rubber)

        # handles and point markers are drawn in screen space so they keep their size
        painter.resetTransform()
        painter.setPen(QPen(accent, 1.5))
        painter.setBrush(QBrush(QColor("white")))
        shape = self._selected()
        if shape is not None and self.tool is None:
            if shape["type"] == "curve":
                self._paint_curve_handles(painter, shape.get("nodes") or [], accent)
            elif shape["type"] == "rect":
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
        if self.curve_nodes:
            self._paint_curve_handles(painter, self.curve_nodes, accent, first_marked=True,
                                      only=[len(self.curve_nodes) - 1])
        self._paint_hint(painter)
        painter.restore()

    def _paint_curve_handles(self, painter, nodes, accent, first_marked=False, only=None):
        """Anchors as squares, handles as dots on thin lines (only the nodes in `only` show their handles)."""
        line = QPen(QColor(255, 255, 255, 200), 1.0)
        line.setCosmetic(True)
        for index, node in enumerate(nodes):
            anchor = self.to_screen(*node["p"])
            if only is None or index in only:
                for which in ("i", "o"):
                    if node[which] != node["p"]:
                        handle = self.to_screen(*node[which])
                        painter.setPen(line)
                        painter.drawLine(anchor, handle)
                        painter.setPen(QPen(accent, 1.5))
                        painter.setBrush(QBrush(accent))
                        painter.drawEllipse(handle, HANDLE - 1.5, HANDLE - 1.5)
            painter.setPen(QPen(accent, 1.5))
            painter.setBrush(QBrush(accent if (first_marked and index == 0) else QColor("white")))
            size = HANDLE - 0.5
            painter.drawRect(QRectF(anchor.x() - size, anchor.y() - size, 2 * size, 2 * size))

    def _hint(self):
        _ = get_app()._tr
        if self.tool == "rect":
            return _("Square: drag on the picture. Esc cancels.")
        if self.tool == "pen":
            return _("Pen: click to add points, or drag to draw freehand. Click the first point, double-click or press Enter to close. Backspace removes a point. Esc cancels.")
        if self.tool == "curve":
            return _("Curve: click for a corner, click and drag to pull out handles. Click the first point, double-click or press Enter to close. Backspace removes a point. Esc cancels.")
        shape = self._selected()
        if shape is not None and shape.get("type") == "curve":
            return _("Drag points or handles to reshape (Alt breaks a handle pair). Click the edge to add a point, double-click a point for corner / smooth, right-click to delete it.")
        if self.mask["shapes"]:
            return _("Drag a handle to reshape, drag inside a shape to move it, right-click a pen point to delete it. Delete removes the shape. Esc or Enter when finished.")
        return _("Choose Square, Pen or Curve to draw the mask.")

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
