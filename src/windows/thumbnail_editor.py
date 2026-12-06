"""
 @file
 @brief Thumbnail / collage editor shown in the main window's "Thumbnail" mode.

 Compose pictures and text on a canvas (YouTube thumbnail, Instagram post, catalog page...),
 arrange pictures with collage layouts, keep several pages (a "catalog"), and export
 PNG / JPEG / PDF. Frames can be grabbed straight from the project's timeline.
"""

import base64
import json
import math
import os
import shutil
import tempfile
import uuid

from classes.logger import log
from qt_api import QtCore, QtGui, QtWidgets, pyqtSignal, QShortcut, QKeySequence
from windows import angle_snap, safe_zones

Qt = QtCore.Qt

CANVAS_PRESETS = [
    ("TikTok", 1080, 1920),
    ("Instagram post", 1080, 1080),
    ("WhatsApp / Instagram story", 1080, 1920),
    ("Facebook post", 1200, 630),
    ("YouTube thumbnail", 1280, 720),
    ("Instagram portrait", 1080, 1350),
    ("Catalog page (A4)", 1240, 1754),
]

# Collage layouts as fractions of the canvas: (x, y, width, height)
LAYOUTS = [
    ("Single photo", [(0, 0, 1, 1)]),
    ("Two columns", [(0, 0, .5, 1), (.5, 0, .5, 1)]),
    ("Two rows", [(0, 0, 1, .5), (0, .5, 1, .5)]),
    ("Three columns", [(0, 0, 1 / 3, 1), (1 / 3, 0, 1 / 3, 1), (2 / 3, 0, 1 / 3, 1)]),
    ("Three rows", [(0, 0, 1, 1 / 3), (0, 1 / 3, 1, 1 / 3), (0, 2 / 3, 1, 1 / 3)]),
    ("Grid 2 x 2", [(x / 2, y / 2, .5, .5) for y in range(2) for x in range(2)]),
    ("Grid 2 x 3", [(x / 2, y / 3, .5, 1 / 3) for y in range(3) for x in range(2)]),
    ("Grid 3 x 3", [(x / 3, y / 3, 1 / 3, 1 / 3) for y in range(3) for x in range(3)]),
    ("Big left + 2", [(0, 0, .6, 1), (.6, 0, .4, .5), (.6, .5, .4, .5)]),
    ("Big top + 3", [(0, 0, 1, .6), (0, .6, 1 / 3, .4), (1 / 3, .6, 1 / 3, .4), (2 / 3, .6, 1 / 3, .4)]),
]

MAX_IMAGE_SIDE = 2400
SNAP_PIXELS = 8        # how close (on screen) an edge must be to snap
GUIDE_COLOR = "#ff2d95"
HISTORY_LIMIT = 100
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff)"


def layout_rects(cells, width, height, margin, gap):
    """Convert fractional layout cells into canvas rectangles, honouring margin and gap."""
    inner = QtCore.QRectF(margin - gap / 2.0, margin - gap / 2.0,
                          width - 2 * margin + gap, height - 2 * margin + gap)
    rects = []
    for fx, fy, fw, fh in cells:
        rect = QtCore.QRectF(inner.x() + fx * inner.width(), inner.y() + fy * inner.height(),
                             fw * inner.width(), fh * inner.height())
        rects.append(rect.adjusted(gap / 2.0, gap / 2.0, -gap / 2.0, -gap / 2.0))
    return rects


# Every look a text layer can have; colours are #AARRGGBB.
TEXT_DEFAULTS = {
    "family": "Sans Serif", "size": 72, "bold": True, "italic": False, "align": "left",
    "color": "#ffffffff", "outline_color": "#ff000000", "outline_width": 0,
    "gradient": False, "color2": "#ffffa200",
    "shadow": False, "shadow_color": "#a0000000", "shadow_dist": 6,
    "curve": 0, "spacing": 0, "box": False, "box_color": "#ffe5252a", "box_radius": 15, "shadow_blur": 0,
}
COLOR_STYLE_KEYS = ("color", "outline_color", "color2", "shadow_color", "box_color")

# Built-in text styles in the spirit of popular TikTok / YouTube thumbnails (sizes are for a 1080 px wide canvas)
TEXT_PRESETS = [
    {"id": "builtin:tt-classic", "name": "TikTok Classic", "tags": "tiktok white clean bold simple soft shadow", "sample": "Title",
     "style": {"family": "Manrope ExtraBold", "bold": False, "size": 80, "align": "center",
               "shadow": True, "shadow_color": "#8c000000", "shadow_dist": 3, "shadow_blur": 10}},
    {"id": "builtin:tt-label", "name": "TikTok Label", "tags": "tiktok label white box black text place name", "sample": "Place",
     "style": {"family": "Manrope ExtraBold", "bold": False, "size": 60, "align": "left", "color": "#ff111111",
               "box": True, "box_color": "#ffffffff", "box_radius": 25}},
    {"id": "builtin:tt-gold", "name": "TikTok Gold", "tags": "tiktok gold golden yellow clean bold", "sample": "Gold",
     "style": {"family": "Manrope ExtraBold", "bold": False, "size": 120, "align": "center", "gradient": True,
               "color": "#ffffe07a", "color2": "#fff2aa22", "shadow": True, "shadow_color": "#8c000000",
               "shadow_dist": 3, "shadow_blur": 12}},
    {"id": "builtin:gold", "name": "Gold Bold", "tags": "gold yellow luxury metallic bold thumbnail", "sample": "GOLD",
     "style": {"size": 130, "align": "center", "gradient": True, "color": "#ffffe566", "color2": "#ffe08a00",
               "outline_color": "#ff1a1205", "outline_width": 9, "shadow": True, "shadow_color": "#cc000000", "shadow_dist": 9}},
    {"id": "builtin:curved", "name": "Curved White", "tags": "curve arch white rainbow round", "sample": "CURVE",
     "style": {"size": 100, "align": "center", "curve": 60, "outline_width": 6, "shadow": True, "shadow_dist": 5}},
    {"id": "builtin:smile", "name": "Smile Yellow", "tags": "curve smile yellow bottom round", "sample": "SMILE",
     "style": {"size": 100, "align": "center", "curve": -55, "color": "#ffffe600", "outline_width": 7}},
    {"id": "builtin:label", "name": "Red Label", "tags": "red box label breaking news banner", "sample": "NEWS",
     "style": {"size": 86, "align": "center", "box": True, "box_color": "#ffe5252a"}},
    {"id": "builtin:highlight", "name": "Yellow Highlight", "tags": "yellow box marker highlight label", "sample": "TIP",
     "style": {"size": 86, "align": "center", "color": "#ff111111", "box": True, "box_color": "#fffff200"}},
    {"id": "builtin:impact", "name": "Big Impact", "tags": "classic youtube white outline black heavy", "sample": "WOW",
     "style": {"size": 150, "align": "center", "outline_width": 15, "shadow": True, "shadow_color": "#99000000", "shadow_dist": 9}},
    {"id": "builtin:ice", "name": "Ice Blue", "tags": "blue cyan cold gradient frozen", "sample": "ICE",
     "style": {"size": 130, "align": "center", "gradient": True, "color": "#ffbff3ff", "color2": "#ff1e7bff",
               "outline_color": "#ffffffff", "outline_width": 5, "shadow": True, "shadow_dist": 8}},
    {"id": "builtin:fire", "name": "Fire", "tags": "fire red orange hot gradient", "sample": "FIRE",
     "style": {"size": 130, "align": "center", "gradient": True, "color": "#fffff200", "color2": "#ffff3b00",
               "outline_width": 10, "shadow": True, "shadow_color": "#cc000000", "shadow_dist": 8}},
    {"id": "builtin:hollow", "name": "Hollow Outline", "tags": "outline hollow transparent stroke clean", "sample": "LINE",
     "style": {"size": 130, "align": "center", "color": "#00ffffff", "outline_color": "#ffffffff", "outline_width": 4,
               "spacing": 4}},
    {"id": "builtin:lime", "name": "Lime Pop", "tags": "green lime neon pop hard shadow", "sample": "POP",
     "style": {"size": 130, "align": "center", "color": "#ff9dff00", "outline_width": 10, "shadow": True,
               "shadow_color": "#ff000000", "shadow_dist": 11}},
    # easyGo brand: Manrope, blue #1204b5, orange #f8973a, cream #fffef0
    {"id": "builtin:eg-gold", "name": "easyGo Gold", "tags": "easygo brand gold orange manrope travel", "sample": "GOLD",
     "style": {"family": "Manrope ExtraBold", "bold": False, "size": 130, "align": "center", "gradient": True,
               "color": "#ffffdf7a", "color2": "#fff8973a", "shadow": True, "shadow_color": "#8c000000",
               "shadow_dist": 3, "shadow_blur": 12}},
    {"id": "builtin:eg-pill", "name": "easyGo Pill", "tags": "easygo brand cream badge label pill blue manrope", "sample": "CITY",
     "style": {"family": "Manrope ExtraBold", "bold": False, "size": 60, "align": "center", "color": "#ff1204b5",
               "box": True, "box_color": "#fffffef0", "box_radius": 100, "spacing": 4}},
    {"id": "builtin:eg-blue", "name": "easyGo Blue Pill", "tags": "easygo brand blue badge label pill manrope", "sample": "TRIP",
     "style": {"family": "Manrope ExtraBold", "bold": False, "size": 60, "align": "center", "color": "#fffffef0",
               "box": True, "box_color": "#ff1204b5", "box_radius": 100, "spacing": 4}},
    {"id": "builtin:eg-tracked", "name": "easyGo Tracked", "tags": "easygo brand cream spaced uppercase manrope subtitle", "sample": "PLACE",
     "style": {"family": "Manrope ExtraBold", "bold": False, "size": 70, "align": "center", "color": "#fffffef0",
               "spacing": 8, "shadow": True, "shadow_color": "#b3000000", "shadow_dist": 5}},
]


_FONTS_LOADED = []


def load_brand_fonts():
    """Register the bundled Manrope fonts (the easyGo typeface) so templates look the same on every machine."""
    if _FONTS_LOADED:
        return
    _FONTS_LOADED.append(True)
    try:
        from classes import info
        folder = os.path.join(info.RESOURCES_PATH, "fonts")
        for name in sorted(os.listdir(folder)):
            if name.lower().endswith((".woff", ".ttf", ".otf")):
                QtGui.QFontDatabase.addApplicationFont(os.path.join(folder, name))
    except Exception:
        log.warning("Could not load the bundled fonts", exc_info=True)


class TemplateStore:
    """Canvas templates and text styles saved by the user. They live in one file in the user's data folder,
    so every project sees the same ones."""

    def __init__(self, path=None):
        path = path or os.environ.get("OPENSHOT_THUMB_TEMPLATES")
        if not path:
            from classes import info
            path = os.path.join(info.USER_PATH, "thumbnail_templates.json")
        self.path = path
        self.data = {"canvas": [], "text": [], "recent_text": [], "video": []}
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            for key in self.data:
                if isinstance(loaded.get(key), list):
                    self.data[key] = loaded[key]
        except OSError:
            pass
        except ValueError:
            # keep an unreadable file instead of letting the next save overwrite it with an empty list
            try:
                shutil.copyfile(self.path, self.path + ".corrupt")
            except OSError:
                pass

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            if os.path.exists(self.path):
                shutil.copyfile(self.path, self.path + ".bak")    # one step of insurance against losing templates
            temp = self.path + ".tmp"
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(self.data, handle)
            os.replace(temp, self.path)
        except OSError:
            log.warning("Could not save thumbnail templates to %s", self.path, exc_info=True)

    def entries(self, kind):
        return self.data[kind]

    def get(self, kind, tid):
        return next((e for e in self.data[kind] if e.get("id") == tid), None)

    def add(self, kind, entry):
        entry = dict(entry, id=uuid.uuid4().hex[:10])
        self.data[kind].append(entry)
        self.save()
        return entry["id"]

    def rename(self, kind, tid, name):
        entry = self.get(kind, tid)
        if entry is not None and name.strip():
            entry["name"] = name.strip()
            self.save()

    def delete(self, kind, tid):
        self.data[kind] = [e for e in self.data[kind] if e.get("id") != tid]
        if kind == "text":
            self.data["recent_text"] = [r for r in self.data["recent_text"] if r != tid]
        self.save()

    def touch_recent(self, tid):
        recent = [r for r in self.data["recent_text"] if r != tid]
        self.data["recent_text"] = ([tid] + recent)[:20]
        self.save()


class ImageStore:
    """Images used by the design, keyed by file path or "frame:<id>" for grabbed frames."""

    def __init__(self):
        self.images = {}
        self.pixmaps = {}
        self.labels = {}    # friendly names for grabbed frames

    @staticmethod
    def load_scaled(path, max_side=MAX_IMAGE_SIDE):
        reader = QtGui.QImageReader(path)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) > max_side:
            size.scale(max_side, max_side, Qt.KeepAspectRatio)
            reader.setScaledSize(size)
        image = reader.read()
        return None if image.isNull() else image

    def add_path(self, path):
        path = os.path.normpath(path)
        if path not in self.images:
            image = self.load_scaled(path)
            if image is None:
                log.warning("Thumbnail editor could not read image %s", path)
                return None
            self.images[path] = image
        return path

    def add_image(self, image, prefix="frame"):
        key = "%s:%s" % (prefix, uuid.uuid4().hex[:10])
        self.images[key] = image
        return key

    def label(self, key):
        """What to call a picture: its file name, or the caption of a grabbed frame."""
        if not key:
            return "Photo"
        if key in self.labels:
            return self.labels[key]
        return "Frame" if key.startswith("frame:") else os.path.basename(key)

    def pixmap(self, key):
        if key not in self.pixmaps:
            if key not in self.images and key and not key.startswith("frame:"):
                self.add_path(key)
            image = self.images.get(key)
            if image is None:
                return None
            self.pixmaps[key] = QtGui.QPixmap.fromImage(image)
        return self.pixmaps[key]


MAX_PHOTO_ZOOM = 8.0     # how far a photo can be zoomed inside its frame
FONT_SIZES = [8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 32, 36, 40, 48, 56, 64, 72, 80, 96, 110, 128, 144, 160,
              200, 250, 300, 400, 500, 600]
MIN_TEXT_SIZE, MAX_TEXT_SIZE = 8, 600
ZOOM_MIN, ZOOM_MAX = 0.05, 4.0
CLIP_MIME = "application/x-openshot-thumb-items"
# Keys the editor handles while it is showing; the video editor's own actions give these up meanwhile.
EDITOR_SHORTCUTS = [
    ("Ctrl+Z", "undo"), ("Ctrl+Y", "redo"), ("Ctrl+Shift+Z", "redo"),
    ("Delete", "delete_selected"), ("Backspace", "delete_selected"),
    ("Ctrl+C", "copy_selected"), ("Ctrl+X", "cut_selected"), ("Ctrl+V", "paste"),
    ("Ctrl+D", "duplicate_selected"), ("Ctrl+A", "select_all"),
    ("Ctrl+=", "zoom_in"), ("Ctrl++", "zoom_in"), ("Ctrl+-", "zoom_out"),
    ("Ctrl+0", "zoom_fit"), ("Ctrl+1", "zoom_actual"),
    ("Ctrl+]", "bring_forward"), ("Ctrl+[", "send_backward"),
]
EDITOR_SHORTCUT_KEYS = [key for key, _slot in EDITOR_SHORTCUTS]


class PageScene(QtWidgets.QGraphicsScene):
    geometry_changed = pyqtSignal(object)
    edit_requested = pyqtSignal(object)
    interaction_finished = pyqtSignal()
    swap_requested = pyqtSignal(object, object, QtCore.QPointF)
    context_requested = pyqtSignal(object, QtCore.QPoint)
    crop_changed = pyqtSignal(object)    # a photo entered/left crop mode or was moved/zoomed inside its frame

    def __init__(self, width, height, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.exporting = False
        self.thumbnail = False       # drawing a small preview: empty photo slots show as plain blocks
        self.interacting = False     # a mouse drag / resize / rotate is in progress
        self.zoom = 1.0
        self.guides = []             # [("v", x) | ("h", y)] alignment lines being shown
        self.swap_target = None      # photo slot a dragged slot would swap with
        self.angle_snap = angle_snap.enabled    # rotation snaps to 0 / 90 / 180 / 270 degrees
        self.angle_label = None      # (scene point, text, snapped) shown while rotating
        self.show_zones = True       # draw the social-app safe zones (editor only)
        self.crop_item = None        # the photo being cropped (its picture can be dragged inside the frame)
        self.canvas = QtCore.QRectF(0, 0, width, height)
        self.background = QtWidgets.QGraphicsRectItem(self.canvas)
        self.background.setPen(QtGui.QPen(Qt.NoPen))
        self.background.setBrush(QtGui.QBrush(QtGui.QColor("#ffffff")))
        self.background.setZValue(-1e9)
        self.addItem(self.background)
        self.overlay = HandleOverlay()
        self.addItem(self.overlay)
        self.set_canvas_size(width, height)
        self.selectionChanged.connect(self.sync_overlay)
        self.selectionChanged.connect(self._leave_crop_if_deselected)

    def set_canvas_size(self, width, height):
        self.canvas = QtCore.QRectF(0, 0, width, height)
        self.background.setRect(self.canvas)
        self.setSceneRect(self.canvas.adjusted(-90, -90, 90, 90))

    def set_background(self, color):
        self.background.setBrush(QtGui.QBrush(QtGui.QColor(color)))

    def background_color(self):
        return self.background.brush().color().name()

    def content_items(self):
        return sorted((i for i in self.items() if isinstance(i, BoxItem)), key=lambda i: i.zValue())

    def sync_overlay(self):
        """Keep the handle overlay on the one selected item (it floats above every layer)."""
        selected = [i for i in self.selectedItems() if isinstance(i, BoxItem)]
        target = selected[0] if len(selected) == 1 and selected[0].isVisible() and not self.exporting else None
        if target is not None and target is self.crop_item:
            target = None            # cropping has its own handles
        old = self.overlay.target
        if old is not None and old is not target and getattr(old, "gesture", None) is not None:
            old.end_gesture()        # selection moved mid-gesture: don't leave the angle badge behind
        if target is None or getattr(target, "gesture", None) is None:
            self.set_angle_label(None)
        self.overlay.attach(target)

    def _leave_crop_if_deselected(self):
        item = self.crop_item
        if item is not None and (item.scene() is not self or not item.isSelected() or len(self.selectedItems()) > 1):
            item.set_cropping(False)

    def wheelEvent(self, event):
        """While cropping, the mouse wheel zooms the picture around the pointer."""
        item = self.crop_item
        if item is not None and item.scene() is self:
            point = item.mapFromScene(event.scenePos())
            if item.shape().contains(point) and event.delta():
                item.zoom_at(point, 1.1 ** (event.delta() / 120.0))
                event.accept()
                return
        super().wheelEvent(event)

    # snapping guides
    def snap_threshold(self):
        return SNAP_PIXELS / max(self.zoom, 0.05)

    def snap_targets(self, exclude):
        """Canvas and neighbouring item edges/centres an item can line up with: (x values, y values)."""
        xs = [self.canvas.left(), self.canvas.center().x(), self.canvas.right()]
        ys = [self.canvas.top(), self.canvas.center().y(), self.canvas.bottom()]
        for item in self.content_items():
            if item is exclude or not item.isVisible():
                continue
            box = item.scene_box()
            xs += [box.left(), box.center().x(), box.right()]
            ys += [box.top(), box.center().y(), box.bottom()]
        return xs, ys

    def snap_axis(self, values, targets):
        """The smallest shift (and its target) that puts one of `values` on one of `targets`, if close enough."""
        limit = self.snap_threshold()
        best = None
        for target in targets:
            for value in values:
                delta = target - value
                if abs(delta) <= limit and (best is None or abs(delta) < abs(best[0])):
                    best = (delta, target)
        return best

    def set_guides(self, guides):
        if guides != self.guides:
            self.guides = guides
            self.update()

    def set_swap_target(self, item):
        if item is not self.swap_target:
            old, self.swap_target = self.swap_target, item
            for changed in (old, item):
                if changed is not None:
                    changed.update()

    def set_angle_label(self, point, text=None, snapped=False):
        self.angle_label = None if text is None else (QtCore.QPointF(point), text, snapped)
        self.update()

    def drawForeground(self, painter, rect):
        if self.exporting:
            return
        if self.show_zones:
            safe_zones.draw(painter, self.canvas)
        if self.guides:
            painter.setPen(QtGui.QPen(QtGui.QColor(GUIDE_COLOR), 0))
            for kind, position in self.guides:
                if kind == "v":
                    painter.drawLine(QtCore.QPointF(position, self.canvas.top()), QtCore.QPointF(position, self.canvas.bottom()))
                else:
                    painter.drawLine(QtCore.QPointF(self.canvas.left(), position), QtCore.QPointF(self.canvas.right(), position))
        if self.angle_label is not None:
            point, text, snapped = self.angle_label
            unit = 1.0 / max(self.zoom, 0.05)
            font = QtGui.QFont()
            font.setBold(True)
            font.setPixelSize(max(2, int(16 * unit)))
            painter.setFont(font)
            metrics = QtGui.QFontMetricsF(font)
            width, height = metrics.horizontalAdvance(text) + 16 * unit, metrics.height() + 6 * unit
            box = QtCore.QRectF(point.x() - width / 2, point.y() - height - 18 * unit, width, height)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor("#1fa855" if snapped else "#2a82da"))
            painter.drawRoundedRect(box, 6 * unit, 6 * unit)
            painter.setPen(QtGui.QColor("#ffffff"))
            painter.drawText(box, QtCore.Qt.AlignCenter, text)


