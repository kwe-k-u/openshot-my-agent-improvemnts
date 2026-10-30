"""
 @file
 @brief Shared "snap rotation to 0 / 90 / 180 / 270 degrees" switch for the picture editor and the video preview
"""

TOLERANCE = 7.0    # degrees: how close a rotation must be to a right angle to snap to it

enabled = True
_listeners = []


def add_listener(callback):
    if callback not in _listeners:
        _listeners.append(callback)


def set_enabled(on):
    global enabled
    on = bool(on)
    if on == enabled:
        return
    enabled = on
    for callback in list(_listeners):
        try:
            callback(on)
        except RuntimeError:    # the widget behind the callback is gone
            _listeners.remove(callback)


def right_angle(angle):
    """The multiple of 90 degrees `angle` is within TOLERANCE of, else None (any range of angles)."""
    nearest = round(angle / 90.0) * 90.0
    return nearest if abs(angle - nearest) <= TOLERANCE else None


def label(angle):
    """Text for an angle read-out: 0 to 360 degrees, no decimals when it is whole."""
    shown = angle % 360.0
    return "%d°" % round(shown) if abs(shown - round(shown)) < 0.05 else "%.1f°" % shown
