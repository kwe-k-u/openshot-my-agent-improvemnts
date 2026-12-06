"""
 @file
 @brief Keeps every window with a title bar inside the screen's work area

 On a small or scaled screen (for example 1920x1080 at 125 %, a 1536x824 work area) a window can open taller than the
 screen, or be restored where it was on a bigger one, so its title bar and close button end up off screen. Whenever a
 window with a title bar is shown, it is made to fit: shrunk to the work area if it is too big (as far as its content
 allows) and moved so the whole frame, and above all the title bar, is on screen. Popups, tool tips, splash screens,
 frameless overlays and maximized or full-screen windows are left alone.
"""

from qt_api import QApplication, QEvent, QObject, QRect, Qt, QTimer

SKIP_TYPES = (Qt.Popup, Qt.ToolTip, Qt.SplashScreen, Qt.Desktop, Qt.SubWindow)
# typical Windows frame at 100 %, used only before the real frame is known
GUESS = (8, 31, 8, 8)


def _screen_for(widget):
    from qt_api import QGuiApplication
    frame = widget.frameGeometry()
    screen = QGuiApplication.screenAt(frame.center())
    if screen is None:
        parent = widget.parentWidget()
        if parent is not None and parent.isVisible():
            screen = QGuiApplication.screenAt(parent.frameGeometry().center())
    if screen is None:
        handle = widget.windowHandle()
        screen = handle.screen() if handle is not None else None
    return screen or QGuiApplication.primaryScreen()


def should_fit(widget):
    if widget is None or not widget.isWindow() or not widget.isVisible():
        return False
    if widget.property("keepOffScreen"):
        return False
    flags = int(widget.windowFlags())
    kind = flags & int(Qt.WindowType_Mask)
    if kind in [int(t) for t in SKIP_TYPES] or flags & int(Qt.FramelessWindowHint):
        return False
    if int(widget.windowState()) & int(Qt.WindowMaximized | Qt.WindowFullScreen | Qt.WindowMinimized):
        return False
    return True


def frame_margins(widget):
    """(left, top, right, bottom) of the window frame around the client area."""
    frame, geo = widget.frameGeometry(), widget.geometry()
    margins = (geo.left() - frame.left(), geo.top() - frame.top(),
               frame.right() - geo.right(), frame.bottom() - geo.bottom())
    if margins[1] <= 0:     # not decorated yet
        return GUESS
    return margins


def fitted(geo, margins, avail, minimum):
    """Where the client area should go so the frame fits `avail`. Pure so it can be tested."""
    left, top, right, bottom = margins
    max_w = max(1, avail.width() - left - right)
    max_h = max(1, avail.height() - top - bottom)
    width = max(min(geo.width(), max_w), min(minimum[0], max_w))
    height = max(min(geo.height(), max_h), min(minimum[1], max_h))
    frame_w, frame_h = width + left + right, height + top + bottom
    x = geo.x() - left
    y = geo.y() - top
    x = min(x, avail.x() + avail.width() - frame_w)
    y = min(y, avail.y() + avail.height() - frame_h)
    x = max(x, avail.x())
    y = max(y, avail.y())          # the title bar wins over the bottom edge
    return QRect(x + left, y + top, width, height)


def fit(widget):
    """Make a shown window fit its screen. Returns True if it moved or changed size."""
    try:
        if not should_fit(widget):
            return False
        screen = _screen_for(widget)
        if screen is None:
            return False
        avail = screen.availableGeometry()
        margins = frame_margins(widget)
        geo = widget.geometry()
        # Content that cannot get smaller than the screen is squeezed rather than left unreachable
        hint = widget.minimumSizeHint()
        minimum = (max(widget.minimumWidth(), hint.width() if hint.isValid() else 0),
                   max(widget.minimumHeight(), hint.height() if hint.isValid() else 0))
        target = fitted(geo, margins, avail, minimum)
        if target == geo:
            return False
        max_w = avail.width() - margins[0] - margins[2]
        max_h = avail.height() - margins[1] - margins[3]
        if widget.minimumWidth() > max_w or widget.minimumHeight() > max_h:
            widget.setMinimumSize(min(widget.minimumWidth(), max_w), min(widget.minimumHeight(), max_h))
        if target.size() != geo.size():
            widget.resize(target.size())
        widget.move(target.x() - margins[0], target.y() - margins[1])    # move() places the frame
        return True
    except RuntimeError:     # deleted while waiting
        return False


class WindowFitter(QObject):
    """Installed on the application: fits each window when it is shown, and again once its layout has settled."""

    def __init__(self, app):
        super().__init__(app)
        self._show = QEvent.Show
        app.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == self._show and obj.isWidgetType() and obj.isWindow():
            QTimer.singleShot(0, lambda w=obj: fit(w))
            QTimer.singleShot(400, lambda w=obj: fit(w))
        return False


def install(app=None):
    app = app or QApplication.instance()
    fitter = getattr(app, "_window_fitter", None)
    if fitter is None:
        fitter = app._window_fitter = WindowFitter(app)
    return fitter