class HandleOverlay(QtWidgets.QGraphicsItem):
    """Selection frame, resize handles and rotate handle of the selected item. It sits above every layer,
    so an item hidden behind others can still be resized and rotated."""

    def __init__(self):
        super().__init__()
        self.target = None
        self.setZValue(1e9)
        self.setAcceptHoverEvents(True)
        self.setVisible(False)

    def attach(self, item):
        self.prepareGeometryChange()
        self.target = item
        if item is not None:
            self.setTransform(item.sceneTransform())
        self.setVisible(item is not None)
        self.update()

    def boundingRect(self):
        target = self.target
        if target is None:
            return QtCore.QRectF()
        size = target.handle_size()
        rotate = target.rotate_point()
        rect = QtCore.QRectF(0, 0, target.w, target.h).united(
            QtCore.QRectF(rotate.x() - size, rotate.y() - size, 2 * size, 2 * size))
        for point in target.handle_points().values():
            rect = rect.united(QtCore.QRectF(point.x() - size, point.y() - size, 2 * size, 2 * size))
        return rect.adjusted(-size, -size, size, size)

    def shape(self):
        path = QtGui.QPainterPath()
        target = self.target
        if target is not None:
            reach = target.handle_size() * 0.9
            for point in list(target.handle_points().values()) + [target.rotate_point()]:
                path.addRect(QtCore.QRectF(point.x() - reach, point.y() - reach, 2 * reach, 2 * reach))
        return path

    def paint(self, painter, option, widget=None):
        target = self.target
        scene = self.scene()
        if target is None or scene is None or scene.exporting:
            return
        pen = QtGui.QPen(QtGui.QColor("#2a82da"), 0)
        pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QtCore.QRectF(0, 0, target.w, target.h))
        size = target.handle_size()
        painter.setPen(QtGui.QPen(QtGui.QColor("#2a82da"), 0))
        painter.setBrush(QtGui.QColor("#ffffff"))
        rotate = target.rotate_point()
        painter.drawLine(QtCore.QPointF(target.w / 2, 0), rotate)
        painter.drawEllipse(rotate, size * 0.6, size * 0.6)
        for point in target.handle_points().values():
            painter.drawRect(QtCore.QRectF(point.x() - size / 2, point.y() - size / 2, size, size))

    def hoverMoveEvent(self, event):
        hit = self.target.hit_handle(event.pos()) if self.target is not None else None
        if hit == "rotate":
            self.setCursor(Qt.CrossCursor)
        elif hit is not None:
            hx, hy = hit
            self.setCursor(Qt.SizeVerCursor if hx == .5 else Qt.SizeHorCursor if hy == .5
                           else Qt.SizeFDiagCursor if hx == hy else Qt.SizeBDiagCursor)
        else:
            self.unsetCursor()
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event):
        hit = self.target.hit_handle(event.pos()) if (self.target is not None and event.button() == Qt.LeftButton) else None
        if hit is None:
            event.ignore()
            return
        self.target.begin_gesture(hit)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.target is not None and self.target.gesture is not None:
            self.target.gesture_move(event.scenePos(), event.modifiers())
        event.accept()

    def mouseReleaseEvent(self, event):
        if self.target is not None and self.target.gesture is not None:
            self.target.end_gesture()
        event.accept()


class BoxItem(QtWidgets.QGraphicsItem):
    """A rectangle on the canvas. Drag it (it snaps to guides), resize it from the eight square handles
    and rotate it with the round handle above it (the handles live on the overlay)."""
    KIND = "box"
    LABEL = "Item"
    HANDLES = [(0, 0), (.5, 0), (1, 0), (0, .5), (1, .5), (0, 1), (.5, 1), (1, 1)]

    def __init__(self, width, height):
        super().__init__()
        self.w = float(width)
        self.h = float(height)
        self.name = self.LABEL
        self.name_custom = False       # True once the user renamed the layer
        self.slot = False              # a layout slot: dropping it on another slot swaps their photos
        self.gesture = None            # None, "rotate" or the (hx, hy) handle being dragged
        self.dragging = False
        self.press_pos = QtCore.QPointF()
        self.press_xf = QtGui.QTransform()
        self.press_geom = (self.w, self.h)
        self.setFlags(QtWidgets.QGraphicsItem.ItemIsSelectable
                      | QtWidgets.QGraphicsItem.ItemIsMovable
                      | QtWidgets.QGraphicsItem.ItemSendsGeometryChanges)
        self.setTransformOriginPoint(self.w / 2, self.h / 2)

    # geometry
    def extra_margin(self):
        return 0.0

    def boundingRect(self):
        margin = 3.0 + self.extra_margin()
        return QtCore.QRectF(-margin, -margin, self.w + 2 * margin, self.h + 2 * margin)

    def shape(self):
        path = QtGui.QPainterPath()
        path.addRect(QtCore.QRectF(0, 0, self.w, self.h))
        return path

    def scene_box(self):
        """The item's rectangle on the canvas (its bounding box when rotated)."""
        return self.mapToScene(QtCore.QRectF(0, 0, self.w, self.h)).boundingRect()

    def zoom_factor(self):
        scene = self.scene()
        return max(scene.zoom if scene else 1.0, 0.05)

    def handle_size(self):
        return 10.0 / self.zoom_factor()

    def handle_points(self):
        return {(hx, hy): QtCore.QPointF(hx * self.w, hy * self.h) for hx, hy in self.HANDLES}

    def rotate_point(self):
        return QtCore.QPointF(self.w / 2, -26.0 / self.zoom_factor())

    def handles_visible(self):
        scene = self.scene()
        return scene is not None and not scene.exporting and self.isSelected() and len(scene.selectedItems()) == 1

    def hit_handle(self, pos):
        """The handle under an item-space point: "rotate", a (hx, hy) pair, or None."""
        if not self.handles_visible():
            return None
        reach = self.handle_size() * 0.9
        centre = self.rotate_point()
        if abs(pos.x() - centre.x()) <= reach and abs(pos.y() - centre.y()) <= reach:
            return "rotate"
        for key, point in self.handle_points().items():
            if abs(pos.x() - point.x()) <= reach and abs(pos.y() - point.y()) <= reach:
                return key
        return None

    def apply_size(self, width, height):
        self.prepareGeometryChange()
        self.w, self.h = max(10.0, float(width)), max(10.0, float(height))
        self.setTransformOriginPoint(self.w / 2, self.h / 2)
        self.update()
        self._notify()

    def set_size(self, width, height):
        """Resize while keeping the top-left corner where it is on the canvas."""
        before = self.mapToScene(0, 0)
        self.apply_size(width, height)
        after = self.mapToScene(0, 0)
        self.setPos(self.pos() + (before - after))

    def anchor_fraction(self, hx, hy):
        """The point (as fractions of the box) that stays put while the handle (hx, hy) is dragged."""
        return 1 - hx, 1 - hy

    def _notify(self):
        scene = self.scene()
        if scene is not None:
            scene.geometry_changed.emit(self)
            scene.sync_overlay()

    def itemChange(self, change, value):
        scene = self.scene()
        if (change == QtWidgets.QGraphicsItem.ItemPositionChange and self.dragging and scene is not None
                and len(scene.selectedItems()) == 1):
            value = self._snap_move(value)
        elif change in (QtWidgets.QGraphicsItem.ItemPositionHasChanged,
                        QtWidgets.QGraphicsItem.ItemRotationHasChanged,
                        QtWidgets.QGraphicsItem.ItemSelectedHasChanged,
                        QtWidgets.QGraphicsItem.ItemVisibleHasChanged):
            self._notify()
        return super().itemChange(change, value)

    def _snap_move(self, value):
        """Pull a dragged item onto nearby canvas/item edges and centres, and note any slot it hovers over."""
        scene = self.scene()
        box = self.scene_box().translated(value - self.pos())
        xs, ys = scene.snap_targets(self)
        guides = []
        hit = scene.snap_axis([box.left(), box.center().x(), box.right()], xs)
        if hit:
            value = QtCore.QPointF(value.x() + hit[0], value.y())
            box.translate(hit[0], 0)
            guides.append(("v", hit[1]))
        hit = scene.snap_axis([box.top(), box.center().y(), box.bottom()], ys)
        if hit:
            value = QtCore.QPointF(value.x(), value.y() + hit[0])
            box.translate(0, hit[0])
            guides.append(("h", hit[1]))
        scene.set_guides(guides)
        scene.set_swap_target(self._swap_candidate(box.center()))
        return value

    def _swap_candidate(self, point):
        if not self.slot:
            return None
        for other in self.scene().content_items():
            if other is not self and other.slot and other.isVisible() and other.scene_box().contains(point):
                return other
        return None

    # interaction
    def mousePressEvent(self, event):
        scene = self.scene()
        super().mousePressEvent(event)
        if event.button() == Qt.LeftButton and scene is not None:
            self.dragging = True
            self.press_pos = QtCore.QPointF(self.pos())
            scene.interacting = True

    def mouseReleaseEvent(self, event):
        scene = self.scene()
        was_dragging, self.dragging = self.dragging, False
        super().mouseReleaseEvent(event)
        if scene is None:
            return
        scene.interacting = False
        scene.set_guides([])
        target = scene.swap_target
        scene.set_swap_target(None)
        if was_dragging and target is not None and self.slot and self.pos() != self.press_pos:
            scene.swap_requested.emit(self, target, QtCore.QPointF(self.press_pos))
        else:
            scene.interaction_finished.emit()

    def mouseDoubleClickEvent(self, event):
        if self.scene() is not None:
            self.scene().edit_requested.emit(self)
        event.accept()

    def contextMenuEvent(self, event):
        if self.scene() is not None:
            self.scene().context_requested.emit(self, event.screenPos())
        event.accept()

    # resize / rotate gestures, driven by the handle overlay
    def begin_gesture(self, gesture):
        self.gesture = gesture
        self.press_xf = self.sceneTransform()
        self.press_geom = (self.w, self.h)
        self.scene().interacting = True

    def end_gesture(self):
        self.gesture = None
        scene = self.scene()
        if scene is not None:
            scene.interacting = False
            scene.set_guides([])
            scene.set_angle_label(None)
            scene.interaction_finished.emit()

    def gesture_move(self, scene_pos, modifiers):
        if self.gesture == "rotate":
            self._rotate_to(scene_pos, modifiers)
        elif self.gesture is not None:
            self._resize_to(self.gesture, scene_pos, modifiers)

    def _rotate_to(self, scene_pos, modifiers):
        centre = self.press_xf.map(QtCore.QPointF(self.press_geom[0] / 2, self.press_geom[1] / 2))
        angle = math.degrees(math.atan2(scene_pos.y() - centre.y(), scene_pos.x() - centre.x())) + 90.0
        angle = (angle + 180.0) % 360.0 - 180.0
        scene = self.scene()
        snapped = False
        if modifiers & Qt.ShiftModifier:
            angle, snapped = round(angle / 15.0) * 15.0, True
        elif scene is not None and scene.angle_snap:
            nearest = angle_snap.right_angle(angle)
            if nearest is not None:
                angle, snapped = nearest, True
        angle = (angle + 180.0) % 360.0 - 180.0
        self.setRotation(angle)
        if scene is not None:
            scene.set_angle_label(self.mapToScene(self.rotate_point()), angle_snap.label(angle), snapped)

    def _resize_to(self, handle, scene_pos, modifiers):
        """Resize from a handle: the opposite edge/corner stays where it was when the drag began."""
        scene = self.scene()
        hx, hy = handle
        w0, h0 = self.press_geom
        inverse, ok = self.press_xf.inverted()
        if not ok:
            return
        scene_pos = QtCore.QPointF(scene_pos)
        guides = []
        if abs(self.rotation()) < 0.01:
            xs, ys = scene.snap_targets(self)
            if hx != .5:
                hit = scene.snap_axis([scene_pos.x()], xs)
                if hit:
                    scene_pos.setX(scene_pos.x() + hit[0])
                    guides.append(("v", hit[1]))
            if hy != .5:
                hit = scene.snap_axis([scene_pos.y()], ys)
                if hit:
                    scene_pos.setY(scene_pos.y() + hit[0])
                    guides.append(("h", hit[1]))
        scene.set_guides(guides)
        local = inverse.map(scene_pos)
        width = w0 if hx == .5 else (local.x() if hx == 1 else w0 - local.x())
        height = h0 if hy == .5 else (local.y() if hy == 1 else h0 - local.y())
        width, height = max(10.0, width), max(10.0, height)
        if (modifiers & Qt.ShiftModifier) and hx != .5 and hy != .5:
            factor = max(width / w0, height / h0)
            width, height = w0 * factor, h0 * factor
        fx, fy = self.anchor_fraction(hx, hy)
        anchor = self.press_xf.map(QtCore.QPointF(fx * w0, fy * h0))
        self.apply_size(width, height)
        after = self.mapToScene(QtCore.QPointF(fx * self.w, fy * self.h))
        self.setPos(self.pos() + (anchor - after))

    # painting
    def paint(self, painter, option, widget=None):
        self.paint_content(painter)
        scene = self.scene()
        if scene is None or scene.exporting:
            return
        rect = QtCore.QRectF(0, 0, self.w, self.h)
        if scene.swap_target is self:
            painter.fillRect(rect, QtGui.QColor(42, 130, 218, 70))
            painter.setPen(QtGui.QPen(QtGui.QColor("#2a82da"), 5.0 / self.zoom_factor()))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect)
        if self.isSelected() and len(scene.selectedItems()) > 1:    # one item gets the overlay frame instead
            pen = QtGui.QPen(QtGui.QColor("#2a82da"), 0)
            pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect)

    def paint_content(self, painter):
        pass

    # persistence
    def to_dict(self):
        data = {"kind": self.KIND, "x": self.pos().x(), "y": self.pos().y(), "w": self.w, "h": self.h,
                "rot": self.rotation(), "opacity": self.opacity(), "name": self.name,
                "name_custom": self.name_custom, "visible": self.isVisible(), "slot": self.slot}
        data.update(self.extra())
        return data

    def extra(self):
        return {}

    def apply_dict(self, data):
        self.set_size(data.get("w", self.w), data.get("h", self.h))
        self.setPos(data.get("x", 0), data.get("y", 0))
        self.setRotation(data.get("rot", 0))
        self.setOpacity(data.get("opacity", 1.0))
        self.name = data.get("name", self.name)
        self.name_custom = data.get("name_custom", False)
        self.setVisible(data.get("visible", True))
        self.slot = data.get("slot", False)


class ImageItem(BoxItem):
    KIND = "image"
    LABEL = "Photo"
    CROP_HINT = "Drag to move  \u00b7  scroll or drag a corner to zoom  \u00b7  Enter to finish"

    def __init__(self, width, height, key=None):
        super().__init__(width, height)
        self.key = key
        self.zoom = 1.0
        self.focus_x = 0.5
        self.focus_y = 0.5
        self.radius = 0
        self.cropping = False        # crop mode: the whole picture is shown and can be dragged inside the frame
        self._crop_drag = None

    def pixmap(self):
        scene = self.scene()
        return scene.store.pixmap(self.key) if (scene and self.key) else None

    # ---- the picture's rectangle inside the frame (item coordinates); it always covers the frame
    def image_rect(self):
        pixmap = self.pixmap()
        if pixmap is None:
            return None
        scale = max(self.w / pixmap.width(), self.h / pixmap.height()) * self.zoom
        draw_w, draw_h = pixmap.width() * scale, pixmap.height() * scale
        return QtCore.QRectF((self.w - draw_w) * self.focus_x, (self.h - draw_h) * self.focus_y, draw_w, draw_h)

    def set_image_rect(self, rect):
        """Place the picture (its width sets the zoom, its corner the position), kept covering the frame."""
        pixmap = self.pixmap()
        if pixmap is None:
            return
        base = max(self.w / pixmap.width(), self.h / pixmap.height())
        zoom = min(MAX_PHOTO_ZOOM, max(1.0, rect.width() / (pixmap.width() * base)))
        draw_w, draw_h = pixmap.width() * base * zoom, pixmap.height() * base * zoom
        left = min(0.0, max(self.w - draw_w, rect.left()))
        top = min(0.0, max(self.h - draw_h, rect.top()))
        self.prepareGeometryChange()
        self.zoom = zoom
        self.focus_x = left / (self.w - draw_w) if draw_w - self.w > 1e-6 else 0.5
        self.focus_y = top / (self.h - draw_h) if draw_h - self.h > 1e-6 else 0.5
        self.update()
        scene = self.scene()
        if scene is not None:
            scene.crop_changed.emit(self)

    def zoom_at(self, point, factor):
        """Zoom by `factor` keeping the picture point under `point` (item coordinates) where it is."""
        rect = self.image_rect()
        if rect is not None:
            self.set_image_rect(QtCore.QRectF(point.x() - (point.x() - rect.left()) * factor,
                                              point.y() - (point.y() - rect.top()) * factor,
                                              rect.width() * factor, rect.height() * factor))

    def nudge_image(self, dx, dy):
        rect = self.image_rect()
        if rect is not None:
            self.set_image_rect(rect.translated(dx, dy))

    def set_cropping(self, on):
        scene = self.scene()
        if scene is None or on == self.cropping or (on and self.pixmap() is None):
            return
        if on and scene.crop_item is not None and scene.crop_item is not self:
            scene.crop_item.set_cropping(False)
        self.prepareGeometryChange()
        self.cropping = on
        self._crop_drag = None
        self.setFlag(QtWidgets.QGraphicsItem.ItemIsMovable, not on)     # dragging moves the picture, not the frame
        self.setAcceptHoverEvents(on)
        if on:
            scene.crop_item = self
        elif scene.crop_item is self:
            scene.crop_item = None
        scene.sync_overlay()
        self.update()
        scene.crop_changed.emit(self)

    def _crop_corner(self, pos):
        """The corner (0|1, 0|1) of the picture under an item-space point, or None."""
        rect = self.image_rect()
        if rect is None:
            return None
        reach = self.handle_size() * 1.2
        for hx in (0, 1):
            for hy in (0, 1):
                corner = QtCore.QPointF(rect.left() + hx * rect.width(), rect.top() + hy * rect.height())
                if abs(pos.x() - corner.x()) <= reach and abs(pos.y() - corner.y()) <= reach:
                    return hx, hy
        return None

    def boundingRect(self):
        rect = super().boundingRect()
        if self.cropping:
            image = self.image_rect()
            if image is not None:
                unit = 1.0 / self.zoom_factor()
                rect = rect.united(image.adjusted(-8 * unit, -8 * unit, 8 * unit, 8 * unit))
                rect = rect.adjusted(0, 0, 0, 70 * unit)
        return rect

    def shape(self):
        path = super().shape()
        if self.cropping:
            image = self.image_rect()
            if image is not None:
                path.setFillRule(Qt.WindingFill)      # the picture overlaps the frame; odd-even would punch a hole
                path.addRect(image)
        return path

    def mousePressEvent(self, event):
        scene = self.scene()
        if self.cropping and scene is not None and event.button() == Qt.LeftButton:
            rect = self.image_rect()
            corner = self._crop_corner(event.pos())
            self._crop_drag = {"start": QtCore.QPointF(event.pos()), "rect": QtCore.QRectF(rect), "corner": corner}
            scene.interacting = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        drag = self._crop_drag
        if drag is None:
            super().mouseMoveEvent(event)
            return
        rect, pos = drag["rect"], event.pos()
        if drag["corner"] is None:
            delta = pos - drag["start"]
            self.set_image_rect(rect.translated(delta.x(), delta.y()))
        else:
            hx, hy = drag["corner"]
            anchor = QtCore.QPointF(rect.left() + (1 - hx) * rect.width(), rect.top() + (1 - hy) * rect.height())
            factor = max(abs(pos.x() - anchor.x()) / rect.width(), abs(pos.y() - anchor.y()) / rect.height(), 0.05)
            self.set_image_rect(QtCore.QRectF(anchor.x() + (rect.left() - anchor.x()) * factor,
                                              anchor.y() + (rect.top() - anchor.y()) * factor,
                                              rect.width() * factor, rect.height() * factor))
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._crop_drag is not None:
            self._crop_drag = None
            scene = self.scene()
            if scene is not None:
                scene.interacting = False
                scene.interaction_finished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def hoverMoveEvent(self, event):
        corner = self._crop_corner(event.pos()) if self.cropping else None
        if corner is None:
            self.setCursor(Qt.SizeAllCursor)
        else:
            self.setCursor(Qt.SizeFDiagCursor if corner[0] == corner[1] else Qt.SizeBDiagCursor)
        super().hoverMoveEvent(event)

    def mouseDoubleClickEvent(self, event):
        scene = self.scene()
        if scene is not None:
            if self.cropping:
                self.set_cropping(False)
            elif self.pixmap() is not None:
                self.set_cropping(True)
            else:
                scene.edit_requested.emit(self)     # an empty slot: pick a photo
        event.accept()

    def paint_content(self, painter):
        scene = self.scene()
        rect = QtCore.QRectF(0, 0, self.w, self.h)
        pixmap = self.pixmap()
        if pixmap is None:
            if scene and scene.thumbnail:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QtGui.QColor(120, 140, 175, 210))
                painter.drawRoundedRect(rect, self.radius, self.radius)
            elif not (scene and scene.exporting):
                pen = QtGui.QPen(QtGui.QColor("#8a8f98"), 0)
                pen.setStyle(Qt.DashLine)
                painter.setPen(pen)
                painter.setBrush(QtGui.QColor(138, 143, 152, 40))
                painter.drawRoundedRect(rect, self.radius, self.radius)
                painter.setFont(QtGui.QFont("Sans", max(8, int(min(self.w, self.h) / 9))))
                painter.drawText(rect, Qt.AlignCenter | Qt.TextWordWrap, "+\nPick or drop a photo")
            return
        target = self.image_rect()
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        showing_crop = self.cropping and scene is not None and not scene.exporting and not scene.thumbnail
        if showing_crop:
            painter.save()
            painter.setOpacity(painter.opacity() * 0.35)      # the part of the picture outside the frame
            painter.drawPixmap(target, pixmap, QtCore.QRectF(pixmap.rect()))
            painter.restore()
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, self.radius, self.radius)
        painter.save()
        painter.setClipPath(path)
        painter.drawPixmap(target, pixmap, QtCore.QRectF(pixmap.rect()))
        painter.restore()
        if showing_crop:
            self._paint_crop_chrome(painter, target)

    def _paint_crop_chrome(self, painter, image):
        unit = 1.0 / self.zoom_factor()
        frame = QtCore.QRectF(0, 0, self.w, self.h)
        painter.save()
        painter.setBrush(Qt.NoBrush)
        grid = QtGui.QPen(QtGui.QColor(255, 255, 255, 110), 0)
        painter.setPen(grid)
        for n in (1, 2):                                       # rule-of-thirds guides inside the frame
            painter.drawLine(QtCore.QPointF(self.w * n / 3, 0), QtCore.QPointF(self.w * n / 3, self.h))
            painter.drawLine(QtCore.QPointF(0, self.h * n / 3), QtCore.QPointF(self.w, self.h * n / 3))
        painter.setPen(QtGui.QPen(QtGui.QColor("#2a82da"), 1.5 * unit))
        painter.drawRect(image)
        painter.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2.5 * unit))
        painter.drawRect(frame)
        size = self.handle_size() * 1.1
        painter.setPen(QtGui.QPen(QtGui.QColor("#2a82da"), 0))
        painter.setBrush(QtGui.QColor("#ffffff"))
        for hx in (0, 1):
            for hy in (0, 1):
                cx, cy = image.left() + hx * image.width(), image.top() + hy * image.height()
                painter.drawRect(QtCore.QRectF(cx - size / 2, cy - size / 2, size, size))
        font = QtGui.QFont()
        font.setPixelSize(max(2, int(14 * unit)))
        painter.setFont(font)
        metrics = QtGui.QFontMetricsF(font)
        width, height = metrics.horizontalAdvance(self.CROP_HINT) + 20 * unit, metrics.height() + 10 * unit
        pill = QtCore.QRectF(self.w / 2 - width / 2, self.h + 14 * unit, width, height)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QtGui.QColor(30, 33, 38, 225))
        painter.drawRoundedRect(pill, height / 2, height / 2)
        painter.setPen(QtGui.QColor("#ffffff"))
        painter.drawText(pill, Qt.AlignCenter, self.CROP_HINT)
        painter.restore()

    def extra(self):
        return {"key": self.key, "zoom": self.zoom, "fx": self.focus_x, "fy": self.focus_y, "radius": self.radius}

    def apply_dict(self, data):
        self.key = data.get("key")
        self.zoom = data.get("zoom", 1.0)
        self.focus_x = data.get("fx", 0.5)
        self.focus_y = data.get("fy", 0.5)
        self.radius = data.get("radius", 0)
        super().apply_dict(data)


