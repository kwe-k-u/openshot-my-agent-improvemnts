"""
 @file
 @brief One line-icon set for the new shell (24 px grid, 1.8 px strokes), drawn in any token colour.
"""

from qt_api import QByteArray, QIcon, QPainter, QPixmap, Qt, QApplication, QSize
from qt_api import QSvgRenderer

# Path data on a 24x24 grid. "fill:" prefix = filled shape instead of a stroke.
PATHS = {
    "media": ["M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z", "M7 5v14M17 5v14M3 9.5h4M17 9.5h4M3 14.5h4M17 14.5h4"],
    "effects": ["M5 19L15 9", "M14 4v3M18.5 5.5l-2 2M20 10h-3M9 4l.8 2M4 9l2 .8"],
    "transitions": ["M5 6h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2z", "M14 6h5a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-5"],
    "titles": ["M5 6h14M12 6v13M9 19h6"],
    "templates": ["M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z", "M3 9h18M10 9v11"],
    "stickers": ["M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17z", "M8.5 14.5c1.8 2 5.2 2 7 0", "M9.3 10h.01M14.7 10h.01"],
    "generate": ["M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z", "M18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"],
    "search": ["M11 4.5a6.5 6.5 0 1 1 0 13 6.5 6.5 0 0 1 0-13z", "M16 16l4 4"],
    "save": ["M5 4h11l3 3v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1z", "M8 4v5h7V4M8 20v-6h8v6"],
    "export": ["M12 15V4M7 9l5-5 5 5M5 15v4h14v-4"],
    "check": ["M5 13l4 4L19 7"],
    "select": ["fill:M5 3l14 8-6 1.5L10 19z"],
    "razor": ["M6 15a3 3 0 1 1 0 6 3 3 0 0 1 0-6zM18 15a3 3 0 1 1 0 6 3 3 0 0 1 0-6z", "M8 16L18 3M16 16L6 3"],
    "timing": ["M12 5.5a7.5 7.5 0 1 1 0 15 7.5 7.5 0 0 1 0-15z", "M12 9v4l3 2M10 3h4"],
    "text": ["M5 6h14M12 6v13"],
    "snap": ["M6 4v8a6 6 0 0 0 12 0V4M6 8h4M14 8h4"],
    "keys": ["M12 4l8 8-8 8-8-8z", "M12 10.4a1.6 1.6 0 1 1 0 3.2 1.6 1.6 0 0 1 0-3.2z"],
    "marker": ["M6 3h12v13l-6 5-6-5z"],
    "prev": ["M15 5l-7 7 7 7"],
    "next": ["M9 5l7 7-7 7"],
    "zoom_in": ["M5 12h14M12 5v14"],
    "zoom_out": ["M5 12h14"],
    "fit": ["M4 9V5h4M20 9V5h-4M4 15v4h4M20 15v4h-4M8 12h8"],
    "center": ["M12 3v18M7 8l5-5 5 5", "M4 21h16"],
    "add_track": ["M12 5v14M5 12h14"],
    "undo": ["M9 14L4 9l5-5", "M4 9h10a6 6 0 0 1 0 12h-3"],
    "redo": ["M15 14l5-5-5-5", "M20 9H10a6 6 0 0 0 0 12h3"],
    "mark_in": ["M10 5H6v14h4"],
    "mark_out": ["M14 5h4v14h-4"],
    "loop": ["M4 12a6 6 0 0 1 6-6h9M16 3l3 3-3 3M20 12a6 6 0 0 1-6 6H5M8 21l-3-3 3-3"],
    "volume": ["fill:M4 9v6h4l5 4V5L8 9z", "M16 9a4 4 0 0 1 0 6"],
    "expand_timeline": ["M3 12h18M7 8l-4 4 4 4M17 8l4 4-4 4"],
    "fullscreen": ["M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"],
    "eye": ["M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z", "M12 9.2a2.8 2.8 0 1 1 0 5.6 2.8 2.8 0 0 1 0-5.6z"],
    "eye_off": ["M3 3l18 18", "M10.6 6.1A10 10 0 0 1 12 6c6.4 0 10 6 10 6a17 17 0 0 1-3 3.6M6.6 6.6C3.8 8.4 2 12 2 12s3.6 6.5 10 6.5c1.7 0 3.2-.4 4.4-1"],
    "speaker": ["fill:M4 9v6h4l5 4V5L8 9z", "M16 9a4 4 0 0 1 0 6M18.5 6.5a7.5 7.5 0 0 1 0 11"],
    "mute": ["fill:M4 9v6h4l5 4V5L8 9z", "M16 9l5 6M21 9l-5 6"],
    "lock": ["M7 11h10a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-6a2 2 0 0 1 2-2z", "M8 11V8a4 4 0 0 1 8 0v3"],
    "colour": ["M12 3.5a8.5 8.5 0 1 0 0 17c1.2 0 1.8-.8 1.8-1.7 0-1.4-1.3-1.6-1.3-2.8 0-.9.8-1.5 1.7-1.5H17a3.5 3.5 0 0 0 3.5-3.5c0-4.2-3.8-7.5-8.5-7.5z",
               "M7.5 11h.01M10 7.5h.01M14.5 7.5h.01"],
    "audio": ["M4 10v4M8 6v12M12 9v6M16 4v16M20 10v4"],
    "captions": ["M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z", "M7 13h4M13 13h4M7 16h10"],
    "thumbnail": ["M4 5h16v14H4z", "M4 15l5-4 4 3 3-2 4 3"],
    "inspector": ["M4 6h16M4 12h16M4 18h16", "M8 4v4M16 10v4M11 16v4"],
    "folder": ["M3 7h7l2 2h9v10H3z"],
    "command": ["M8 4a2 2 0 1 0 0 4h8a2 2 0 1 0 0-4 2 2 0 0 0-2 2v12a2 2 0 0 0 2 2 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 2 2 0 0 0 2-2V6a2 2 0 0 0-2-2z"],
}


def svg(name, color, stroke=1.8):
    parts = []
    for d in PATHS[name]:
        if d.startswith("fill:"):
            parts.append('<path d="%s" fill="%s"/>' % (d[5:], color))
        else:
            parts.append('<path d="%s" fill="none" stroke="%s" stroke-width="%s" stroke-linecap="round" '
                         'stroke-linejoin="round"/>' % (d, color, stroke))
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">%s</svg>' % "".join(parts)


def pixmap(name, color, size=18, stroke=1.8):
    app = QApplication.instance()
    ratio = app.devicePixelRatio() if app else 1.0
    px = QPixmap(int(size * ratio), int(size * ratio))
    px.fill(Qt.transparent)
    renderer = QSvgRenderer(QByteArray(svg(name, color, stroke).encode("utf-8")))
    painter = QPainter(px)
    painter.setRenderHint(QPainter.Antialiasing)
    renderer.render(painter)
    painter.end()
    px.setDevicePixelRatio(ratio)
    return px


def icon(name, color="#A9B6C8", active="#91C3FF", size=18, stroke=1.8, disabled="#5E6C82"):
    """QIcon with normal / checked-or-active / disabled colours."""
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size, stroke), QIcon.Normal, QIcon.Off)
    ic.addPixmap(pixmap(name, active, size, stroke), QIcon.Normal, QIcon.On)
    ic.addPixmap(pixmap(name, active, size, stroke), QIcon.Active, QIcon.On)
    ic.addPixmap(pixmap(name, color, size, stroke), QIcon.Active, QIcon.Off)
    ic.addPixmap(pixmap(name, disabled, size, stroke), QIcon.Disabled, QIcon.Off)
    return ic
