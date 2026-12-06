"""
 @file
 @brief Click a spot in the preview that should be neutral (white or grey) and hand back the colour shown there
"""

from qt_api import Qt, QObject, pyqtSignal

SAMPLE_RADIUS = 4    # pixels of the frame averaged around the click


class WhitePicker(QObject):
    """Armed from the Color panel; the next click on the preview reports the average colour (0..1) at that spot."""

    picked = pyqtSignal(tuple)
    cancelled = pyqtSignal()

    def __init__(self, widget):
        super().__init__(widget)
        self.vw = widget
        self.active = False

    def arm(self):
        self.active = True
        self.vw.setCursor(Qt.CrossCursor)

    def cancel(self):
        if self.active:
            self.active = False
            self.vw.unsetCursor()
            self.cancelled.emit()

    def handle_press(self, event):
        """True when the click was taken (any button ends the pick; only the left one picks)."""
        if not self.active:
            return False
        rgb = self.sample(event.pos()) if event.button() == Qt.LeftButton else None
        self.active = False
        self.vw.unsetCursor()
        if rgb is None:
            self.cancelled.emit()
        else:
            self.picked.emit(rgb)
        return True

    def sample(self, pos):
        """Average colour of the frame shown under a widget position, or None when the click missed the picture."""
        image = getattr(self.vw, "current_image", None)
        if image is None or image.isNull():
            return None
        viewport = self.vw.centeredViewport(self.vw.width(), self.vw.height())
        if viewport.width() <= 0 or viewport.height() <= 0:
            return None
        x = int((pos.x() - viewport.x()) / viewport.width() * image.width())
        y = int((pos.y() - viewport.y()) / viewport.height() * image.height())
        if not (0 <= x < image.width() and 0 <= y < image.height()):
            return None
        total, count = [0.0, 0.0, 0.0], 0
        for yy in range(max(0, y - SAMPLE_RADIUS), min(image.height(), y + SAMPLE_RADIUS + 1)):
            for xx in range(max(0, x - SAMPLE_RADIUS), min(image.width(), x + SAMPLE_RADIUS + 1)):
                color = image.pixelColor(xx, yy)
                total[0] += color.redF()
                total[1] += color.greenF()
                total[2] += color.blueF()
                count += 1
        return tuple(t / count for t in total) if count else None