class TextItem(BoxItem):
    """Text drawn as outlines, so it can have a gradient fill, outline, shadow, a box behind it and a curve."""
    KIND = "text"
    LABEL = "Text"
    # The side handles change the wrapping width; the corner handles scale the text itself.
    HANDLES = [(0, 0), (1, 0), (0, 1), (1, 1), (0, .5), (1, .5)]
    SCALED = ("size", "spacing", "outline_width", "shadow_dist", "shadow_blur")

    def __init__(self, width=600, text="Your text"):
        super().__init__(width, 60)
        self.text = text
        self._cache = None
        self.apply_style({})
        self.name = self._title()

    def _title(self):
        first = (self.text or "").strip().splitlines()[0] if (self.text or "").strip() else "Text"
        return "Text: " + (first if len(first) <= 22 else first[:21] + "...")

    # style
    def style_dict(self):
        data = {}
        for key in TEXT_DEFAULTS:
            value = getattr(self, key)
            data[key] = value.name(QtGui.QColor.HexArgb) if isinstance(value, QtGui.QColor) else value
        return data

    def apply_style(self, style):
        merged = dict(TEXT_DEFAULTS)
        merged.update({k: v for k, v in style.items() if k in TEXT_DEFAULTS})
        for key, value in merged.items():
            setattr(self, key, QtGui.QColor(value) if key in COLOR_STYLE_KEYS else value)
        self._cache = None
        self._shadow_cache = None

    def extra_margin(self):
        return self.outline_width + ((self.shadow_dist + self.shadow_blur * 2.5) if self.shadow else 0) + 4

    # layout
    def _font(self):
        font = QtGui.QFont(self.family)
        font.setPixelSize(max(1, int(self.size)))
        font.setBold(self.bold)
        font.setItalic(self.italic)
        font.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, float(self.spacing))
        return font

    def _pad(self):
        return self.size * 0.25 if self.box else 0.0

    def _lines(self, advance, available):
        lines = []
        for paragraph in self.text.split("\n"):
            if self.curve or not paragraph:
                lines.append(paragraph)
                continue
            current = ""
            for word in paragraph.split(" "):
                trial = word if not current else current + " " + word
                if current and advance(trial) > available:
                    lines.append(current)
                    current = word
                else:
                    current = trial
            lines.append(current)
        return lines or [""]

    def layout(self):
        """The glyph outlines (item coordinates), the height of the text block, and the box behind it (or None)."""
        key = (self.text, self.family, self.size, self.bold, self.italic, self.align, self.curve,
               self.spacing, self.box, round(self.w, 2))
        if self._cache is not None and self._cache[0] == key:
            return self._cache[1], self._cache[2], self._cache[3]
        font = self._font()
        metrics = QtGui.QFontMetricsF(font)
        advance = getattr(metrics, "horizontalAdvance", None) or metrics.width
        pad = self._pad()
        available = max(10.0, self.w - 2 * pad)
        line_height, ascent = metrics.height(), metrics.ascent()
        lines = self._lines(advance, available)
        widths = [advance(line) for line in lines]
        arc = abs(self.curve) / 100.0 * math.pi
        curved = arc > 0.01
        sags = [(w / arc) * (1 - math.cos(arc / 2)) if curved and w > 0 else 0.0 for w in widths]
        max_sag = max(sags + [0.0])
        height = 2 * pad + line_height * len(lines) + max_sag
        box_rect = None
        if self.box:
            inner = max(widths + [1.0])
            block = inner + 2 * pad
            block_left = {"left": 0.0, "center": (self.w - block) / 2, "right": self.w - block}[self.align]
            origin = block_left + pad
            box_rect = QtCore.QRectF(block_left, 0.0, block, height)
        else:
            inner, origin = available, 0.0
        path = QtGui.QPainterPath()
        for index, line in enumerate(lines):
            width = widths[index]
            left = origin + {"left": 0.0, "center": (inner - width) / 2, "right": inner - width}[self.align]
            base = pad + index * line_height + ascent
            if curved and width > 0:
                self._add_curved(path, advance, font, line, width, left, base, arc, self.curve > 0, max_sag)
            elif line:
                path.addText(left, base, font, line)
        self._cache = (key, path, height, box_rect)
        return path, height, box_rect

    @staticmethod
    def _add_curved(path, advance, font, line, width, left, base, arc, up, max_sag):
        radius = width / arc
        cx = left + width / 2
        cy = base + radius if up else base + max_sag - radius
        travelled = 0.0
        for char in line:
            char_width = advance(char)
            phi = (travelled + char_width / 2 - width / 2) / radius
            if up:
                x, y, angle = cx + radius * math.sin(phi), cy - radius * math.cos(phi), phi
            else:
                x, y, angle = cx + radius * math.sin(phi), cy + radius * math.cos(phi), -phi
            glyph = QtGui.QPainterPath()
            glyph.addText(-char_width / 2, 0, font, char)
            transform = QtGui.QTransform()
            transform.translate(x, y)
            transform.rotate(math.degrees(angle))
            path.addPath(transform.map(glyph))
            travelled += char_width

    def _blurred_shadow(self, path):
        """The shadow of the text as a softened image, and where its top-left corner goes."""
        key = (self._cache[0], self.shadow_color.rgba(), self.outline_width, self.shadow_blur)
        if self._shadow_cache is not None and self._shadow_cache[0] == key:
            return self._shadow_cache[1], self._shadow_cache[2]
        blur = float(self.shadow_blur)
        bounds = path.boundingRect().adjusted(-blur * 2.5, -blur * 2.5, blur * 2.5, blur * 2.5)
        width, height = max(1, int(math.ceil(bounds.width()))), max(1, int(math.ceil(bounds.height())))
        image = QtGui.QImage(width, height, QtGui.QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QtGui.QPainter(image)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.translate(-bounds.topLeft())
        if self.outline_width > 0:
            pen = QtGui.QPen(self.shadow_color, self.outline_width * 2)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen)
        else:
            painter.setPen(Qt.NoPen)
        painter.setBrush(self.shadow_color)
        painter.drawPath(path)
        painter.end()
        # shrink and grow again (twice) for a smooth blur
        factor = max(2, int(blur * 0.8))
        small = image.scaled(max(1, width // factor), max(1, height // factor), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        tiny = small.scaled(max(1, small.width() // 2), max(1, small.height() // 2), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        soft = tiny.scaled(small.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation).scaled(
            width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self._shadow_cache = (key, soft, bounds.topLeft())
        return soft, bounds.topLeft()

    def refit(self):
        """Text boxes are as tall as their text."""
        self.set_size(self.w, 0)

    def set_text(self, text):
        self.text = text
        self.name = self._title()
        self.refit()

    def apply_size(self, width, height):
        self.prepareGeometryChange()
        self.w = max(40.0, float(width))
        self.h = max(10.0, self.layout()[1])
        self.setTransformOriginPoint(self.w / 2, self.h / 2)
        self.update()
        self._notify()

    def anchor_fraction(self, hx, hy):
        return 1 - hx, (1 - hy if hy != .5 else 0)

    def handle_points(self):
        points = super().handle_points()
        size = self.handle_size()
        if self.h < size * 3.4:
            # a one-line box is too short for corner and side handles to sit apart: move the side ones just outside
            points[(0, .5)] = QtCore.QPointF(-size * 1.2, self.h / 2)
            points[(1, .5)] = QtCore.QPointF(self.w + size * 1.2, self.h / 2)
        return points

    def begin_gesture(self, gesture):
        super().begin_gesture(gesture)
        self.press_style = self.style_dict()

    def _resize_to(self, handle, scene_pos, modifiers):
        hx, hy = handle
        if hy == .5:
            super()._resize_to(handle, scene_pos, modifiers)
            return
        inverse, ok = self.press_xf.inverted()
        if not ok:
            return
        local = inverse.map(QtCore.QPointF(scene_pos))
        w0, h0 = self.press_geom
        wide = (local.x() if hx == 1 else w0 - local.x()) / max(w0, 1.0)
        tall = (local.y() if hy == 1 else h0 - local.y()) / max(h0, 1.0)
        base = self.press_style
        size = int(round(min(MAX_TEXT_SIZE, max(MIN_TEXT_SIZE, base["size"] * max(wide, tall)))))
        factor = size / float(base["size"])
        for key in self.SCALED:
            setattr(self, key, int(round(base[key] * factor)))
        self._cache = None
        self._shadow_cache = None
        fx, fy = self.anchor_fraction(hx, hy)
        anchor = self.press_xf.map(QtCore.QPointF(fx * w0, fy * h0))
        self.apply_size(w0 * factor, 0)
        after = self.mapToScene(QtCore.QPointF(fx * self.w, fy * self.h))
        self.setPos(self.pos() + (anchor - after))

    # painting
    def paint_content(self, painter):
        path, _height, box_rect = self.layout()
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        if box_rect is not None:
            painter.setPen(Qt.NoPen)
            painter.setBrush(self.box_color)
            radius = self.size * self.box_radius / 100.0
            painter.drawRoundedRect(box_rect, radius, radius)
        if self.shadow and self.shadow_blur > 0:
            image, origin = self._blurred_shadow(path)
            painter.drawImage(origin + QtCore.QPointF(self.shadow_dist, self.shadow_dist), image)
        elif self.shadow:
            pen = QtGui.QPen(self.shadow_color, self.outline_width * 2) if self.outline_width > 0 else QtGui.QPen(Qt.NoPen)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(self.shadow_color)
            painter.drawPath(path.translated(self.shadow_dist, self.shadow_dist))
        if self.outline_width > 0:
            pen = QtGui.QPen(self.outline_color, self.outline_width * 2)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
        if self.gradient:
            fill = QtGui.QLinearGradient(0, 0, 0, self.h)
            fill.setColorAt(0.0, self.color)
            fill.setColorAt(1.0, self.color2)
            brush = QtGui.QBrush(fill)
        else:
            brush = QtGui.QBrush(self.color)
        painter.setPen(Qt.NoPen)
        painter.setBrush(brush)
        painter.drawPath(path)
        painter.restore()

    def extra(self):
        data = {"text": self.text}
        data.update(self.style_dict())
        return data

    def apply_dict(self, data):
        self.text = data.get("text", "")
        self.apply_style(data)
        super().apply_dict(data)
        self.refit()


class ShapeItem(BoxItem):
    KIND = "shape"
    LABEL = "Shape"

    def __init__(self, width=400, height=240):
        super().__init__(width, height)
        self.color = QtGui.QColor("#2a82da")
        self.radius = 0
        self.ellipse = False
        self.arrow = False
        self.line = 11             # arrow line thickness, as a percentage of the arrow's height

    def paint_content(self, painter):
        painter.setPen(Qt.NoPen)
        painter.setBrush(self.color)
        rect = QtCore.QRectF(0, 0, self.w, self.h)
        if self.arrow:
            # a thin line with an open arrow head, like the arrows drawn in TikTok
            thickness = max(3.0, self.h * self.line / 100.0)
            pen = QtGui.QPen(self.color, thickness)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            head = min(self.h * 0.55, self.w * 0.4)
            edge = thickness / 2
            painter.drawLine(QtCore.QPointF(edge, self.h / 2), QtCore.QPointF(self.w - edge, self.h / 2))
            painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(self.w - head, edge), QtCore.QPointF(self.w - edge, self.h / 2),
                                                  QtCore.QPointF(self.w - head, self.h - edge)]))
        elif self.ellipse:
            painter.drawEllipse(rect)
        else:
            painter.drawRoundedRect(rect, self.radius, self.radius)

    def extra(self):
        return {"color": self.color.name(QtGui.QColor.HexArgb), "radius": self.radius, "ellipse": self.ellipse,
                "arrow": self.arrow, "line": self.line}

    def apply_dict(self, data):
        self.color = QtGui.QColor(data.get("color", "#2a82da"))
        self.radius = data.get("radius", 0)
        self.ellipse = data.get("ellipse", False)
        self.arrow = data.get("arrow", False)
        self.line = data.get("line", 11)
        super().apply_dict(data)


ITEM_KINDS = {cls.KIND: cls for cls in (ImageItem, TextItem, ShapeItem)}


def item_from_dict(data):
    cls = ITEM_KINDS.get(data.get("kind"))
    if cls is None:
        return None
    item = cls(data.get("w", 100), data.get("h", 100)) if cls is not TextItem else TextItem(data.get("w", 600))
    item.apply_dict(data)
    return item


# ---------------------------------------------------------------- built-in canvas templates (TikTok photo posts)
FONT_XB = "Manrope ExtraBold"
FONT_SB = "Manrope SemiBold"
FONT_MD = "Manrope Medium"
SOFT_SHADOW = {"shadow": True, "shadow_color": "#8c000000", "shadow_dist": 3, "shadow_blur": 10}
WHITE_TEXT = dict(SOFT_SHADOW, color="#ffffffff")
GOLD_TEXT = dict(SOFT_SHADOW, gradient=True, color="#ffffe07a", color2="#fff2aa22", shadow_blur=14)


def _text(name, text, x, y, width, **style):
    item = TextItem(width, text)
    base = {"family": FONT_XB, "bold": False, "align": "center"}
    base.update(style)
    item.apply_style(base)
    item.set_text(text)
    item.setPos(x, y)
    item.name, item.name_custom = name, True
    return item


def _photo(name, x, y, width, height, slot=True, radius=0, custom=False):
    item = ImageItem(width, height, None)
    item.setPos(x, y)
    item.name, item.slot, item.radius, item.name_custom = name, slot, radius, custom
    return item


def _arrow(cx, cy, rotation, width=170, height=60):
    item = ShapeItem(width, height)
    item.arrow = True
    item.color = QtGui.QColor("#ffffffff")
    item.setPos(cx - width / 2, cy - height / 2)
    item.setRotation(rotation)
    item.name, item.name_custom = "Arrow", True
    return item


def builtin_canvas_templates():
    """Ready-made 1080 x 1920 designs: a route with a map, a city-hop route, and two title layouts."""
    templates = []

    def add(tid, name, items):
        templates.append({"id": "builtin:" + tid, "name": name, "w": 1080, "h": 1920, "builtin": True,
                          "page": {"bg": "#1a1a1a", "items": [i.to_dict() for i in items]}})

    # 1. four photos, a title and a resizable map frame in the middle
    items = [_photo("Photo %d" % (n + 1), (n % 2) * 540, (n // 2) * 960, 540, 960) for n in range(4)]
    items.append(_photo("Map frame", 208, 920, 664, 632, slot=False, radius=0, custom=True))
    items.append(_text("Title", "The route:", 0, 805, 1080, size=64, **WHITE_TEXT))
    items.append(_text("Caption", "We hired the bikes for four hours so cycled half around, and then back.",
                       140, 1585, 800, family=FONT_MD, size=38, **WHITE_TEXT))
    add("route-map", "Route with map (4 photos)", items)

    # 2. six photos in a zig-zag with place labels, travel times and arrows
    order = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 2), (1, 2)]
    items = [_photo("Photo %d" % (n + 1), col * 540, row * 640, 540, 640) for n, (col, row) in enumerate(order)]
    for n, (col, row) in enumerate(order):
        x, y = col * 540 + 36, row * 640 + 200
        items.append(_text("Place %d" % (n + 1), "City, Country", x, y, 468, size=46, align="left", color="#ff111111",
                           box=True, box_color="#ffffffff", box_radius=25))
        items.append(_text("Travel %d" % (n + 1), "3 hour train", x, y + 104, 468, size=50, align="left", **WHITE_TEXT))
    for cx, cy, rot in ((540, 470, 0), (828, 700, 90), (540, 1090, 180), (270, 1285, 90), (540, 1770, 0)):
        items.append(_arrow(cx, cy, rot))
    add("city-hop", "City-hop route (6 photos)", items)

    # 3. one photo: video title (white, slightly curved), destination (gold) and place line
    items = [_photo("Background photo", 0, 0, 1080, 1920)]
    items.append(_text("Title", "Title of video goes here", 60, 180, 960, size=60, curve=25, **WHITE_TEXT))
    items.append(_text("Destination", "Destination", 60, 300, 960, size=128, **GOLD_TEXT))
    items.append(_text("Place", "City, Country", 60, 500, 960, family=FONT_SB, size=54, **dict(WHITE_TEXT, color="#fffffef0")))
    add("destination", "Destination title", items)

    # 4. one photo: country name in gold with a white line under it
    items = [_photo("Background photo", 0, 0, 1080, 1920)]
    items.append(_text("Country", "COUNTRY", 60, 240, 960, size=190, spacing=3, **GOLD_TEXT))
    items.append(_text("Subtitle", "Title goes here", 60, 520, 960, family=FONT_SB, size=64, **WHITE_TEXT))
    add("country", "Country title", items)
    return templates


def fill_scene(scene, page):
    """Create the items of a page dict inside a scene."""
    scene.set_background(page.get("bg", "#ffffff"))
    for z, data in enumerate(page.get("items", [])):
        item = item_from_dict(data)
        if item is not None:
            item.setZValue(z)
            scene.addItem(item)


def text_thumb_pixmap(style, sample, store):
    """A small card picture of a text style on a grey background (used by the text galleries)."""
    scene = PageScene(220, 108, store)
    scene.set_background("#4a4f58")
    item = TextItem(200, sample)
    factor = 44.0 / max(8.0, float(style.get("size", TEXT_DEFAULTS["size"])))
    scaled = dict(style)
    scaled.update(size=44, align="center",
                  outline_width=style.get("outline_width", 0) * factor,
                  shadow_dist=style.get("shadow_dist", TEXT_DEFAULTS["shadow_dist"]) * factor,
                  shadow_blur=style.get("shadow_blur", 0) * factor,
                  spacing=style.get("spacing", 0) * factor)
    item.apply_style(scaled)
    item.set_text(sample)
    item.setPos(10, max(2.0, (108 - item.h) / 2))
    scene.addItem(item)
    pixmap = QtGui.QPixmap.fromImage(render_scene(scene))
    scene.deleteLater()
    return pixmap


def scaled_text_style(style, builtin, width):
    """Built-in styles are drawn for a 1080 px canvas; scale them to a canvas `width` pixels wide."""
    style = dict(style)
    if builtin:
        factor = width / 1080.0
        for key in ("size", "outline_width", "shadow_dist", "shadow_blur", "spacing"):
            if key in style:
                style[key] = style[key] * factor
    return style


def render_text_overlay(style, text, builtin, width, path):
    """Save `text` in `style` as a transparent PNG sized to the text (for use as a title clip)."""
    scene = PageScene(10, 10, ImageStore())
    item = TextItem(width * 0.8, text)
    item.apply_style(scaled_text_style(style, builtin, width))
    item.set_text(text)
    margin = int(item.extra_margin()) + 8
    scene.set_canvas_size(int(item.w) + 2 * margin, int(item.h) + 2 * margin)
    scene.set_background("#00000000")
    item.setPos(margin, margin)
    scene.addItem(item)
    image = render_scene(scene, 1.0, transparent=True)
    scene.deleteLater()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return image.save(path, "PNG")


def render_scene(scene, scale=1.0, thumbnail=False, transparent=False):
    """Render the canvas area of a scene to a QImage."""
    was_exporting = scene.exporting
    scene.exporting = not thumbnail     # previews keep the empty-slot blocks
    scene.thumbnail = thumbnail
    selected = scene.selectedItems()
    # The selection is only hidden while painting; without blocking the signal the properties panel flips to
    # its empty page and back, which also closes any dropdown the user has open in it.
    was_blocked = scene.blockSignals(True)
    scene.clearSelection()
    width, height = int(scene.canvas.width() * scale), int(scene.canvas.height() * scale)
    image = QtGui.QImage(max(width, 1), max(height, 1),
                         QtGui.QImage.Format_ARGB32_Premultiplied if transparent else QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor(0, 0, 0, 0) if transparent else QtGui.QColor("#ffffff"))
    painter = QtGui.QPainter(image)
    painter.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform
                           | QtGui.QPainter.TextAntialiasing)
    scene.render(painter, QtCore.QRectF(0, 0, width, height), scene.canvas)
    painter.end()
    scene.exporting = was_exporting
    scene.thumbnail = False
    for item in selected:
        item.setSelected(True)
    scene.blockSignals(was_blocked)
    return image


class _InlineListMixin:
    """A combo box whose list is a plain child widget of the window instead of a popup window.

    Popup windows are dismissed whenever the system moves activation or the mouse release lands oddly; this list
    only closes when an item is chosen, the user clicks elsewhere, or Escape is pressed."""
    MAX_ROWS = 10

    def showPopup(self):
        if getattr(self, "_inline_list", None) is not None:
            self.hidePopup()
            return
        host = self.window()
        from windows.editor_widgets import RoundedItemDelegate
        previews = isinstance(self, QtWidgets.QFontComboBox)
        row_height = 32 if previews else 30
        listing = QtWidgets.QListWidget(host)
        listing.setFocusPolicy(Qt.NoFocus)
        listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        listing.setMouseTracking(True)
        listing.setUniformItemSizes(True)
        listing.setStyleSheet("QListWidget { border: 1px solid #2f8cff; border-radius: 10px; background: #141923;"
                              " outline: 0; padding: 3px; }")
        listing.setItemDelegate(RoundedItemDelegate(listing, preview_fonts=previews, row_height=row_height))
        for i in range(self.count()):
            listing.addItem(self.itemText(i))
        listing.setCurrentRow(self.currentIndex())
        listing.scrollToItem(listing.currentItem(), QtWidgets.QAbstractItemView.PositionAtCenter)
        rows = max(1, min(self.count(), self.MAX_ROWS))
        height = rows * row_height + 10 if self.count() else 24
        width = max(self.width(), 260 if previews else 180)
        origin = self.mapTo(host, QtCore.QPoint(0, self.height()))
        if origin.y() + height > host.height():
            origin = self.mapTo(host, QtCore.QPoint(0, -height))
        listing.setGeometry(origin.x(), max(0, origin.y()), min(width, host.width() - origin.x()), height)
        listing.itemClicked.connect(lambda item: self._choose(listing.row(item)))
        listing.show()
        listing.raise_()
        self._inline_list = listing
        QtWidgets.QApplication.instance().installEventFilter(self)

    def hidePopup(self):
        listing = getattr(self, "_inline_list", None)
        if listing is None:
            return
        self._inline_list = None
        QtWidgets.QApplication.instance().removeEventFilter(self)
        listing.hide()
        listing.deleteLater()

    def _choose(self, row):
        self.hidePopup()
        if 0 <= row < self.count():
            self.setCurrentIndex(row)
            self.activated.emit(row)

    def eventFilter(self, watched, event):
        listing = getattr(self, "_inline_list", None)
        if listing is not None:
            kind = event.type()
            if kind == QtCore.QEvent.MouseButtonPress:
                target = watched if isinstance(watched, QtWidgets.QWidget) else None
                inside = target is not None and (target is listing or listing.isAncestorOf(target))
                if not inside and target is not self and not self.isAncestorOf(target or self):
                    self.hidePopup()
            elif kind == QtCore.QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self.hidePopup()
                return True
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        self.hidePopup()
        super().hideEvent(event)


class InlineComboBox(_InlineListMixin, QtWidgets.QComboBox):
    pass


class InlineFontComboBox(_InlineListMixin, QtWidgets.QFontComboBox):
    pass


class SizeCombo(InlineComboBox):
    """An editable list of sizes that behaves like a spin box (value / setValue / valueChanged)."""
    valueChanged = pyqtSignal(int)

    def __init__(self, low=MIN_TEXT_SIZE, high=MAX_TEXT_SIZE, sizes=FONT_SIZES, parent=None):
        super().__init__(parent)
        self._low, self._high, self._value = low, high, low
        self.setEditable(True)
        self.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.lineEdit().setValidator(QtGui.QIntValidator(0, 99999, self))
        for size in sizes:
            self.addItem(str(size), size)
        self.activated.connect(lambda _=0: self._commit())
        self.lineEdit().editingFinished.connect(self._commit)

    def value(self):
        return self._value

    def setValue(self, value):
        self._value = max(self._low, min(self._high, int(value)))
        blocked = self.blockSignals(True)
        index = self.findData(self._value)
        if index >= 0:
            self.setCurrentIndex(index)
        self.setEditText(str(self._value))
        self.blockSignals(blocked)

    def _commit(self):
        try:
            value = max(self._low, min(self._high, int(self.currentText().strip())))
        except ValueError:
            value = self._value
        blocked = self.blockSignals(True)
        self.setEditText(str(value))
        self.blockSignals(blocked)
        if value != self._value:
            self._value = value
            self.valueChanged.emit(value)


class FitStack(QtWidgets.QWidget):
    """Like a stacked widget, but only as big as the page showing. (A real one reports the size of its biggest
    page, which left the properties cards stretched whenever a short page was shown.)"""
    currentChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        box = QtWidgets.QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        self._pages = []
        self._index = -1

    def addWidget(self, page):
        self._pages.append(page)
        self.layout().addWidget(page)
        if self._index < 0:
            self._index = 0
        else:
            page.hide()
        return len(self._pages) - 1

    def count(self):
        return len(self._pages)

    def widget(self, index):
        return self._pages[index] if 0 <= index < len(self._pages) else None

    def currentIndex(self):
        return self._index

    def currentWidget(self):
        return self.widget(self._index)

    def setCurrentIndex(self, index):
        if index == self._index or not 0 <= index < len(self._pages):
            return
        old = self.currentWidget()
        self._index = index
        if old is not None:
            old.hide()
        self._pages[index].show()
        self.refit()
        self.currentChanged.emit(index)

    def refit(self):
        """Tell every layout above (up to the scroll area, if any) that this stack's size changed. A hidden
        parent would otherwise keep the size it cached for the previous page."""
        widget = self
        while widget is not None and not widget.isWindow():
            widget.updateGeometry()
            if widget.layout() is not None:
                widget.layout().invalidate()
            parent = widget.parentWidget()
            if parent is not None and isinstance(parent.parentWidget(), QtWidgets.QAbstractScrollArea):
                break
            widget = parent


class _PopupGuard(QtCore.QObject):
    """Keeps a combo box's list open when the mouse release that follows the opening click lands on it."""
    GRACE_MS = 350

    def __init__(self, combo):
        super().__init__(combo)
        self._opened = QtCore.QElapsedTimer()
        view = combo.view()
        self._targets = (view, view.viewport(), view.window())
        for target in self._targets:
            target.installEventFilter(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QtCore.QEvent.Show and watched is self._targets[2]:
            self._opened.start()
        elif (kind == QtCore.QEvent.MouseButtonRelease and self._opened.isValid()
                and self._opened.elapsed() < self.GRACE_MS):
            return True
        return False


def stabilize_combos(widget):
    """Put a popup guard on every combo box under `widget`."""
    for combo in widget.findChildren(QtWidgets.QComboBox):
        if not combo.property("popupGuarded"):
            combo.setProperty("popupGuarded", True)
            _PopupGuard(combo)


class ColorButton(QtWidgets.QPushButton):
    changed = pyqtSignal(QtGui.QColor)

    def __init__(self, color="#ffffff", parent=None):
        super().__init__(parent)
        self.setMinimumWidth(48)
        self.setCursor(Qt.PointingHandCursor)
        self._color = QtGui.QColor(color)
        self._paint()
        self.clicked.connect(self._pick)

    def color(self):
        return QtGui.QColor(self._color)

    def set_color(self, color):
        self._color = QtGui.QColor(color)
        self._paint()

    def _paint(self):
        # Scoped by object name so the colour never leaks into dialogs opened from this button
        self.setObjectName("colorSwatchButton")
        self.setStyleSheet("QPushButton#colorSwatchButton { background-color: %s; border: 1px solid rgba(255, 255, 255, 70);"
                           " border-radius: 7px; min-height: 22px; padding: 0; }"
                           "QPushButton#colorSwatchButton:hover { border: 2px solid #ffffff; }"
                           % self._color.name())

    def _pick(self):
        from windows.editor_widgets import ColorPickerDialog
        color = ColorPickerDialog.get_color(self._color, self.window(), "Choose colour")
        if color.isValid():
            self.set_color(color)
            self.changed.emit(color)


class LibraryList(QtWidgets.QListWidget):
    """A list of picture cards that can be dragged onto the canvas (the data is the picture key)."""
    MIME = "application/x-openshot-thumb-key"

    def mimeTypes(self):
        return [self.MIME]

    def mimeData(self, items):
        data = QtCore.QMimeData()
        keys = [i.data(Qt.UserRole) for i in items if isinstance(i.data(Qt.UserRole), str)]
        data.setData(self.MIME, "\n".join(keys).encode("utf-8"))
        return data

    # Picture files dragged in from Explorer (or any file manager) are added to the list.
    files_dropped = pyqtSignal(list)

    @staticmethod
    def _local_paths(mime):
        return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()] if mime.hasUrls() else []

    def dragEnterEvent(self, event):
        if self._local_paths(event.mimeData()):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._local_paths(event.mimeData()):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = self._local_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        event.setDropAction(Qt.CopyAction)
        event.accept()
        self.files_dropped.emit(paths)


class TextEditDialog(QtWidgets.QDialog):
    """Edit a text layer's words. Cancel is on the left and OK on the right."""

    def __init__(self, parent, title, text):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(420, 240)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel("Text"))
        self.edit = QtWidgets.QPlainTextEdit()
        self.edit.setPlainText(text)
        self.edit.selectAll()
        layout.addWidget(self.edit, 1)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        cancel = QtWidgets.QPushButton("Cancel")
        ok = QtWidgets.QPushButton("OK")
        ok.setDefault(True)
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        layout.addLayout(row)

    @staticmethod
    def get_text(parent, title, text):
        dialog = TextEditDialog(parent, title, text)
        accepted = dialog.exec_() == QtWidgets.QDialog.Accepted
        return dialog.edit.toPlainText(), accepted


class CanvasView(QtWidgets.QGraphicsView):
    files_dropped = pyqtSignal(list, QtCore.QPointF)
    keys_dropped = pyqtSignal(list, QtCore.QPointF)
    delete_pressed = pyqtSignal()
    zoom_changed = pyqtSignal(float)

    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform
                            | QtGui.QPainter.TextAntialiasing)
        self.setAcceptDrops(True)
        self.setBackgroundBrush(QtGui.QBrush(QtGui.QColor("#2b2e33")))
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setDragMode(QtWidgets.QGraphicsView.RubberBandDrag)
        self._user_zoom = False      # the page was zoomed by hand, so resizing the window keeps that zoom
        self._pan_from = None

    def _zoom_state(self):
        scene = self.scene()
        scene.zoom = self.transform().m11()
        scene.sync_overlay()
        scene.update()
        self.zoom_changed.emit(scene.zoom)

    def fit(self):
        scene = self.scene()
        if scene is None:
            return
        self._user_zoom = False
        self.setTransformationAnchor(QtWidgets.QGraphicsView.AnchorViewCenter)
        self.fitInView(scene.canvas.adjusted(-70, -70, 70, 70), Qt.KeepAspectRatio)
        self._zoom_state()

    def zoom_to(self, level, at_cursor=False):
        level = max(ZOOM_MIN, min(ZOOM_MAX, level))
        current = self.transform().m11()
        if current <= 0 or abs(level - current) < 1e-6:
            return
        self.setTransformationAnchor(QtWidgets.QGraphicsView.AnchorUnderMouse if at_cursor
                                     else QtWidgets.QGraphicsView.AnchorViewCenter)
        factor = level / current
        self.scale(factor, factor)
        self._user_zoom = True
        self._zoom_state()

    def zoom_by(self, factor, at_cursor=False):
        self.zoom_to(self.transform().m11() * factor, at_cursor)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._user_zoom:
            self.fit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            self.zoom_by(1.15 ** (event.angleDelta().y() / 120.0), True)
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MiddleButton:       # middle-drag pans a zoomed page
            self._pan_from = event.pos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pan_from is not None:
            delta = event.pos() - self._pan_from
            self._pan_from = event.pos()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MiddleButton and self._pan_from is not None:
            self._pan_from = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)
        scene = self.scene()
        target = scene.overlay.target if scene is not None else None
        if target is not None and target.gesture is not None:
            target.end_gesture()
        elif scene is not None and scene.angle_label is not None:
            scene.set_angle_label(None)

    def keyPressEvent(self, event):
        key = event.key()
        crop = getattr(self.scene(), "crop_item", None)
        if crop is not None and crop.scene() is self.scene():
            if key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
                crop.set_cropping(False)
                return
            step = 10 if event.modifiers() & Qt.ShiftModifier else 1
            move = {Qt.Key_Left: (-step, 0), Qt.Key_Right: (step, 0), Qt.Key_Up: (0, -step), Qt.Key_Down: (0, step)}.get(key)
            if move:
                crop.nudge_image(*move)
                return
        if key in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_pressed.emit()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            boxes = [i for i in self.scene().selectedItems() if isinstance(i, BoxItem)]
            if len(boxes) == 1:
                self.scene().edit_requested.emit(boxes[0])
                return
        if key == Qt.Key_Escape:
            self.scene().clearSelection()
            return
        step = 10 if event.modifiers() & Qt.ShiftModifier else 1
        delta = {Qt.Key_Left: (-step, 0), Qt.Key_Right: (step, 0), Qt.Key_Up: (0, -step), Qt.Key_Down: (0, step)}.get(key)
        if delta and self.scene().selectedItems():
            for item in self.scene().selectedItems():
                item.moveBy(*delta)
            return
        super().keyPressEvent(event)

    @staticmethod
    def _accepts(event):
        mime = event.mimeData()
        return mime.hasUrls() or mime.hasFormat(LibraryList.MIME)

    def dragEnterEvent(self, event):
        if self._accepts(event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if self._accepts(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(LibraryList.MIME):
            keys = bytes(mime.data(LibraryList.MIME)).decode("utf-8").split("\n")
            self.keys_dropped.emit([k for k in keys if k], self.mapToScene(event.pos()))
            event.acceptProposedAction()
            return
        paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths, self.mapToScene(event.pos()))
            event.acceptProposedAction()


class PageStrip(QtWidgets.QListWidget):
    """The pages along the bottom. Drag a page to a new place to reorder; the line shows where it will land."""

    page_moved = QtCore.pyqtSignal(int, int)      # from row, to row (the row the page ends up in)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)
        self._drop_x = None

    def _insert_row(self, pos):
        """Which gap (0..count) a position along the strip is closest to."""
        for row in range(self.count()):
            rect = self.visualItemRect(self.item(row))
            if pos.x() < rect.center().x():
                return row
        return self.count()

    def _gap_x(self, gap):
        if not self.count():
            return 0
        if gap >= self.count():
            return self.visualItemRect(self.item(self.count() - 1)).right() + 2
        return self.visualItemRect(self.item(gap)).left() - 2

    def dragEnterEvent(self, event):
        if event.source() is self:
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.source() is self:
            self._drop_x = self._gap_x(self._insert_row(event.pos()))
            self.viewport().update()
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._drop_x = None
        self.viewport().update()

    def dropEvent(self, event):
        # Reordering is done by the editor (it owns the pages), not by Qt moving the list rows
        gap = self._insert_row(event.pos())
        self._drop_x = None
        self.viewport().update()
        source = self.currentRow()
        event.setDropAction(Qt.IgnoreAction)
        event.ignore()
        if source < 0:
            return
        target = gap - 1 if gap > source else gap
        if target != source:
            self.page_moved.emit(source, target)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_x is not None:
            painter = QtGui.QPainter(self.viewport())
            painter.fillRect(QtCore.QRect(int(self._drop_x) - 1, 2, 3, self.viewport().height() - 4),
                             QtGui.QColor("#0078FF"))
            painter.end()


class ThumbnailEditor(QtWidgets.QWidget):
    """Canvas, side panels, layers/properties and the page strip."""

    def __init__(self, main_window=None, parent=None):
        super().__init__(parent)
        load_brand_fonts()
        self.main_window = main_window
        self.builtin_templates = builtin_canvas_templates()
        self.store = ImageStore()
        self.templates = TemplateStore()
        self.library = []       # picture keys shown as cards in the Photos panel
        self.text_thumbs = {}
        self.width_px, self.height_px = CANVAS_PRESETS[0][1], CANVAS_PRESETS[0][2]
        self.pages = [{"bg": "#ffffff", "items": []}]
        self.current = 0
        # Page sets: separate collections of pages in one design (say one per city), sharing the canvas size,
        # pictures and templates. self.pages is always the open set's pages; the others wait in self.sets.
        self.sets = [{"id": uuid.uuid4().hex[:8], "name": "Main", "pages": None}]
        self.set_index = 0
        self.frame_keys = []
        self._loading = False
        self._restoring = False
        self._temp_dir = None
        self._history = []     # [(state json, page being edited)], newest last
        self._future = []
        self._phist = {}       # per-page undo lists: page uid -> [page state json], newest last
        self._pfuture = {}
        self._clean_key = None      # the design as last saved, opened or started new
        # _clean_key only describes the OPEN set (each set switch restarts the undo list), so changes made in
        # other sets, and set add/rename/delete/reorder, are remembered here until the project is saved.
        self._sets_dirty = False
        self._copied_payload = None
        self._copied_page = None
        self._paste_count = 0

        self.scene = PageScene(self.width_px, self.height_px, self.store, self)
        self.scene.selectionChanged.connect(self._on_selection_changed)
        self.scene.geometry_changed.connect(self._on_geometry_changed)
        self.scene.edit_requested.connect(self._edit_item)
        self.scene.crop_changed.connect(self._on_crop_changed)
        self.scene.interaction_finished.connect(self.commit)
        self.scene.swap_requested.connect(self._on_swap)
        self.scene.context_requested.connect(self._show_item_menu)
        self.view = CanvasView(self.scene, self)
        self.view.files_dropped.connect(self._on_files_dropped)
        self.view.keys_dropped.connect(self._on_keys_dropped)
        self.view.delete_pressed.connect(self.delete_selected)

        self._thumb_timer = QtCore.QTimer(self)
        self._thumb_timer.setSingleShot(True)
        self._thumb_timer.setInterval(350)
        self._thumb_timer.timeout.connect(self._refresh_current_page_thumb)
        self._commit_timer = QtCore.QTimer(self)
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(300)
        self._commit_timer.timeout.connect(self.commit)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addLayout(self._build_header())
        body = QtWidgets.QHBoxLayout()
        body.addWidget(self._build_rail())
        centre_widget = QtWidgets.QWidget()
        centre = QtWidgets.QVBoxLayout(centre_widget)
        centre.setContentsMargins(0, 0, 0, 0)
        # the pages strip can be made taller or shorter by dragging the divider above it
        centre_split = QtWidgets.QSplitter(Qt.Vertical)
        centre_split.setChildrenCollapsible(False)
        centre_split.addWidget(self.view)
        strip = self._build_pages_strip()
        strip.setMinimumHeight(118)    # the page-set tabs plus the three page buttons
        centre_split.addWidget(strip)
        centre_split.setStretchFactor(0, 1)
        centre_split.setStretchFactor(1, 0)
        centre.addWidget(centre_split, 1)
        centre_split.setSizes([700, 142])
        self.centre_splitter = centre_split
        # the left panel, the canvas and the right panel can be resized by dragging the dividers
        splitter = QtWidgets.QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_flyout())
        splitter.addWidget(centre_widget)
        splitter.addWidget(self._build_side_panel())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([250, 800, 260])
        self.splitter = splitter
        # visible, easy-to-grab dividers (the default ones are a hairline in the dark theme)
        handle_style = ("QSplitter::handle { background: #2b3445; border-radius: 2px; }"
                        "QSplitter::handle:hover { background: #2f8cff; }"
                        "QSplitter::handle:horizontal { margin: 0 1px; }"
                        "QSplitter::handle:vertical { margin: 1px 0; }")
        for split in (splitter, centre_split):
            split.setHandleWidth(7)
            split.setStyleSheet(handle_style)
        body.addWidget(splitter, 1)
        layout.addLayout(body, 1)

        for label in self.findChildren(QtWidgets.QLabel):
            label.setWordWrap(True)
        for key, name in EDITOR_SHORTCUTS:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(getattr(self, name))
        self._refresh_pages_list()
        self._refresh_layers()
        self._on_selection_changed()
        self.refresh_templates()
        self.refresh_text_gallery()
        self.commit()

    # ------------------------------------------------------------------ UI construction
    def _build_header(self):
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Canvas"))
        self.preset_combo = InlineComboBox()
        for name, w, h in CANVAS_PRESETS:
            self.preset_combo.addItem("%s  (%d x %d)" % (name, w, h), (w, h))
        self.preset_combo.addItem("Custom size...", None)
        self.preset_combo.setCurrentIndex(0)
        self.preset_combo.activated.connect(self._on_preset)
        row.addWidget(self.preset_combo)
        self.undo_button = QtWidgets.QPushButton("Undo")
        self.undo_button.setToolTip("Undo (Ctrl+Z)")
        self.undo_button.clicked.connect(self.undo)
        self.redo_button = QtWidgets.QPushButton("Redo")
        self.redo_button.setToolTip("Redo (Ctrl+Y)")
        self.redo_button.clicked.connect(self.redo)
        row.addWidget(self.undo_button)
        row.addWidget(self.redo_button)
        self.snap_angle_check = QtWidgets.QCheckBox("Snap angles")
        self.snap_angle_check.setToolTip("Snap rotation to 0, 90, 180 and 270 degrees. Hold Shift while rotating for 15 degree steps.")
        self.snap_angle_check.setChecked(angle_snap.enabled)
        self.snap_angle_check.toggled.connect(angle_snap.set_enabled)
        angle_snap.add_listener(self._on_angle_snap)
        row.addWidget(self.snap_angle_check)
        zoom_out = QtWidgets.QToolButton()
        zoom_out.setText("\u2212")
        zoom_out.setToolTip("Zoom out (Ctrl+-, or Ctrl+scroll)")
        zoom_out.clicked.connect(self.zoom_out)
        self.zoom_button = QtWidgets.QToolButton()
        self.zoom_button.setToolTip("Zoom. Ctrl+0 fits the page, Ctrl+1 shows it at full size. Middle-drag moves a zoomed page.")
        self.zoom_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.zoom_button.setMinimumWidth(64)
        zoom_menu = QtWidgets.QMenu(self.zoom_button)
        zoom_menu.addAction("Fit page", self.zoom_fit)
        zoom_menu.addAction("Full size (100%)", self.zoom_actual)
        zoom_menu.addSeparator()
        for percent in (25, 50, 75, 150, 200, 400):
            zoom_menu.addAction("%d%%" % percent, lambda p=percent: self.view.zoom_to(p / 100.0))
        self.zoom_button.setMenu(zoom_menu)
        zoom_in = QtWidgets.QToolButton()
        zoom_in.setText("+")
        zoom_in.setToolTip("Zoom in (Ctrl+=, or Ctrl+scroll)")
        zoom_in.clicked.connect(self.zoom_in)
        for widget in (zoom_out, self.zoom_button, zoom_in):
            row.addWidget(widget)
        self.view.zoom_changed.connect(self._on_zoom)
        self._on_zoom(self.view.transform().m11())
        row.addStretch(1)
        for text, slot in (("Open design...", self.open_design), ("Save design...", self.save_design)):
            button = QtWidgets.QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        zones = QtWidgets.QToolButton()
        zones.setText("Safe zones")
        zones.setToolTip("Show where TikTok, Instagram and YouTube cover a post with their buttons, name and caption")
        zones.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        zones.setMenu(safe_zones.build_menu(zones))
        row.addWidget(zones)
        safe_zones.add_listener(self.scene.update)
        export = QtWidgets.QPushButton("Export")
        export.setToolTip("Export pictures or a video, and see the progress of every export")
        export.clicked.connect(self._open_export_center)
        row.addWidget(export)
        return row

    def _on_angle_snap(self, on):
        self.scene.angle_snap = bool(on)
        if self.snap_angle_check.isChecked() != bool(on):
            self.snap_angle_check.setChecked(bool(on))

    def _build_rail(self):
        rail = QtWidgets.QWidget()
        rail.setFixedWidth(74)
        col = QtWidgets.QVBoxLayout(rail)
        col.setContentsMargins(0, 0, 0, 0)
        self.rail_group = QtWidgets.QButtonGroup(self)
        self.rail_group.setExclusive(True)
        self._rail_names = ["Layouts", "Photos", "Frames", "Text", "Shapes", "Templates"]
        for index, name in enumerate(self._rail_names):
            button = QtWidgets.QToolButton()
            button.setText(name)
            button.setCheckable(True)
            button.setMinimumHeight(40)
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            self.rail_group.addButton(button, index)
            col.addWidget(button)
        col.addStretch(1)
        self.rail_group.button(0).setChecked(True)
        self.rail_group.buttonClicked[int].connect(self._on_rail)
        return rail

    def _build_flyout(self):
        self.flyout = QtWidgets.QStackedWidget()
        self.flyout.setMinimumWidth(180)
        self.flyout.addWidget(self._panel_layouts())
        self.flyout.addWidget(self._panel_photos())
        self.flyout.addWidget(self._panel_frames())
        self.flyout.addWidget(self._panel_text())
        self.flyout.addWidget(self._panel_shapes())
        self.flyout.addWidget(self._panel_templates())
        return self.flyout

    @staticmethod
    def _icon_list(icon_size):
        widget = QtWidgets.QListWidget()
        widget.setViewMode(QtWidgets.QListView.IconMode)
        widget.setIconSize(QtCore.QSize(*icon_size))
        widget.setResizeMode(QtWidgets.QListView.Adjust)
        widget.setMovement(QtWidgets.QListView.Static)
        widget.setWordWrap(True)
        widget.setSpacing(4)
        return widget

    @staticmethod
    def _card_list(icon_size, drag=False):
        """A list of picture cards: a thumbnail with its name underneath."""
        widget = LibraryList()
        widget.setViewMode(QtWidgets.QListView.IconMode)
        widget.setIconSize(QtCore.QSize(*icon_size))
        widget.setGridSize(QtCore.QSize(icon_size[0] + 14, icon_size[1] + 36))
        widget.setResizeMode(QtWidgets.QListView.Adjust)
        widget.setMovement(QtWidgets.QListView.Static)
        widget.setWordWrap(True)
        widget.setTextElideMode(Qt.ElideMiddle)
        widget.setSpacing(2)
        widget.setContextMenuPolicy(Qt.CustomContextMenu)
        if drag:
            widget.setDragEnabled(True)
            widget.setDragDropMode(QtWidgets.QAbstractItemView.DragOnly)
            widget.setDefaultDropAction(Qt.CopyAction)
        return widget

    def _panel_layouts(self):
        panel = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(panel)
        col.setContentsMargins(0, 0, 0, 0)
        col.addWidget(QtWidgets.QLabel("Collage layouts. Pick one to arrange the photos on this page."))
        form = QtWidgets.QFormLayout()
        self.margin_spin = QtWidgets.QSpinBox()
        self.margin_spin.setRange(0, 400)
        self.margin_spin.setValue(30)
        self.gap_spin = QtWidgets.QSpinBox()
        self.gap_spin.setRange(0, 200)
        self.gap_spin.setValue(16)
        form.addRow("Margin", self.margin_spin)
        form.addRow("Gap", self.gap_spin)
        col.addLayout(form)
        self.layout_list = self._icon_list((72, 72))
        for name, cells in LAYOUTS:
            item = QtWidgets.QListWidgetItem(QtGui.QIcon(self._layout_icon(cells)), name)
            self.layout_list.addItem(item)
        self.layout_list.itemClicked.connect(lambda item: self.apply_layout(self.layout_list.row(item)))
        col.addWidget(self.layout_list, 1)
        return panel

    def _panel_templates(self):
        panel = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(panel)
        col.setContentsMargins(0, 0, 0, 0)
        col.addWidget(QtWidgets.QLabel("Click a template to use it on this page. The ones you save are shared by all projects. Right-click one to rename or delete it."))
        self.template_list = self._card_list((92, 92))
        self.template_list.itemClicked.connect(lambda item: self.apply_canvas_template(item.data(Qt.UserRole)))
        self.template_list.customContextMenuRequested.connect(self._template_menu)
        col.addWidget(self.template_list, 1)
        save = QtWidgets.QPushButton("Save this page as template...")
        save.clicked.connect(self.save_canvas_template)
        col.addWidget(save)
        return panel

    @staticmethod
    def _layout_icon(cells, size=72):
        pixmap = QtGui.QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setPen(QtGui.QPen(QtGui.QColor("#888"), 1))
        painter.setBrush(QtGui.QColor("#2a82da"))
        for rect in layout_rects(cells, size - 4, size - 4, 2, 3):
            painter.drawRect(rect.translated(2, 2))
        painter.end()
        return pixmap

    def _panel_photos(self):
        panel = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(panel)
        col.setContentsMargins(0, 0, 0, 0)
        add = QtWidgets.QPushButton("Add photos from computer...")
        add.setToolTip("Pictures are added to the project, so they are saved with it")
        add.clicked.connect(self.add_photos_dialog)
        col.addWidget(add)
        col.addWidget(QtWidgets.QLabel("This is the Project Files page, showing pictures only. Double-click a photo "
                                       "to put it on the canvas, or drag it onto a frame."))
        # The real Project Files page is moved in here while this editor is showing (see attach_project_files)
        self.files_host = QtWidgets.QVBoxLayout()
        self.files_host.setContentsMargins(0, 0, 0, 0)
        col.addLayout(self.files_host, 1)
        self.library_caption = QtWidgets.QLabel("Pictures used in this design:")
        self.library_caption.setWordWrap(True)
        col.addWidget(self.library_caption)
        self.library_list = self._card_list((64, 64), drag=True)
        self.library_list.setMaximumHeight(120)
        self.library_list.setAcceptDrops(True)
        self.library_list.viewport().setAcceptDrops(True)
        self.library_list.files_dropped.connect(self.add_photo_paths)
        self.library_list.itemClicked.connect(lambda item: self.use_image(item.data(Qt.UserRole)))
        self.library_list.customContextMenuRequested.connect(self._library_menu)
        col.addWidget(self.library_list)
        self._files_page = None
        self._files_filter_before = None
        return panel

    def _panel_frames(self):
        panel = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(panel)
        col.setContentsMargins(0, 0, 0, 0)
        grab = QtWidgets.QPushButton("Grab current frame")
        grab.clicked.connect(self.grab_current_frame)
        sample = QtWidgets.QPushButton("Sample frames across the timeline")
        sample.clicked.connect(self.sample_timeline)
        col.addWidget(grab)
        col.addWidget(sample)
        col.addWidget(QtWidgets.QLabel("Click a frame to use it:"))
        self.frames_list = self._card_list((96, 54), drag=True)
        self.frames_list.itemClicked.connect(lambda item: self.use_image(item.data(Qt.UserRole)))
        col.addWidget(self.frames_list, 1)
        return panel

    def _panel_text(self):
        panel = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(panel)
        col.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        for label, size, text in (("Heading", 110, "Heading"), ("Subhead", 64, "Subheading"), ("Body", 36, "Body text")):
            button = QtWidgets.QPushButton(label)
            button.setToolTip("Add " + label.lower() + " text")
            button.clicked.connect(lambda _=False, s=size, t=text: self.add_text(t, s))
            row.addWidget(button)
        col.addLayout(row)
        spell = QtWidgets.QPushButton("Check spelling on this page")
        spell.setToolTip("Finds typos in this page's text and asks before changing anything (see Preferences)")
        spell.clicked.connect(self.check_page_typos)
        col.addWidget(spell)
        self.text_search = QtWidgets.QLineEdit()
        self.text_search.setPlaceholderText("Search text styles...")
        self.text_search.setClearButtonEnabled(True)
        self.text_search.textChanged.connect(lambda _t: self.refresh_text_gallery())
        col.addWidget(self.text_search)
        self.text_filter = InlineComboBox()
        self.text_filter.addItems(["All styles", "Recently used", "My saved styles"])
        self.text_filter.currentIndexChanged.connect(lambda _i: self.refresh_text_gallery())
        col.addWidget(self.text_filter)
        self.text_gallery = self._card_list((100, 54))
        self.text_gallery.itemClicked.connect(lambda item: self.add_text_style(item.data(Qt.UserRole)))
        self.text_gallery.customContextMenuRequested.connect(self._text_style_menu)
        col.addWidget(self.text_gallery, 1)
        self.save_style_button = QtWidgets.QPushButton("Save selected text as style...")
        self.save_style_button.clicked.connect(self.save_text_style)
        col.addWidget(self.save_style_button)
        col.addWidget(QtWidgets.QLabel("Double-click text on the canvas to edit it."))
        return panel

    def _panel_shapes(self):
        panel = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(panel)
        col.setContentsMargins(0, 0, 0, 0)
        for label, radius, ellipse, arrow in (("Rectangle", 0, False, False), ("Rounded rectangle", 40, False, False),
                                              ("Circle", 0, True, False), ("Arrow", 0, False, True)):
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(lambda _=False, r=radius, e=ellipse, a=arrow: self.add_shape(r, e, a))
            col.addWidget(button)
        col.addStretch(1)
        return panel

    def _build_pages_strip(self):
        outer = QtWidgets.QWidget()
        outer_col = QtWidgets.QVBoxLayout(outer)
        outer_col.setContentsMargins(0, 0, 0, 0)
        outer_col.setSpacing(2)
        outer_col.addWidget(self._build_set_bar())
        strip = QtWidgets.QWidget()
        outer_col.addWidget(strip, 1)
        row = QtWidgets.QHBoxLayout(strip)
        row.setContentsMargins(0, 0, 0, 0)
        self.pages_list = PageStrip()
        self.pages_list.page_moved.connect(self.move_page)
        self.pages_list.setViewMode(QtWidgets.QListView.IconMode)
        self.pages_list.setFlow(QtWidgets.QListView.LeftToRight)
        self.pages_list.setWrapping(False)
        self.pages_list.setIconSize(QtCore.QSize(72, 72))
        self.pages_list.setMovement(QtWidgets.QListView.Static)
        self.pages_list.setMinimumHeight(60)
        self.pages_list.setMaximumHeight(16777215)
        self.pages_list.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.pages_list.currentRowChanged.connect(self.goto_page)
        row.addWidget(self.pages_list, 1)
        col = QtWidgets.QVBoxLayout()
        for text, slot in (("Add page", self.add_page), ("Duplicate", self.duplicate_page),
                           ("Delete page", self.delete_page)):
            button = QtWidgets.QPushButton(text)
            button.clicked.connect(slot)
            col.addWidget(button)
        row.addLayout(col)
        return outer

    # ------------------------------------------------------------------ page sets
    def _build_set_bar(self):
        bar = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        label = QtWidgets.QLabel("Page sets")
        label.setEnabled(False)
        row.addWidget(label)
        self.set_tabs = QtWidgets.QTabBar()
        self.set_tabs.setObjectName("pageSetTabs")
        self.set_tabs.setDrawBase(False)
        self.set_tabs.setExpanding(False)
        self.set_tabs.setMovable(True)
        self.set_tabs.setToolTip("Each set is its own group of pages (for example one per city), with the same "
                                 "canvas size and pictures. Double-click to rename, right-click for more.")
        self.set_tabs.currentChanged.connect(self._set_tab_picked)
        self.set_tabs.tabMoved.connect(self._set_tab_moved)
        self.set_tabs.tabBarDoubleClicked.connect(self.rename_set)
        self.set_tabs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.set_tabs.customContextMenuRequested.connect(self._set_tab_menu)
        row.addWidget(self.set_tabs)
        add = QtWidgets.QToolButton()
        add.setText("+")
        add.setToolTip("New page set")
        add.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(add)
        menu.addAction("New empty set", lambda: self.add_set(duplicate=False))
        menu.addAction("Duplicate this set", lambda: self.add_set(duplicate=True))
        add.setMenu(menu)
        row.addWidget(add)
        row.addStretch(1)
        self._refresh_set_tabs()
        return bar

    def set_pages(self, index):
        """The pages of a set (the open one is always self.pages)."""
        if index == self.set_index:
            return self.pages
        return self.sets[index].get("pages") or [{"bg": "#ffffff", "items": []}]

    def set_names(self):
        return [entry.get("name") or "Set %d" % (number + 1) for number, entry in enumerate(self.sets)]

    def _store_set(self):
        self.snapshot_page()
        self.sets[self.set_index]["pages"] = self.pages

    def _refresh_set_tabs(self):
        tabs = getattr(self, "set_tabs", None)
        if tabs is None:
            return
        tabs.blockSignals(True)
        while tabs.count():
            tabs.removeTab(0)
        for name in self.set_names():
            tabs.addTab(name)
        tabs.setCurrentIndex(self.set_index)
        tabs.blockSignals(False)

    def _set_tab_picked(self, index):
        if 0 <= index < len(self.sets) and index != self.set_index:
            self.switch_set(index)

    def _set_tab_moved(self, source, target):
        self._sets_dirty = True
        self._store_set()
        entry = self.sets.pop(source)
        self.sets.insert(target, entry)
        self.set_index = self.set_tabs.currentIndex()

    def switch_set(self, index):
        """Open another page set (its own undo list starts fresh, like switching timelines)."""
        if not (0 <= index < len(self.sets)) or index == self.set_index:
            return
        if self.is_dirty():
            self._sets_dirty = True    # the undo reset below forgets what was unsaved in the set being left
        self.commit()
        self._store_set()
        self.set_index = index
        self.pages = self.sets[index].get("pages") or [{"bg": "#ffffff", "items": []}]
        self.sets[index]["pages"] = self.pages
        self._restoring = True
        try:
            self.current = 0
            self._load_page(0)
            self._refresh_pages_list()
        finally:
            self._restoring = False
        self._refresh_set_tabs()
        self._reset_history()

    def _unique_set_name(self, base):
        names = set(self.set_names())
        if base not in names:
            return base
        number = 2
        while "%s %d" % (base, number) in names:
            number += 1
        return "%s %d" % (base, number)

    def add_set(self, duplicate=False, name=None):
        self._sets_dirty = True
        self._store_set()
        if duplicate:
            pages = json.loads(json.dumps(self.pages))
            for page in pages:
                page["uid"] = uuid.uuid4().hex[:10]
            base = name or "%s copy" % self.set_names()[self.set_index]
        else:
            pages = [{"bg": self.pages[self.current]["bg"], "items": []}]
            base = name or "Set %d" % (len(self.sets) + 1)
        self.sets.append({"id": uuid.uuid4().hex[:8], "name": self._unique_set_name(base), "pages": pages})
        self._refresh_set_tabs()
        self.switch_set(len(self.sets) - 1)
        return self.set_index

    def rename_set(self, index, name=None):
        if not (0 <= index < len(self.sets)):
            return
        if name is None:
            name, ok = QtWidgets.QInputDialog.getText(self, "Rename page set", "Name:",
                                                      text=self.set_names()[index])
            if not ok:
                return
        name = (name or "").strip()
        if name:
            self.sets[index]["name"] = name
            self._sets_dirty = True
            self._refresh_set_tabs()

    def delete_set(self, index):
        if len(self.sets) < 2 or not (0 <= index < len(self.sets)):
            return
        self._sets_dirty = True
        if index == self.set_index:
            self.switch_set(index - 1 if index > 0 else 1)
        self._store_set()
        del self.sets[index]
        if index < self.set_index:
            self.set_index -= 1
        self._refresh_set_tabs()

    def _set_tab_menu(self, pos):
        index = self.set_tabs.tabAt(pos)
        if index < 0:
            return
        menu = QtWidgets.QMenu(self)
        menu.addAction("Open", lambda: self.switch_set(index))
        menu.addAction("Rename...", lambda: self.rename_set(index))

        def duplicate():
            self.switch_set(index)
            self.add_set(duplicate=True)
        menu.addAction("Duplicate", duplicate)
        remove = menu.addAction("Delete", lambda: self.delete_set(index))
        remove.setEnabled(len(self.sets) > 1)
        menu.exec_(self.set_tabs.mapToGlobal(pos))

    def render_set_page(self, set_index, index):
        """One page of any set as an image."""
        if set_index == self.set_index:
            return self.render_page_image(index)
        scene = PageScene(self.width_px, self.height_px, self.store)
        fill_scene(scene, self.set_pages(set_index)[index])
        image = render_scene(scene)
        scene.deleteLater()
        return image

    def _build_side_panel(self):
        from windows import editor_widgets as ew
        side = QtWidgets.QWidget()
        side.setObjectName("sidePane")
        side.setMinimumWidth(250)
        side.setStyleSheet(ew.pane_stylesheet())
        col = QtWidgets.QVBoxLayout(side)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)

        layers_title = QtWidgets.QLabel("LAYERS")
        layers_title.setObjectName("paneTitle")
        col.addWidget(layers_title)
        self.layers_list = QtWidgets.QListWidget()
        self.layers_list.setObjectName("layersList")
        self.layers_list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.layers_list.itemSelectionChanged.connect(self._on_layer_selection)
        self.layers_list.itemChanged.connect(self._on_layer_toggled)
        self.layers_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.layers_list.customContextMenuRequested.connect(self._layers_menu)
        col.addWidget(self.layers_list, 1)
        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(6)
        for text, slot in (("Up", lambda: self.move_layer(1)), ("Down", lambda: self.move_layer(-1)),
                           ("Copy", self.duplicate_selected), ("Delete", self.delete_selected)):
            button = QtWidgets.QPushButton(text)
            button.clicked.connect(lambda _=False, s=slot: s())
            buttons.addWidget(button)
        col.addLayout(buttons)

        props_title = QtWidgets.QLabel("PROPERTIES")
        props_title.setObjectName("paneTitle")
        col.addWidget(props_title)
        self.props_stack = FitStack()
        self._build_properties()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        scroll.viewport().setAutoFillBackground(False)
        self.props_stack.setAutoFillBackground(False)
        scroll.setWidget(self.props_stack)
        col.addWidget(scroll, 3)
        return side

    def _spin(self, low, high, slot, step=1):
        spin = QtWidgets.QSpinBox()
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
        spin.valueChanged.connect(lambda _=0: None if self._loading else slot())
        return spin

    def _build_properties(self):
        from windows.editor_widgets import Card, SliderField
        # page 0: nothing selected -> page background
        page = QtWidgets.QWidget()
        page_col = QtWidgets.QVBoxLayout(page)
        page_col.setContentsMargins(0, 0, 0, 0)
        page_col.setSpacing(8)
        self.page_bg_button = ColorButton("#ffffff")
        self.page_bg_button.changed.connect(self._on_page_bg)
        page_card = Card("Page")
        page_card.add_labeled("Background colour", self.page_bg_button)
        page_col.addWidget(page_card)
        hint = QtWidgets.QLabel("Select something on the canvas to edit it.")
        hint.setObjectName("hintLabel")
        page_col.addWidget(hint)
        page_col.addStretch(1)
        self.props_stack.addWidget(page)

        # page 1: selected item
        item_page = QtWidgets.QWidget()
        outer = QtWidgets.QVBoxLayout(item_page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        self.multi_label = QtWidgets.QLabel()
        self.multi_label.setObjectName("hintLabel")
        self.multi_label.hide()
        outer.addWidget(self.multi_label)
        self.x_spin = self._spin(-5000, 10000, self._apply_common)
        self.y_spin = self._spin(-5000, 10000, self._apply_common)
        self.w_spin = self._spin(10, 10000, self._apply_common)
        self.h_spin = self._spin(10, 10000, self._apply_common)
        self.rot_spin = self._spin(-180, 180, self._apply_common)
        self.opacity_spin = self._spin(0, 100, self._apply_common)
        for prefix, spin in (("X  ", self.x_spin), ("Y  ", self.y_spin), ("W  ", self.w_spin), ("H  ", self.h_spin)):
            spin.setPrefix(prefix)
        common = Card("Position and size")
        for spin in (self.x_spin, self.y_spin, self.w_spin, self.h_spin):
            common.add(spin, span=1)
        common.add(SliderField("Rotation", self.rot_spin, "°", snaps=(-180, -135, -90, -45, 0, 45, 90, 135, 180)))
        common.add(SliderField("Opacity", self.opacity_spin, "%", snaps=(0, 25, 50, 75, 100)))
        outer.addWidget(common)
        self.kind_stack = FitStack()
        outer.addWidget(self.kind_stack)
        outer.addStretch(1)
        self.kind_stack.addWidget(self._image_props())
        self.kind_stack.addWidget(self._text_props())
        self.kind_stack.addWidget(self._shape_props())
        self.props_stack.addWidget(item_page)

    @staticmethod
    def _size_to_current(stack):
        """Make a stacked widget only as tall as the page being shown."""
        def update(index):
            for i in range(stack.count()):
                stack.widget(i).setSizePolicy(QtWidgets.QSizePolicy.Preferred,
                                              QtWidgets.QSizePolicy.Preferred if i == index else QtWidgets.QSizePolicy.Ignored)
            stack.updateGeometry()
        stack.currentChanged.connect(update)
        update(stack.currentIndex())

    @staticmethod
    def _cards_page(*cards):
        widget = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(widget)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        for card in cards:
            column.addWidget(card)
        column.addStretch(1)
        return widget

    def _image_props(self):
        from windows.editor_widgets import Card, SliderField, SnapSlider
        self.zoom_spin = QtWidgets.QDoubleSpinBox()
        self.zoom_spin.setRange(1.0, MAX_PHOTO_ZOOM)
        self.zoom_spin.setSingleStep(0.1)
        self.zoom_spin.valueChanged.connect(lambda _=0: None if self._loading else self._apply_image())
        self.fx_slider = SnapSlider(Qt.Horizontal)
        self.fy_slider = SnapSlider(Qt.Horizontal)
        for slider in (self.fx_slider, self.fy_slider):
            slider.setRange(0, 100)
            slider.set_snaps([50])
            slider.valueChanged.connect(lambda _=0: None if self._loading else self._apply_image())
        self.img_radius_spin = self._spin(0, 1000, self._apply_image)
        self.crop_button = QtWidgets.QPushButton("Crop photo")
        self.crop_button.setToolTip("Drag the picture inside its frame, scroll to zoom (double-click the photo also works)")
        self.crop_button.clicked.connect(self.toggle_crop)
        replace = QtWidgets.QPushButton("Replace photo...")
        replace.clicked.connect(self.replace_selected_photo)
        clear = QtWidgets.QPushButton("Take picture out of frame")
        clear.clicked.connect(self.clear_selected_photo)
        card = Card("Photo")
        card.add(self.crop_button)
        card.add(SliderField("Zoom", self.zoom_spin, "×", snaps=(1.0, 2.0, 3.0)))
        card.add(SliderField("Shift left / right", self.fx_slider, "%"))
        card.add(SliderField("Shift up / down", self.fy_slider, "%"))
        card.add(SliderField("Corner radius", self.img_radius_spin, " px"))
        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(replace)
        buttons.addWidget(clear)
        card.add_layout(buttons)
        return self._cards_page(card)

    def _text_props(self):
        from windows.editor_widgets import Card, SliderField
        edit = QtWidgets.QPushButton("Edit text...")
        edit.clicked.connect(lambda: self._edit_item(self.single_item()))
        self.font_combo = InlineFontComboBox()
        self.font_combo.currentFontChanged.connect(lambda _=None: None if self._loading else self._apply_text())
        self.size_spin = SizeCombo()
        self.size_spin.setToolTip("Type a size or pick one from the list")
        self.size_spin.valueChanged.connect(lambda _=0: None if self._loading else self._apply_text())
        self.bold_check = QtWidgets.QPushButton("B")
        self.italic_check = QtWidgets.QPushButton("I")
        for toggle, bold, italic in ((self.bold_check, True, False), (self.italic_check, False, True)):
            toggle.setCheckable(True)
            toggle.setObjectName("toggleButton")
            toggle.setToolTip("Bold" if bold else "Italic")
            face = toggle.font()
            face.setBold(bold)
            face.setItalic(italic)
            toggle.setFont(face)
        self.align_combo = InlineComboBox()
        self.align_combo.addItems(["left", "center", "right"])
        self.align_combo.currentIndexChanged.connect(lambda _=0: None if self._loading else self._apply_text())
        self.text_color = ColorButton("#ffffff")
        self.color2_button = ColorButton("#ffa200")
        self.gradient_check = QtWidgets.QCheckBox("Fade to")
        self.outline_color = ColorButton("#000000")
        self.outline_spin = self._spin(0, 60, self._apply_text)
        self.shadow_check = QtWidgets.QCheckBox("Shadow")
        self.shadow_color_button = ColorButton("#000000")
        self.shadow_spin = self._spin(0, 80, self._apply_text)
        self.shadow_blur_spin = self._spin(0, 60, self._apply_text)
        self.curve_spin = self._spin(-100, 100, self._apply_text)
        self.spacing_spin = self._spin(-20, 100, self._apply_text)
        self.box_check = QtWidgets.QCheckBox("Box behind")
        self.box_color_button = ColorButton("#e5252a")
        self.box_radius_spin = self._spin(0, 100, self._apply_text)
        for check in (self.bold_check, self.italic_check, self.gradient_check, self.shadow_check, self.box_check):
            check.toggled.connect(lambda _=False: None if self._loading else self._apply_text())
        for button in (self.text_color, self.color2_button, self.outline_color, self.shadow_color_button,
                       self.box_color_button):
            button.changed.connect(lambda _c: self._apply_text())

        text_card = Card("Text")
        text_card.add(edit)
        text_card.add_labeled("Font", self.font_combo)
        text_card.add_pair("Size (px)", self.size_spin, "Align", self.align_combo)
        style_row = QtWidgets.QHBoxLayout()
        style_row.setSpacing(6)
        style_row.addWidget(self.bold_check)
        style_row.addWidget(self.italic_check)
        style_row.addStretch(1)
        text_card.add_layout(style_row)

        colour_card = Card("Colour")
        colour_card.add_labeled("Fill", self.text_color)
        fade_row = QtWidgets.QHBoxLayout()
        fade_row.setSpacing(8)
        fade_row.addWidget(self.gradient_check)
        fade_row.addWidget(self.color2_button, 1)
        colour_card.add_layout(fade_row)

        outline_card = Card("Outline")
        outline_card.add_labeled("Colour", self.outline_color)
        outline_card.add(SliderField("Width", self.outline_spin, " px"))

        shadow_card = Card(check=self.shadow_check)
        shadow_card.add_labeled("Colour", self.shadow_color_button)
        shadow_card.add(SliderField("Distance", self.shadow_spin, " px"))
        shadow_card.add(SliderField("Softness", self.shadow_blur_spin, " px"))

        shape_card = Card("Spacing and curve")
        shape_card.add(SliderField("Curve", self.curve_spin, snaps=(0,)))
        shape_card.add(SliderField("Letter spacing", self.spacing_spin, snaps=(0,)))

        box_card = Card(check=self.box_check)
        box_card.add_labeled("Colour", self.box_color_button)
        box_card.add(SliderField("Roundness", self.box_radius_spin))
        return self._cards_page(text_card, colour_card, outline_card, shadow_card, shape_card, box_card)

    def _shape_props(self):
        from windows.editor_widgets import Card, SliderField
        self.shape_color = ColorButton("#2a82da")
        self.shape_color.changed.connect(lambda _c: self._apply_shape())
        self.shape_radius_spin = self._spin(0, 1000, self._apply_shape)
        self.shape_line_spin = self._spin(2, 50, self._apply_shape)
        self.ellipse_check = QtWidgets.QCheckBox("Circle / ellipse")
        self.arrow_check = QtWidgets.QCheckBox("Arrow (points right)")
        for check in (self.ellipse_check, self.arrow_check):
            check.toggled.connect(lambda _=False: None if self._loading else self._apply_shape())
            check.toggled.connect(lambda _=False: self._update_shape_rows())
        card = Card("Shape")
        card.add_labeled("Colour", self.shape_color)
        self.shape_radius_field = card.add(SliderField("Corner radius", self.shape_radius_spin, " px"))
        self.shape_line_field = card.add(SliderField("Line thickness", self.shape_line_spin, " %"))
        card.add(self.ellipse_check)
        card.add(self.arrow_check)
        self._update_shape_rows()
        return self._cards_page(card)

    def _update_shape_rows(self):
        """Only show the controls that mean something for the kind of shape (an arrow has no corners)."""
        arrow, ellipse = self.arrow_check.isChecked(), self.ellipse_check.isChecked()
        self.shape_radius_field.setVisible(not arrow and not ellipse)
        self.shape_line_field.setVisible(arrow)
        self.ellipse_check.setVisible(not arrow)
        self.kind_stack.refit()

    # ------------------------------------------------------------------ canvas size
    def _on_preset(self, index):
        size = self.preset_combo.itemData(index)
        if size is None:
            width, ok = QtWidgets.QInputDialog.getInt(self, "Custom size", "Width (px)", self.width_px, 100, 8000)
            if not ok:
                return
            height, ok = QtWidgets.QInputDialog.getInt(self, "Custom size", "Height (px)", self.height_px, 100, 8000)
            if not ok:
                return
            size = (width, height)
        self.set_canvas_size(*size)

    def set_canvas_size(self, width, height):
        self.width_px, self.height_px = int(width), int(height)
        self.scene.set_canvas_size(self.width_px, self.height_px)
        self.view.fit()
        self._schedule_thumb()
        self._changed(True)

    # ------------------------------------------------------------------ undo / redo
    def _page_uid(self, index):
        page = self.pages[index]
        if not page.get("uid"):
            page["uid"] = uuid.uuid4().hex[:10]
        return page["uid"]

    def _page_key(self, index):
        page = self.pages[index]
        return json.dumps({"bg": page["bg"], "items": page["items"]}, sort_keys=True)

    @staticmethod
    def undo_scope():
        """'global' (one list for the design) or 'page' (each page has its own), from Preferences."""
        try:
            from classes.app import get_app
            return "page" if get_app().get_settings().get("thumbnail-undo-scope") == "page" else "global"
        except Exception:    # pylint: disable=broad-except
            return "global"

    def _state_key(self):
        self.snapshot_page()
        for index in range(len(self.pages)):
            self._page_uid(index)
        return json.dumps({"pages": self.pages, "w": self.width_px, "h": self.height_px}, sort_keys=True)

    def _changed(self, immediate=False):
        """Something changed: record it now, or shortly (so a run of spin-box steps is one undo)."""
        if self._restoring or self.scene.interacting:
            return
        if immediate:
            self.commit()
        else:
            self._commit_timer.start()

    def commit(self):
        """Record the design as a new undo step if it differs from the last one."""
        self._commit_timer.stop()
        if self._restoring:
            return
        key = self._state_key()
        if not (self._history and self._history[-1][0] == key):
            self._history.append((key, self.current))
            del self._history[:-HISTORY_LIMIT]
            self._future.clear()
        self._sync_pages()
        self._update_history_buttons()

    def _sync_pages(self):
        """Give every page's own undo list its current state (both kinds of list are always kept up to date)."""
        for index in range(len(self.pages)):
            uid, key = self._page_uid(index), self._page_key(index)
            hist = self._phist.setdefault(uid, [])
            if not hist or hist[-1] != key:
                hist.append(key)
                del hist[:-HISTORY_LIMIT]
                self._pfuture.pop(uid, None)

    def _sync_global(self):
        key = self._state_key()
        if not (self._history and self._history[-1][0] == key):
            self._history.append((key, self.current))
            del self._history[:-HISTORY_LIMIT]
            self._future.clear()

    def _reset_history(self):
        self._commit_timer.stop()
        self._history, self._future = [], []
        self._phist, self._pfuture = {}, {}
        self.commit()
        self._clean_key = self._history[-1][0] if self._history else None

    def _update_history_buttons(self):
        if not hasattr(self, "undo_button"):
            return
        if self.undo_scope() == "page" and self.pages:
            uid = self._page_uid(self.current)
            self.undo_button.setEnabled(len(self._phist.get(uid, [])) > 1)
            self.redo_button.setEnabled(bool(self._pfuture.get(uid)))
            self.undo_button.setToolTip("Undo on this page")
            self.redo_button.setToolTip("Redo on this page")
        else:
            self.undo_button.setEnabled(len(self._history) > 1)
            self.redo_button.setEnabled(bool(self._future))
            self.undo_button.setToolTip("Undo")
            self.redo_button.setToolTip("Redo")

    def undo(self):
        self.commit()    # fold in anything still waiting to be recorded
        if self.undo_scope() == "page":
            uid = self._page_uid(self.current)
            hist = self._phist.get(uid, [])
            if len(hist) < 2:
                return
            self._pfuture.setdefault(uid, []).append(hist.pop())
            self._apply_page(self.current, hist[-1])
            return
        if len(self._history) < 2:
            return
        undone = self._history.pop()
        self._future.append(undone)
        self._restore(self._history[-1][0], undone[1])

    def redo(self):
        if self.undo_scope() == "page":
            uid = self._page_uid(self.current)
            future = self._pfuture.get(uid)
            if not future:
                return
            key = future.pop()
            self._phist.setdefault(uid, []).append(key)
            self._apply_page(self.current, key)
            return
        if not self._future:
            return
        state = self._future.pop()
        self._history.append(state)
        self._restore(*state)

    def _apply_page(self, index, key):
        """Put one page back to a recorded state without touching the other pages."""
        data = json.loads(key)
        self._restoring = True
        try:
            uid = self._page_uid(index)
            self.pages[index] = {"bg": data["bg"], "items": data["items"], "uid": uid}
            if index == self.current:
                self._load_page(index)
            self._refresh_pages_list()
        finally:
            self._restoring = False
        self._sync_global()
        self._update_history_buttons()

    def _restore(self, key, page):
        data = json.loads(key)
        self._restoring = True
        try:
            self.pages = data["pages"]
            resized = (data["w"], data["h"]) != (self.width_px, self.height_px)
            self.width_px, self.height_px = data["w"], data["h"]
            if resized:
                self.scene.set_canvas_size(self.width_px, self.height_px)
                self.view.fit()
                self._sync_preset_combo()
            self._load_page(max(0, min(page, len(self.pages) - 1)))
            self._refresh_pages_list()
        finally:
            self._restoring = False
        self._sync_pages()
        self._update_history_buttons()

    def _sync_preset_combo(self):
        index = self.preset_combo.count() - 1    # "Custom size..."
        for row in range(index):
            if self.preset_combo.itemData(row) == (self.width_px, self.height_px):
                index = row
                break
        self.preset_combo.setCurrentIndex(index)

    def _on_swap(self, dragged, target, start_pos):
        """A photo slot was dropped on another: trade their pictures and send the dragged frame home."""
        for attr in ("key", "zoom", "focus_x", "focus_y"):
            mine, theirs = getattr(dragged, attr), getattr(target, attr)
            setattr(dragged, attr, theirs)
            setattr(target, attr, mine)
        self._retitle(dragged, False)
        self._retitle(target, False)
        self._refresh_layers()
        dragged.setPos(start_pos)
        dragged.update()
        target.update()
        self.scene.clearSelection()
        target.setSelected(True)
        self._schedule_thumb()
        self._changed(True)

    # ------------------------------------------------------------------ pages ("catalog")
    def snapshot_page(self):
        uid = self.pages[self.current].get("uid")
        self.pages[self.current] = {
            "bg": self.scene.background_color(),
            "items": [item.to_dict() for item in self.scene.content_items()],
        }
        if uid:
            self.pages[self.current]["uid"] = uid

    def _load_page(self, index):
        self.scene.clearSelection()
        for item in self.scene.content_items():
            self.scene.removeItem(item)
        fill_scene(self.scene, self.pages[index])
        self.current = index
        self._refresh_layers()
        self._on_selection_changed()
        self._update_history_buttons()

    def goto_page(self, index):
        if index < 0 or index == self.current or index >= len(self.pages):
            return
        self.snapshot_page()
        self._load_page(index)

    def add_page(self):
        self.snapshot_page()
        self.pages.insert(self.current + 1, {"bg": self.pages[self.current]["bg"], "items": []})
        self._load_page(self.current + 1)
        self._refresh_pages_list()
        self._changed(True)

    def duplicate_page(self):
        self.snapshot_page()
        copy = json.loads(json.dumps(self.pages[self.current]))
        copy["uid"] = uuid.uuid4().hex[:10]
        self.pages.insert(self.current + 1, copy)
        self._load_page(self.current + 1)
        self._refresh_pages_list()
        self._changed(True)

    def move_page(self, source, target):
        """Drag a page along the strip: it takes the new place, and the page you were on stays the one you are on."""
        if not (0 <= source < len(self.pages) and 0 <= target < len(self.pages)) or source == target:
            return
        self.snapshot_page()
        page = self.pages.pop(source)
        self.pages.insert(target, page)
        current = self.current
        if current == source:
            current = target
        elif source < current <= target:
            current -= 1
        elif target <= current < source:
            current += 1
        self.current = current
        self._refresh_pages_list()
        self._changed(True)

    def delete_page(self):
        if len(self.pages) == 1:
            self.pages[0] = {"bg": "#ffffff", "items": []}
            self._load_page(0)
        else:
            del self.pages[self.current]
            self._load_page(min(self.current, len(self.pages) - 1))
        self._refresh_pages_list()
        self._changed(True)

    def _refresh_pages_list(self):
        self.snapshot_page()
        self.pages_list.blockSignals(True)
        self.pages_list.clear()
        for index in range(len(self.pages)):
            item = QtWidgets.QListWidgetItem("Page %d" % (index + 1))
            item.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(self._page_image(index, 72))))
            self.pages_list.addItem(item)
        self.pages_list.setCurrentRow(self.current)
        self.pages_list.blockSignals(False)

    def _page_image(self, index, max_side):
        scene = PageScene(self.width_px, self.height_px, self.store)
        fill_scene(scene, self.pages[index])
        scale = max_side / float(max(self.width_px, self.height_px))
        image = render_scene(scene, scale)
        scene.deleteLater()
        return image

    def _schedule_thumb(self):
        self._thumb_timer.start()

    def _refresh_current_page_thumb(self):
        row = self.pages_list.item(self.current)
        if row is not None:
            row.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(render_scene(
                self.scene, 72.0 / max(self.width_px, self.height_px)))))

    # ------------------------------------------------------------------ adding content
    def single_item(self):
        selected = [i for i in self.scene.selectedItems() if isinstance(i, BoxItem)]
        return selected[0] if len(selected) == 1 else None

    def _add_item(self, item):
        item.setZValue(max([i.zValue() for i in self.scene.content_items()] + [0]) + 1)
        self.scene.addItem(item)
        self.scene.clearSelection()
        item.setSelected(True)
        self._refresh_layers()
        self._schedule_thumb()
        self._changed(True)
        return item

    def empty_slots(self):
        return [i for i in self.scene.content_items() if isinstance(i, ImageItem) and i.key is None]

    def use_image(self, key, at=None):
        """Put an image into the photo slot under `at`, else the selected empty slot, else add it as a new photo
        beside whatever is already there (a template does not take pictures by itself)."""
        if key is None:
            return
        self._add_library(key)
        target = None
        if at is not None:
            for item in self.scene.items(at):
                if isinstance(item, ImageItem):
                    target = item
                    break
        if target is None:
            # Only a frame the user has selected takes the picture; filled photos are only replaced
            # by dropping onto them or with "Replace photo".
            selected = self.single_item()
            if isinstance(selected, ImageItem) and selected.key is None:
                target = selected
        if target is not None:
            target.key = key
            target.update()
            self._retitle(target)
            self._after_change(target, True)
            return
        pixmap = self.store.pixmap(key)
        if pixmap is None:
            return
        scale = min(self.width_px * 0.6 / pixmap.width(), self.height_px * 0.6 / pixmap.height(), 1.0)
        item = ImageItem(pixmap.width() * scale, pixmap.height() * scale, key)
        item.name = self.store.label(key)
        item.setPos((self.width_px - item.w) / 2, (self.height_px - item.h) / 2)
        self._add_item(item)

    def _retitle(self, item, refresh=True):
        """A photo layer is named after its picture's file, unless the user gave it a name."""
        if isinstance(item, ImageItem) and not item.name_custom:
            item.name = self.store.label(item.key) if item.key else "Photo"
            if refresh:
                self._refresh_layers()

    # photo library (cards in the Photos panel)
    def _card_icon(self, key, size=92):
        image = None
        if os.path.exists(key):
            reader = QtGui.QImageReader(key)
            reader.setAutoTransform(True)
            source = reader.size()
            if source.isValid():
                source.scale(size * 2, size * 2, Qt.KeepAspectRatioByExpanding)
                reader.setScaledSize(source)
            image = reader.read()
        else:
            image = self.store.images.get(key)
        if image is None or image.isNull():
            return QtGui.QIcon()
        scaled = image.scaled(size * 2, size * 2, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        left, top = (scaled.width() - size * 2) // 2, (scaled.height() - size * 2) // 2
        return QtGui.QIcon(QtGui.QPixmap.fromImage(scaled.copy(left, top, size * 2, size * 2)))

    def _add_library(self, key):
        if not key or key in self.library:
            return
        self.library.append(key)
        card = QtWidgets.QListWidgetItem(self.store.label(key))
        card.setData(Qt.UserRole, key)
        card.setToolTip(key if os.path.exists(key) else self.store.label(key))
        card.setIcon(self._card_icon(key))
        self.library_list.addItem(card)

    def _library_menu(self, pos):
        card = self.library_list.itemAt(pos)
        if card is None:
            return
        key = card.data(Qt.UserRole)
        menu = QtWidgets.QMenu(self)
        menu.addAction("Use on canvas", lambda: self.use_image(key))
        menu.addAction("Remove from list", lambda: self._remove_library(key))
        menu.exec_(self.library_list.mapToGlobal(pos))

    def _remove_library(self, key):
        if key in self.library:
            self.library.remove(key)
        for row in range(self.library_list.count()):
            if self.library_list.item(row).data(Qt.UserRole) == key:
                self.library_list.takeItem(row)
                break

    def add_photos_dialog(self):
        """Photos picked here are imported into the project (Project Files), so they are saved with it."""
        paths, _filter = QtWidgets.QFileDialog.getOpenFileNames(self, "Add photos", "", IMAGE_FILTER)
        self.add_photo_paths(paths)

    def add_photo_paths(self, paths):
        """Import picture files (and the pictures inside any dropped folders) into the project."""
        found = []
        for path in paths:
            if os.path.isdir(path):
                inside = [os.path.join(path, name) for name in sorted(os.listdir(path))]
                found += [p for p in inside if os.path.isfile(p)]
            else:
                found.append(path)
        pictures = [os.path.normpath(p) for p in found if QtGui.QImageReader(p).size().isValid()]
        if not pictures:
            return 0
        if self.main_window is not None and hasattr(self.main_window, "files_model"):
            self.main_window.files_model.add_files(pictures, quiet=True)
            self.main_window.refreshFilesSignal.emit()
        else:
            for path in pictures:
                self._add_library(path)
        return len(pictures)

    def import_used_pictures(self):
        """Pictures on the pages that are not project files yet become project files, so the project keeps them."""
        if self.main_window is None or not hasattr(self.main_window, "files_model"):
            return
        from classes.query import File
        known = {os.path.normcase(os.path.normpath(f.data.get("path", ""))) for f in File.filter()}
        used = {i.get("key") for page in self.pages for i in page["items"] if i.get("key")}
        missing = [k for k in used if not k.startswith("frame:") and os.path.isfile(k)
                   and os.path.normcase(os.path.normpath(k)) not in known]
        if missing:
            self.main_window.files_model.add_files(sorted(missing), quiet=True)

    # ---- the Project Files page, borrowed
    def attach_project_files(self):
        """Show the real Project Files page here, limited to pictures (it goes back when this editor is left)."""
        window = self.main_window
        if window is None or self._files_page is not None or not hasattr(window, "dockFilesContents"):
            return
        page = window.dockFilesContents
        dock = window.dockFiles
        self._files_dock = dock
        self._files_page = page
        group = window.filesActionGroup
        checked = group.checkedAction()
        self._files_filter_before = checked
        self._files_placeholder = QtWidgets.QWidget()
        dock.setWidget(self._files_placeholder)
        self.files_host.addWidget(page)
        page.show()
        window.actionFilesShowImage.setChecked(True)
        window.refreshFilesSignal.emit()

    def detach_project_files(self):
        window = self.main_window
        if window is None or self._files_page is None:
            return
        page = self._files_page
        self.files_host.removeWidget(page)
        self._files_dock.setWidget(page)
        page.show()
        before = self._files_filter_before
        if before is not None:
            before.setChecked(True)
        self._files_page = None
        window.refreshFilesSignal.emit()

    def _on_files_dropped(self, paths, scene_pos):
        for path in paths:
            key = self.store.add_path(path)
            if key:
                self.use_image(key, scene_pos)

    def _on_keys_dropped(self, keys, scene_pos):
        for key in keys:
            self.use_image(key, scene_pos)

    def add_text(self, text="Your text", size=72):
        item = TextItem(self.width_px * 0.7, text)
        item.size = size
        item.set_text(text)
        item.setPos(self.width_px * 0.15, self.height_px * 0.4)
        self._add_item(item)

    def add_shape(self, radius=0, ellipse=False, arrow=False):
        item = ShapeItem(self.width_px * (0.35 if arrow else 0.4), self.height_px * (0.06 if arrow else 0.25))
        item.radius = radius
        item.ellipse = ellipse
        item.arrow = arrow
        if arrow:
            item.color = QtGui.QColor("#ffffff")
            item.name = "Arrow"
        item.setPos(self.width_px * 0.3, self.height_px * 0.37)
        self._add_item(item)

    def apply_layout(self, index):
        """Arrange the page's photos in a collage layout (existing photos fill the slots in order)."""
        _name, cells = LAYOUTS[index]
        photos = [i for i in self.scene.content_items() if isinstance(i, ImageItem)]
        keys = [p.key for p in photos if p.key]
        for photo in photos:
            self.scene.removeItem(photo)
        rects = layout_rects(cells, self.width_px, self.height_px, self.margin_spin.value(), self.gap_spin.value())
        for n, rect in enumerate(rects):
            slot = ImageItem(rect.width(), rect.height(), keys[n] if n < len(keys) else None)
            slot.name = "Photo %d" % (n + 1)
            slot.slot = True
            if slot.key:
                self._retitle(slot, False)
            slot.setPos(rect.x(), rect.y())
            slot.setZValue(-1000 + n)
            self.scene.addItem(slot)
        # Extra photos that don't fit the layout are kept as free photos on top
        for key in keys[len(rects):]:
            self.use_image(key)
        self._refresh_layers()
        self._schedule_thumb()
        self._changed(True)

    # ------------------------------------------------------------------ text styles (shared by all projects)
    def _text_style_entries(self):
        """(id, name, tags, style, sample, is_user) for the cards that match the filter and search."""
        entries = [(p["id"], p["name"], p["tags"], p["style"], p["sample"], False) for p in TEXT_PRESETS]
        entries += [(e["id"], e["name"], "", e["style"], e.get("sample", "Aa Text"), True)
                    for e in self.templates.entries("text")]
        mode = self.text_filter.currentIndex()
        if mode == 1:
            order = self.templates.data["recent_text"]
            entries = sorted((e for e in entries if e[0] in order), key=lambda e: order.index(e[0]))
        elif mode == 2:
            entries = [e for e in entries if e[5]]
        query = self.text_search.text().strip().lower()
        if query:
            entries = [e for e in entries if query in (e[1] + " " + e[2]).lower()]
        return entries

    def refresh_text_gallery(self):
        self.text_gallery.clear()
        for tid, name, _tags, style, sample, is_user in self._text_style_entries():
            card = QtWidgets.QListWidgetItem(name + (" *" if is_user else ""))
            card.setIcon(QtGui.QIcon(self._text_thumb(style, sample)))
            card.setData(Qt.UserRole, tid)
            self.text_gallery.addItem(card)

    def _text_thumb(self, style, sample):
        key = json.dumps([style, sample], sort_keys=True)
        if key not in self.text_thumbs:
            self.text_thumbs[key] = text_thumb_pixmap(style, sample, self.store)
        return self.text_thumbs[key]

    def _find_text_style(self, tid):
        for tid_, name, _tags, style, sample, is_user in self._text_style_entries_all():
            if tid_ == tid:
                return style, sample, is_user
        return None

    def _text_style_entries_all(self):
        entries = [(p["id"], p["name"], p["tags"], p["style"], p["sample"], False) for p in TEXT_PRESETS]
        entries += [(e["id"], e["name"], "", e["style"], e.get("sample", "Aa Text"), True)
                    for e in self.templates.entries("text")]
        return entries

    def _scaled_style(self, style, builtin):
        """Built-in styles are drawn for a 1080 px canvas; scale them to this one."""
        return scaled_text_style(style, builtin, self.width_px)

    def add_text_style(self, tid):
        found = self._find_text_style(tid)
        if found is None:
            return
        style, sample, is_user = found
        item = TextItem(self.width_px * 0.8, sample)
        item.apply_style(self._scaled_style(style, not is_user))
        item.set_text(sample)
        item.setPos(self.width_px * 0.1, self.height_px * 0.4)
        self._add_item(item)
        self.templates.touch_recent(tid)
        if self.text_filter.currentIndex() == 1:
            self.refresh_text_gallery()

    def apply_text_style_to_selected(self, tid):
        item = self.single_item()
        found = self._find_text_style(tid)
        if not isinstance(item, TextItem) or found is None:
            return
        style, _sample, is_user = found
        item.apply_style(self._scaled_style(style, not is_user))
        item.refit()
        self._on_selection_changed()
        self._after_change(item, True)
        self.templates.touch_recent(tid)

    def save_text_style(self):
        item = self.single_item()
        if not isinstance(item, TextItem):
            return
        name, ok = QtWidgets.QInputDialog.getText(
            self, "Save text style", "Style name", text="My style %d" % (len(self.templates.entries("text")) + 1))
        if ok and name.strip():
            sample = (item.text.strip().splitlines() or ["Aa Text"])[0][:8] or "Aa Text"
            self.templates.add("text", {"name": name.strip(), "style": item.style_dict(), "sample": sample})
            self.refresh_text_gallery()

    def _text_style_menu(self, pos):
        card = self.text_gallery.itemAt(pos)
        if card is None:
            return
        tid = card.data(Qt.UserRole)
        is_user = self.templates.get("text", tid) is not None
        menu = QtWidgets.QMenu(self)
        menu.addAction("Add as new text", lambda: self.add_text_style(tid))
        apply = menu.addAction("Apply to selected text", lambda: self.apply_text_style_to_selected(tid))
        apply.setEnabled(isinstance(self.single_item(), TextItem))
        if is_user:
            menu.addSeparator()
            menu.addAction("Rename...", lambda: self._rename_template("text", tid))
            menu.addAction("Delete", lambda: self._delete_template("text", tid))
        menu.exec_(self.text_gallery.mapToGlobal(pos))

    # ------------------------------------------------------------------ canvas templates (shared by all projects)
    def _canvas_entry(self, tid):
        return next((t for t in self.builtin_templates if t["id"] == tid), None) or self.templates.get("canvas", tid)

    def refresh_templates(self):
        self.template_list.clear()
        for entry in self.builtin_templates + self.templates.entries("canvas"):
            card = QtWidgets.QListWidgetItem(entry["name"])
            card.setData(Qt.UserRole, entry["id"])
            if entry.get("builtin"):
                scene = PageScene(entry["w"], entry["h"], self.store)
                fill_scene(scene, entry["page"])
                icon = QtGui.QPixmap.fromImage(render_scene(scene, 200.0 / max(entry["w"], entry["h"]), thumbnail=True))
                scene.deleteLater()
                card.setIcon(QtGui.QIcon(icon))
            else:
                image = QtGui.QImage.fromData(base64.b64decode(entry.get("thumb", "")), "PNG")
                if not image.isNull():
                    card.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(image)))
            self.template_list.addItem(card)

    def _template_page(self):
        """The current page as a reusable template: same layout and text, with the photo slots emptied."""
        self.snapshot_page()
        page = json.loads(json.dumps(self.pages[self.current]))
        for data in page["items"]:
            if data.get("kind") == "image":
                data.update(key=None, zoom=1.0, fx=0.5, fy=0.5)
                if not data.get("name_custom"):
                    data["name"] = "Photo"
        return page

    def save_canvas_template(self):
        name, ok = QtWidgets.QInputDialog.getText(
            self, "Save template", "Template name", text="My template %d" % (len(self.templates.entries("canvas")) + 1))
        if not ok or not name.strip():
            return
        self.save_canvas_template_as(name)

    def save_canvas_template_as(self, name, replace=False):
        """Save the current page as a canvas template without asking; replace=True overwrites one of the same name."""
        name = name.strip()
        if replace:
            for entry in [e for e in self.templates.entries("canvas") if e.get("name") == name]:
                self.templates.delete("canvas", entry["id"])
        buffer = QtCore.QBuffer()
        buffer.open(QtCore.QIODevice.WriteOnly)
        render_scene(self.scene, 200.0 / max(self.width_px, self.height_px)).save(buffer, "PNG")
        tid = self.templates.add("canvas", {"name": name, "w": self.width_px, "h": self.height_px,
                                            "page": self._template_page(),
                                            "thumb": base64.b64encode(bytes(buffer.data())).decode("ascii")})
        self.refresh_templates()
        return tid

    def apply_canvas_template(self, tid):
        """Replace this page with a template; photos already on the page move into its empty slots."""
        entry = self._canvas_entry(tid)
        if entry is None:
            return
        self.snapshot_page()
        keys = [d["key"] for d in self.pages[self.current]["items"] if d.get("kind") == "image" and d.get("key")]
        self._restoring = True
        try:
            self.pages[self.current] = json.loads(json.dumps(entry["page"]))
            if (entry["w"], entry["h"]) != (self.width_px, self.height_px):
                self.width_px, self.height_px = entry["w"], entry["h"]
                self.scene.set_canvas_size(self.width_px, self.height_px)
                self.view.fit()
                self._sync_preset_combo()
            self._load_page(self.current)
            for slot in [i for i in self.scene.content_items() if isinstance(i, ImageItem) and i.key is None]:
                if not keys:
                    break
                slot.key = keys.pop(0)
                self._retitle(slot, False)
        finally:
            self._restoring = False
        for key in keys:
            self.use_image(key)
        self._refresh_layers()
        self._refresh_pages_list()
        self._changed(True)

    def _template_menu(self, pos):
        card = self.template_list.itemAt(pos)
        if card is None:
            return
        tid = card.data(Qt.UserRole)
        menu = QtWidgets.QMenu(self)
        menu.addAction("Use on this page", lambda: self.apply_canvas_template(tid))
        menu.addAction("Design / brand guide...", lambda: self._template_guide(tid, card.text()))
        if not tid.startswith("builtin:"):
            menu.addAction("Rename...", lambda: self._rename_template("canvas", tid))
            menu.addAction("Delete", lambda: self._delete_template("canvas", tid))
        menu.exec_(self.template_list.mapToGlobal(pos))

    def _template_guide(self, tid, name):
        from windows.brand_guide_dialog import edit_template_guide
        edit_template_guide(self, tid, name.rstrip(" *"))

    def _rename_template(self, kind, tid):
        entry = self.templates.get(kind, tid)
        if entry is None:
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "Rename", "Name", text=entry["name"])
        if ok and name.strip():
            self.templates.rename(kind, tid, name)
            self.refresh_templates() if kind == "canvas" else self.refresh_text_gallery()

    def _delete_template(self, kind, tid):
        self.templates.delete(kind, tid)
        self.refresh_templates() if kind == "canvas" else self.refresh_text_gallery()

    # ------------------------------------------------------------------ project integration
    def _on_rail(self, index):
        self.flyout.setCurrentIndex(index)

    def refresh_project_images(self):
        """Add the pictures in the current project to the photo list."""
        try:
            from classes.query import File
            files = File.filter()
        except Exception:
            log.debug("Project files unavailable", exc_info=True)
            return
        for file in files:
            data = file.data
            if data.get("media_type") != "image":
                continue
            path = data.get("path", "")
            if os.path.exists(path):
                self._add_library(os.path.normpath(path))

    @staticmethod
    def _thumb(path, size=64):
        reader = QtGui.QImageReader(path)
        reader.setAutoTransform(True)
        source = reader.size()
        if source.isValid():
            source.scale(size * 2, size * 2, Qt.KeepAspectRatio)
            reader.setScaledSize(source)
        image = reader.read()
        return QtGui.QPixmap.fromImage(image) if not image.isNull() else QtGui.QPixmap()

    def _frames_folder(self):
        if self._temp_dir is None:
            self._temp_dir = tempfile.mkdtemp(prefix="openshot-thumb-")
        return self._temp_dir

    def _project_timing(self):
        from classes.app import get_app
        project = get_app().project
        fps = project.get("fps") or {"num": 30, "den": 1}
        rate = float(fps["num"]) / float(fps["den"] or 1)
        # The project "duration" is padded; sample only where clips actually are
        content_end = 0.0
        try:
            from classes.query import Clip
            for clip in Clip.filter():
                data = clip.data
                content_end = max(content_end, float(data.get("position", 0)) + float(data.get("end", 0)) - float(data.get("start", 0)))
        except Exception:
            log.debug("Could not read clip extents", exc_info=True)
        return rate, content_end or float(project.get("duration") or 0)

    def _add_grabbed(self, numbers):
        if self.main_window is None:
            return []
        paths = self.main_window.grab_timeline_frames(numbers, self._frames_folder())
        keys = []
        for path in paths:
            image = ImageStore.load_scaled(path)
            if image is not None:
                keys.append(self.store.add_image(image))
        return keys

    def _show_frame(self, key, label):
        self.store.labels[key] = label if label.startswith("Frame") else "Frame at " + label
        item = QtWidgets.QListWidgetItem(label)
        item.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(self.store.images[key].scaled(
            192, 108, Qt.KeepAspectRatio, Qt.SmoothTransformation))))
        item.setData(Qt.UserRole, key)
        self.frames_list.addItem(item)

    def grab_current_frame(self):
        if self.main_window is None:
            return
        number = max(1, int(self.main_window.preview_thread.current_frame or 1))
        keys = self._add_grabbed([number])
        for key in keys:
            self._show_frame(key, "Frame %d" % number)
        if keys:
            self.use_image(keys[0])

    def sample_timeline(self, count=6):
        if self.main_window is None:
            return
        rate, duration = self._project_timing()
        last = max(1, int(duration * rate))
        numbers = sorted({max(1, int(last * (i + 0.5) / count)) for i in range(count)})
        self.frames_list.clear()
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            keys = self._add_grabbed(numbers)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        for number, key in zip(numbers, keys):
            self._show_frame(key, "%.1fs" % (number / rate))

    # ------------------------------------------------------------------ layers and selection
    def _refresh_layers(self):
        self.layers_list.blockSignals(True)
        self.layers_list.clear()
        for item in reversed(self.scene.content_items()):
            row = QtWidgets.QListWidgetItem(item.name)
            row.setFlags(row.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEditable)
            row.setCheckState(Qt.Checked if item.isVisible() else Qt.Unchecked)
            row.setData(Qt.UserRole, item)
            row.setSelected(item.isSelected())
            self.layers_list.addItem(row)
        self.layers_list.blockSignals(False)

    def _on_layer_selection(self):
        if self._loading:
            return
        wanted = {self.layers_list.item(i).data(Qt.UserRole)
                  for i in range(self.layers_list.count()) if self.layers_list.item(i).isSelected()}
        self.scene.blockSignals(True)
        for item in self.scene.content_items():
            item.setSelected(item in wanted)
        self.scene.blockSignals(False)
        self._on_selection_changed(refresh_layers=False)

    def _on_layer_toggled(self, row):
        """The visibility tick or the name (edited by double-clicking) of a layer changed."""
        item = row.data(Qt.UserRole)
        if item is None:
            return
        text = row.text().strip()
        if text != item.name:
            if text:
                item.name, item.name_custom = text, True
            else:
                item.name_custom = False
                if isinstance(item, ImageItem):
                    self._retitle(item, False)
                else:
                    item.name = item._title() if isinstance(item, TextItem) else item.LABEL
                QtCore.QTimer.singleShot(0, self._refresh_layers)
        visible = row.checkState() == Qt.Checked
        if visible != item.isVisible():
            item.setVisible(visible)
        self._schedule_thumb()
        self._changed(True)

    def _rename_item(self, item):
        name, ok = QtWidgets.QInputDialog.getText(self, "Rename layer", "Layer name", text=item.name)
        if ok and name.strip():
            item.name, item.name_custom = name.strip(), True
            self._refresh_layers()
            self._changed(True)

    def arrange_layer(self, item, where):
        """Move a layer to the front/back or one step forward/backward."""
        order = self.scene.content_items()
        index = order.index(item)
        order.remove(item)
        target = {"front": len(order), "back": 0, "forward": min(index + 1, len(order)),
                  "backward": max(index - 1, 0)}[where]
        order.insert(target, item)
        for z, entry in enumerate(order):
            entry.setZValue(z)
        self._refresh_layers()
        self._schedule_thumb()
        self._changed(True)

    def _show_item_menu(self, item, global_pos):
        """Right-click menu for a layer (from the canvas or the layers list)."""
        if not item.isSelected():
            self.scene.clearSelection()
            item.setSelected(True)
        menu = QtWidgets.QMenu(self)
        if isinstance(item, TextItem):
            menu.addAction("Edit text...", lambda: self._edit_item(item))
            menu.addAction("Check spelling...", lambda: self.check_typos([item], manual=True))
            menu.addAction("Save text style as template...", self.save_text_style)
            menu.addSeparator()
        elif isinstance(item, ImageItem):
            if item.key:
                menu.addAction("Done cropping" if item.cropping else "Crop photo", self.toggle_crop)
            menu.addAction("Replace photo...", self.replace_selected_photo)
            if item.key:
                menu.addAction("Take picture out of frame", lambda: self.extract_photo(item))
                menu.addAction("Empty frame and discard picture", lambda: self.discard_photo(item))
                menu.addAction("Reset zoom and position", lambda: self._reset_photo_view(item))
            menu.addSeparator()
        menu.addAction("Duplicate", self.duplicate_selected)
        menu.addAction("Rename...", lambda: self._rename_item(item))
        menu.addAction("Show" if not item.isVisible() else "Hide", lambda: self._toggle_visible(item))
        arrange = menu.addMenu("Arrange")
        for label, where in (("Bring to front", "front"), ("Bring forward", "forward"),
                             ("Send backward", "backward"), ("Send to back", "back")):
            arrange.addAction(label, lambda _=False, w=where: self.arrange_layer(item, w))
        menu.addSeparator()
        menu.addAction("Delete", self.delete_selected)
        menu.exec_(global_pos)

    def _layers_menu(self, pos):
        row = self.layers_list.itemAt(pos)
        if row is not None and row.data(Qt.UserRole) is not None:
            self._show_item_menu(row.data(Qt.UserRole), self.layers_list.mapToGlobal(pos))

    def _toggle_visible(self, item):
        item.setVisible(not item.isVisible())
        self._refresh_layers()
        self._schedule_thumb()
        self._changed(True)

    def toggle_crop(self):
        item = self.single_item()
        if isinstance(item, ImageItem) and item.key:
            item.set_cropping(not item.cropping)
            self.view.setFocus()      # so Enter / Esc / arrow keys reach the canvas

    def _on_crop_changed(self, item):
        """The picture was moved or zoomed in its frame (or crop mode started or ended): sync the panel."""
        if item is not self.single_item() or not isinstance(item, ImageItem):
            return
        self._loading = True
        try:
            self.zoom_spin.setValue(item.zoom)
            self.fx_slider.setValue(int(round(item.focus_x * 100)))
            self.fy_slider.setValue(int(round(item.focus_y * 100)))
            self.crop_button.setText("Done cropping" if item.cropping else "Crop photo")
            self._base_image = self._read_image_style()
        finally:
            self._loading = False
        self._changed()
        self._schedule_thumb()

    def _reset_photo_view(self, item):
        item.prepareGeometryChange()
        item.zoom, item.focus_x, item.focus_y = 1.0, 0.5, 0.5
        item.update()
        self._on_selection_changed()
        self._after_change(item, True)

    def move_layer(self, direction):
        item = self.single_item()
        if item is None:
            return
        order = self.scene.content_items()
        index = order.index(item)
        other = index + direction
        if 0 <= other < len(order):
            order[index], order[other] = order[other], order[index]
            for z, entry in enumerate(order):
                entry.setZValue(z)
            self._refresh_layers()
            self._schedule_thumb()
            self._changed(True)

    def delete_selected(self):
        for item in [i for i in self.scene.selectedItems() if isinstance(i, BoxItem)]:
            self.scene.removeItem(item)
        self._refresh_layers()
        self._on_selection_changed()
        self._schedule_thumb()
        self._changed(True)

    def _add_items(self, items):
        """Add several items on top of the page and leave them all selected."""
        top = max([i.zValue() for i in self.scene.content_items()] + [0])
        self.scene.clearSelection()
        for number, item in enumerate(items, 1):
            item.setZValue(top + number)
            self.scene.addItem(item)
            item.setSelected(True)
        self._refresh_layers()
        self._schedule_thumb()
        self._changed(True)

    def duplicate_selected(self):
        copies = []
        for item in sorted(self.selected_boxes(), key=lambda i: i.zValue()):
            copy = item_from_dict(item.to_dict())
            if copy is not None:
                copy.setPos(item.pos() + QtCore.QPointF(30, 30))
                copies.append(copy)
        if copies:
            self._add_items(copies)

    # copy / cut / paste: the clipboard holds the items themselves, so they can go onto another page
    def copy_selected(self):
        boxes = sorted(self.selected_boxes(), key=lambda i: i.zValue())
        if not boxes:
            return False
        payload = json.dumps([box.to_dict() for box in boxes]).encode("utf-8")
        mime = QtCore.QMimeData()
        mime.setData(CLIP_MIME, payload)
        words = [b.text for b in boxes if isinstance(b, TextItem) and b.text]
        if words:
            mime.setText("\n".join(words))
        QtWidgets.QApplication.clipboard().setMimeData(mime)
        self._copied_payload, self._copied_page, self._paste_count = payload, self.current, 0
        return True

    def cut_selected(self):
        if self.copy_selected():
            self.delete_selected()

    def paste(self):
        mime = QtWidgets.QApplication.clipboard().mimeData()
        if mime is None:
            return
        if mime.hasFormat(CLIP_MIME):
            payload = bytes(mime.data(CLIP_MIME))
            try:
                entries = json.loads(payload.decode("utf-8"))
            except ValueError:
                return
            if payload != self._copied_payload:      # copied in another window or session
                self._copied_payload, self._copied_page, self._paste_count = payload, None, 0
            # the first paste on a different page goes to the same spot; anything else steps aside a little
            step = 30 * (self._paste_count + (1 if self.current == self._copied_page else 0))
            self._paste_count += 1
            items = []
            for data in entries:
                item = item_from_dict(data)
                if item is not None:
                    item.setPos(item.pos() + QtCore.QPointF(step, step))
                    items.append(item)
            if items:
                self._add_items(items)
        elif mime.hasImage():
            image = QtGui.QImage(mime.imageData())
            if not image.isNull():
                key = self.store.add_image(image, "frame")
                self.store.labels[key] = "Pasted picture"
                self.use_image(key)
        elif mime.hasText() and mime.text().strip():
            self.add_text(mime.text().strip())

    def select_all(self):
        for item in self.scene.content_items():
            if item.isVisible():
                item.setSelected(True)

    def bring_forward(self):
        self.move_layer(1)

    def send_backward(self):
        self.move_layer(-1)

    # zoom
    def zoom_in(self):
        self.view.zoom_by(1.25)

    def zoom_out(self):
        self.view.zoom_by(1 / 1.25)

    def zoom_fit(self):
        self.view.fit()

    def zoom_actual(self):
        self.view.zoom_to(1.0)

    def _on_zoom(self, zoom):
        self.zoom_button.setText("%d%%" % round(zoom * 100))

    # a fresh design (File > New project). Saved templates and text styles live in the user's folder and stay.
    def is_dirty(self):
        self.commit()
        return self._sets_dirty or (bool(self._history) and self._state_key() != self._clean_key)

    def confirm_new_design(self, parent=None):
        """Offer to save the design before it is cleared. True when it is fine to go ahead."""
        if not self.is_dirty():
            return True
        box = QtWidgets.QMessageBox(parent or self)
        box.setWindowTitle("Thumbnail design")
        box.setText("The thumbnail design has unsaved changes.")
        box.setInformativeText("Your saved templates and text styles are kept either way.")
        save = box.addButton("Save design...", QtWidgets.QMessageBox.AcceptRole)
        discard = box.addButton("Discard", QtWidgets.QMessageBox.DestructiveRole)
        box.addButton(QtWidgets.QMessageBox.Cancel)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is save:
            return self.save_design()
        return clicked is discard

    def new_design(self):
        self.scene.clearSelection()
        self.store.images.clear()
        self.store.pixmaps.clear()
        self.store.labels.clear()
        self.library = []
        self.library_list.clear()
        self.frame_keys = []
        self.frames_list.clear()
        self._restoring = True
        try:
            self.pages = [{"bg": "#ffffff", "items": []}]
            self.current = 0
            self.sets = [{"id": uuid.uuid4().hex[:8], "name": "Main", "pages": None}]
            self.set_index = 0
            self._refresh_set_tabs()
            self.set_canvas_size(CANVAS_PRESETS[0][1], CANVAS_PRESETS[0][2])
            self._sync_preset_combo()
            self._load_page(0)
            self._refresh_pages_list()
        finally:
            self._restoring = False
        self._reset_history()
        self._sets_dirty = False

    def selected_boxes(self):
        return [i for i in self.scene.selectedItems() if isinstance(i, BoxItem)]

    def _on_selection_changed(self, refresh_layers=True):
        if refresh_layers and self.layers_list is not None:
            self._refresh_layers()
        boxes = self.selected_boxes()
        item = boxes[0] if boxes else None
        multi = len(boxes) > 1
        same = item is not None and all(type(b) is type(item) for b in boxes)
        self.save_style_button.setEnabled(not multi and isinstance(item, TextItem))
        self._loading = True
        try:
            if item is None:
                self.props_stack.setCurrentIndex(0)
                self.page_bg_button.set_color(self.scene.background_color())
                return
            self.props_stack.setCurrentIndex(1)
            self.multi_label.setVisible(multi)
            if multi:
                noun = {ImageItem: "photos", TextItem: "text items", ShapeItem: "shapes"}.get(type(item), "items") if same else "items"
                hint = "Changes apply to all of them." if same else "Select items of the same kind to change their style together."
                self.multi_label.setText("%d %s selected. %s" % (len(boxes), noun, hint))
            self.kind_stack.setVisible(same)
            self._load_common(item)
            if multi:
                for spin in (self.x_spin, self.y_spin, self.w_spin, self.h_spin):
                    spin.setEnabled(False)
            if not same:
                return
            if isinstance(item, ImageItem):
                self.kind_stack.setCurrentIndex(0)
                self.zoom_spin.setValue(item.zoom)
                self.fx_slider.setValue(int(item.focus_x * 100))
                self.fy_slider.setValue(int(item.focus_y * 100))
                self.img_radius_spin.setValue(int(item.radius))
                self.crop_button.setText("Done cropping" if item.cropping else "Crop photo")
                self.crop_button.setEnabled(bool(item.key))
                self._base_image = self._read_image_style()
            elif isinstance(item, TextItem):
                self.kind_stack.setCurrentIndex(1)
                self.font_combo.setCurrentFont(QtGui.QFont(item.family))
                self.size_spin.setValue(int(item.size))
                self.bold_check.setChecked(item.bold)
                self.italic_check.setChecked(item.italic)
                self.align_combo.setCurrentText(item.align)
                self.text_color.set_color(item.color)
                self.color2_button.set_color(item.color2)
                self.gradient_check.setChecked(item.gradient)
                self.outline_color.set_color(item.outline_color)
                self.outline_spin.setValue(int(item.outline_width))
                self.shadow_check.setChecked(item.shadow)
                self.shadow_color_button.set_color(item.shadow_color)
                self.shadow_spin.setValue(int(item.shadow_dist))
                self.shadow_blur_spin.setValue(int(item.shadow_blur))
                self.curve_spin.setValue(int(item.curve))
                self.spacing_spin.setValue(int(item.spacing))
                self.box_check.setChecked(item.box)
                self.box_color_button.set_color(item.box_color)
                self.box_radius_spin.setValue(int(item.box_radius))
                self._base_text = self._read_text_style()
            else:
                self.kind_stack.setCurrentIndex(2)
                self.shape_color.set_color(item.color)
                self.shape_radius_spin.setValue(int(item.radius))
                self.shape_line_spin.setValue(int(item.line))
                self.ellipse_check.setChecked(item.ellipse)
                self.arrow_check.setChecked(item.arrow)
                self._base_shape = self._read_shape_style()
        finally:
            self._loading = False

    def _load_common(self, item):
        self.x_spin.setValue(int(item.pos().x()))
        self.y_spin.setValue(int(item.pos().y()))
        self.w_spin.setValue(int(item.w))
        self.h_spin.setValue(int(item.h))
        for spin in (self.x_spin, self.y_spin, self.w_spin):
            spin.setEnabled(True)
        self.h_spin.setEnabled(not isinstance(item, TextItem))
        self.rot_spin.setValue(int(item.rotation()))
        self.opacity_spin.setValue(int(item.opacity() * 100))
        self._base_common = (self.rot_spin.value(), self.opacity_spin.value())

    def _on_geometry_changed(self, item):
        self._changed()
        if self._loading or item is not self.single_item():
            return
        self._loading = True
        try:
            self._load_common(item)
            if isinstance(item, TextItem) and item.gesture is not None:
                self.size_spin.setValue(int(item.size))
                self.spacing_spin.setValue(int(item.spacing))
                self.outline_spin.setValue(int(item.outline_width))
                self.shadow_spin.setValue(int(item.shadow_dist))
                self.shadow_blur_spin.setValue(int(item.shadow_blur))
                self._base_text = self._read_text_style()
        finally:
            self._loading = False
        self._schedule_thumb()

    # ------------------------------------------------------------------ applying property edits
    def _after_change(self, item, immediate=False):
        item.update()
        self._schedule_thumb()
        self._changed(immediate)

    def _apply_common(self):
        boxes = self.selected_boxes()
        if not boxes:
            return
        if len(boxes) > 1:
            # several items: rotate each by the same amount, give them all the same opacity
            rotation, opacity = self.rot_spin.value(), self.opacity_spin.value()
            for item in boxes:
                if rotation != self._base_common[0]:
                    item.setRotation(item.rotation() + (rotation - self._base_common[0]))
                if opacity != self._base_common[1]:
                    item.setOpacity(opacity / 100.0)
            self._base_common = (rotation, opacity)
            for item in boxes:
                item.update()
            self._schedule_thumb()
            self._changed()
            return
        item = boxes[0]
        # Moving or resizing makes the item report a geometry change, which would copy its old rotation and
        # opacity back into these spin boxes before they are applied; hold that off while applying.
        was_loading = self._loading
        self._loading = True
        try:
            item.setPos(self.x_spin.value(), self.y_spin.value())
            if isinstance(item, TextItem):
                item.set_size(self.w_spin.value(), item.h)
                item.refit()
            else:
                item.set_size(self.w_spin.value(), self.h_spin.value())
        finally:
            self._loading = was_loading
        item.setRotation(self.rot_spin.value())
        item.setOpacity(self.opacity_spin.value() / 100.0)
        self._base_common = (self.rot_spin.value(), self.opacity_spin.value())
        self._after_change(item)

    def _selected_of(self, kind):
        return [i for i in self.selected_boxes() if isinstance(i, kind)]

    @staticmethod
    def _changed_only(now, before):
        return {key: value for key, value in now.items() if before.get(key) != value}

    def _batch_done(self, items):
        for item in items:
            item.update()
        self._schedule_thumb()
        self._changed()

    def _read_image_style(self):
        return {"zoom": self.zoom_spin.value(), "focus_x": self.fx_slider.value() / 100.0,
                "focus_y": self.fy_slider.value() / 100.0, "radius": self.img_radius_spin.value()}

    def _apply_image(self):
        items = self._selected_of(ImageItem)
        if not items or self._loading:
            return
        now = self._read_image_style()
        changes = self._changed_only(now, self._base_image)
        self._base_image = now
        for item in items:
            if item.cropping:
                item.prepareGeometryChange()      # the crop view's bounds depend on zoom and position
            for key, value in changes.items():
                setattr(item, key, value)
        self._batch_done(items)

    def _read_text_style(self):
        return {
            "family": self.font_combo.currentFont().family(),
            "size": self.size_spin.value(),
            "bold": self.bold_check.isChecked(),
            "italic": self.italic_check.isChecked(),
            "align": self.align_combo.currentText(),
            "color": self.text_color.color().name(QtGui.QColor.HexArgb),
            "gradient": self.gradient_check.isChecked(),
            "color2": self.color2_button.color().name(QtGui.QColor.HexArgb),
            "outline_color": self.outline_color.color().name(QtGui.QColor.HexArgb),
            "outline_width": self.outline_spin.value(),
            "shadow": self.shadow_check.isChecked(),
            "shadow_color": self.shadow_color_button.color().name(QtGui.QColor.HexArgb),
            "shadow_dist": self.shadow_spin.value(),
            "shadow_blur": self.shadow_blur_spin.value(),
            "curve": self.curve_spin.value(),
            "spacing": self.spacing_spin.value(),
            "box": self.box_check.isChecked(),
            "box_color": self.box_color_button.color().name(QtGui.QColor.HexArgb),
            "box_radius": self.box_radius_spin.value(),
        }

    def _apply_text(self):
        items = self._selected_of(TextItem)
        if not items or self._loading:
            return
        now = self._read_text_style()
        changes = self._changed_only(now, self._base_text)
        self._base_text = now
        if not changes:
            return
        for item in items:
            style = item.style_dict()
            style.update(changes)
            item.apply_style(style)
            item.refit()
        self._batch_done(items)

    def _read_shape_style(self):
        return {"color": self.shape_color.color(), "radius": self.shape_radius_spin.value(),
                "line": self.shape_line_spin.value(),
                "ellipse": self.ellipse_check.isChecked(), "arrow": self.arrow_check.isChecked()}

    def _apply_shape(self):
        items = self._selected_of(ShapeItem)
        if not items or self._loading:
            return
        now = self._read_shape_style()
        changes = self._changed_only(now, self._base_shape)
        self._base_shape = now
        for item in items:
            for key, value in changes.items():
                setattr(item, key, QtGui.QColor(value) if key == "color" else value)
        self._batch_done(items)

    def _on_page_bg(self, color):
        self.scene.set_background(color.name())
        self._schedule_thumb()
        self._changed()

    def _edit_item(self, item):
        if isinstance(item, TextItem):
            text, ok = TextEditDialog.get_text(self, "Edit text", item.text)
            if ok:
                item.set_text(text)
                self._refresh_layers()
                self._after_change(item, True)
                self.check_typos([item])
        elif isinstance(item, ImageItem):
            self.replace_selected_photo()

    def check_typos(self, items, manual=False):
        """Look for typos in text layers (the way Preferences says) and apply only the fixes the user confirms."""
        from windows import typo_dialog
        items = [i for i in items if isinstance(i, TextItem) and i.text.strip()]
        if not items:
            return 0
        answers = typo_dialog.check_texts(self, [(i.name or "Text", i.text) for i in items], show_nothing=manual)
        for index, text in answers.items():
            items[index].set_text(text)
        if answers:
            self._refresh_layers()
            self._schedule_thumb()
            self._changed(True)
        return len(answers)

    def check_page_typos(self):
        self.check_typos([i for i in self.scene.content_items() if isinstance(i, TextItem)], manual=True)

    def replace_selected_photo(self):
        item = self.single_item()
        if not isinstance(item, ImageItem):
            return
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(self, "Choose photo", "", IMAGE_FILTER)
        if path:
            key = self.store.add_path(path)
            if key:
                item.key = key
                self._add_library(key)
                self._retitle(item)
                self._after_change(item, True)

    def clear_selected_photo(self):
        """Empty the selected frame; its picture stays on the canvas as a free photo."""
        item = self.single_item()
        if isinstance(item, ImageItem):
            self.extract_photo(item)

    def discard_photo(self, item):
        """Empty a frame and let the picture go."""
        if isinstance(item, ImageItem) and item.key:
            item.key = None
            item.zoom, item.focus_x, item.focus_y = 1.0, 0.5, 0.5
            self._retitle(item)
            self._after_change(item, True)

    def extract_photo(self, item):
        """Take the picture out of a frame and put it on the canvas as its own photo; the frame is left empty."""
        if not isinstance(item, ImageItem) or not item.key:
            return None
        pixmap = self.store.pixmap(item.key)
        if pixmap is None:
            return None
        key, name = item.key, item.name if item.name_custom else self.store.label(item.key)
        # The whole picture, as large as the frame is (kept in proportion), centred on the frame
        scale = max(item.w, item.h) / float(max(pixmap.width(), pixmap.height()))
        width, height = pixmap.width() * scale, pixmap.height() * scale
        center = item.mapToScene(QtCore.QPointF(item.w / 2.0, item.h / 2.0))
        free = ImageItem(width, height, key)
        free.name = name
        free.setPos(center.x() - width / 2.0, center.y() - height / 2.0)
        free.setRotation(item.rotation())
        self.discard_photo(item)
        self._add_item(free)
        return free

    # ------------------------------------------------------------------ save / open / export
    def design_dict(self):
        self.snapshot_page()
        self.import_used_pictures()
        self._store_set()
        used = {i["key"] for entry in self.sets for page in (entry.get("pages") or []) for i in page["items"]
                if i.get("key")}
        frames = {}
        for key in used:
            if key.startswith("frame:") and key in self.store.images:
                buffer = QtCore.QBuffer()
                buffer.open(QtCore.QIODevice.WriteOnly)
                self.store.images[key].save(buffer, "PNG")
                frames[key] = base64.b64encode(bytes(buffer.data())).decode("ascii")
        sets = [{"id": entry["id"], "name": entry.get("name") or "Set", "pages": entry.get("pages") or []}
                for entry in self.sets]
        return {"version": 1, "width": self.width_px, "height": self.height_px, "pages": self.pages,
                "frames": frames, "sets": sets, "active_set": self.set_index}

    def load_design(self, data):
        for key, encoded in data.get("frames", {}).items():
            image = QtGui.QImage.fromData(base64.b64decode(encoded), "PNG")
            if not image.isNull():
                self.store.images[key] = image
                self.store.pixmaps.pop(key, None)
        self._restoring = True
        try:
            sets = [dict(entry) for entry in data.get("sets") or [] if isinstance(entry, dict)]
            if sets:
                active = max(0, min(int(data.get("active_set", 0) or 0), len(sets) - 1))
                self.sets = [{"id": entry.get("id") or uuid.uuid4().hex[:8], "name": entry.get("name") or "Set",
                              "pages": entry.get("pages") or [{"bg": "#ffffff", "items": []}]} for entry in sets]
                self.set_index = active
                self.pages = self.sets[active]["pages"]
            else:
                self.pages = data.get("pages") or [{"bg": "#ffffff", "items": []}]
                self.sets = [{"id": uuid.uuid4().hex[:8], "name": "Main", "pages": self.pages}]
                self.set_index = 0
            self._refresh_set_tabs()
            self.set_canvas_size(data.get("width", self.width_px), data.get("height", self.height_px))
            self._sync_preset_combo()
            self.current = 0
            self._load_page(0)
            self._refresh_pages_list()
        finally:
            self._restoring = False
        for entry in self.sets:
            for page in entry.get("pages") or []:
                for item_data in page.get("items", []):
                    key = item_data.get("key")
                    if key and os.path.exists(key):
                        self._add_library(key)
        self._reset_history()
        self._sets_dirty = False

    def mark_saved(self):
        self.commit()
        self._clean_key = self._state_key()
        self._sets_dirty = False

    def save_design(self):
        path, _filter = QtWidgets.QFileDialog.getSaveFileName(self, "Save design", "design.osthumb",
                                                              "Thumbnail design (*.osthumb)")
        if not path:
            return False
        if not path.endswith(".osthumb"):
            path += ".osthumb"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.design_dict(), handle)
        self.commit()
        self._clean_key = self._state_key()
        self._sets_dirty = False
        return True

    def open_design(self):
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(self, "Open design", "",
                                                              "Thumbnail design (*.osthumb)")
        if path:
            with open(path, encoding="utf-8") as handle:
                self.load_design(json.load(handle))

    def _open_export_center(self):
        from classes.app import get_app
        get_app().window.show_export_center("pictures")

    def render_page_image(self, index):
        """One page as an image (the page being edited is taken from the live scene)."""
        if index == self.current:
            self.snapshot_page()
            return render_scene(self.scene)
        scene = PageScene(self.width_px, self.height_px, self.store)
        fill_scene(scene, self.pages[index])
        image = render_scene(scene)
        scene.deleteLater()
        return image

    def render_all_pages(self):
        self.snapshot_page()
        images = []
        for index in range(len(self.pages)):
            scene = PageScene(self.width_px, self.height_px, self.store)
            fill_scene(scene, self.pages[index])
            images.append(render_scene(scene))
            scene.deleteLater()
        return images

    def export_page(self):
        path, selected = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export page", "page-%d.png" % (self.current + 1), "PNG (*.png);;JPEG (*.jpg)")
        if path:
            self.snapshot_page()
            render_scene(self.scene).save(path, quality=95)

    def export_all_images(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Export all pages to folder")
        if not folder:
            return
        fmt, ok = QtWidgets.QInputDialog.getItem(self, "Format", "Image format", ["png", "jpg"], 0, False)
        if not ok:
            return
        for number, image in enumerate(self.render_all_pages(), 1):
            image.save(os.path.join(folder, "page-%02d.%s" % (number, fmt)), quality=95)

    def export_pdf(self):
        path, _filter = QtWidgets.QFileDialog.getSaveFileName(self, "Export PDF", "catalog.pdf", "PDF (*.pdf)")
        if path:
            self.write_pdf(path)

    def write_pdf(self, path, dpi=150):
        self.write_pdf_images(self.render_all_pages(), path, dpi)

    def write_pdf_images(self, images, path, dpi=150):
        pdf = QtGui.QPdfWriter(path)
        pdf.setResolution(dpi)
        pdf.setPageSize(QtGui.QPageSize(QtCore.QSizeF(self.width_px / dpi * 25.4, self.height_px / dpi * 25.4),
                                        QtGui.QPageSize.Millimeter))
        pdf.setPageMargins(QtCore.QMarginsF(0, 0, 0, 0))
        painter = QtGui.QPainter(pdf)
        for number, image in enumerate(images):
            if number:
                pdf.newPage()
            painter.drawImage(QtCore.QRect(0, 0, pdf.width(), pdf.height()), image)
        painter.end()

    def showEvent(self, event):
        super().showEvent(event)
        QtCore.QTimer.singleShot(0, self.view.fit)
