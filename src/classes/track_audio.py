"""
 @file
 @brief Per-track settings that change what the engine plays: a volume limit, and the magnet that closes gaps

 Volume limit: a track can have a ceiling in dB (0 dB = 100 %, -6 dB = 50 %, +6 dB = 200 %). No clip on that track
 is ever played or exported louder than the ceiling, whatever its own Volume says or animates to. The project keeps
 each clip's own volume; only the copy handed to the engine (preview and export) is capped, so raising or removing the
 limit brings the clips' own levels straight back.

 Magnet: a magnetic track keeps its clips packed to the left, with no gaps between them. After any change on the track
 (a clip moved, trimmed, removed or added) the clips are slid left in order, as part of the same undo step.
"""

import copy
import json
import math

from classes.logger import log

LIMIT_KEY = "volume_limit_db"
MAGNET_KEY = "magnetic"


def db_to_gain(db):
    return math.pow(10.0, float(db) / 20.0)


def gain_to_db(gain):
    return 20.0 * math.log10(max(1e-6, float(gain)))


def limits(project_data):
    """{layer number: gain ceiling} for tracks that have a volume limit."""
    out = {}
    for layer in (project_data or {}).get("layers") or []:
        if not isinstance(layer, dict):
            continue
        value = layer.get(LIMIT_KEY)
        if value is None or value == "":
            continue
        try:
            out[int(layer.get("number", 0))] = db_to_gain(float(value))
        except (TypeError, ValueError):
            continue
    return out


def cap_clip(clip, ceiling):
    """A copy of the clip whose volume never goes above `ceiling` (a gain, 1.0 = 100 %)."""
    clip = copy.deepcopy(clip)
    volume = clip.get("volume")
    points = volume.get("Points") if isinstance(volume, dict) else None
    if not points:
        clip["volume"] = {"Points": [{"co": {"X": 1.0, "Y": min(1.0, ceiling)}, "interpolation": 2}]}
        return clip
    for point in points:
        try:
            co = point.get("co") or {}
            if float(co.get("Y", 1.0)) > ceiling:
                co["Y"] = ceiling
                # flatten the curve handles too, so a bezier cannot overshoot the ceiling between points
                for handle in ("handle_left", "handle_right"):
                    if isinstance(point.get(handle), dict):
                        point[handle]["Y"] = min(float(point[handle].get("Y", 0.0) or 0.0), 1.0)
        except (TypeError, ValueError, AttributeError):
            continue
    return clip


def capped(clip, ceilings):
    if not isinstance(clip, dict) or not ceilings:
        return clip
    try:
        ceiling = ceilings.get(int(clip.get("layer", -1)))
    except (TypeError, ValueError):
        return clip
    return cap_clip(clip, ceiling) if ceiling is not None else clip


def engine_project(project_data):
    """The project as the engine should see it: clips on limited tracks capped. The original is never changed."""
    ceilings = limits(project_data)
    if not ceilings:
        return project_data
    data = dict(project_data)
    data["clips"] = [capped(c, ceilings) for c in project_data.get("clips") or []]
    return data


def engine_payload(payload, project_data, is_diff):
    """Cap clip volumes in a JSON payload on its way to the engine (a load or a diff). Unchanged when no track has a
    limit, so normal editing pays nothing for this."""
    ceilings = limits(project_data)
    if not ceilings:
        return payload
    try:
        data = json.loads(payload)
        if not is_diff:
            data["clips"] = [capped(c, ceilings) for c in data.get("clips") or []]
            return json.dumps(data)
        for change in data if isinstance(data, list) else []:
            key = change.get("key") or []
            value = change.get("value")
            if key and key[0] == "clips":
                if len(key) == 1 and isinstance(value, list):
                    change["value"] = [capped(c, ceilings) for c in value]
                elif len(key) == 2 and isinstance(value, dict) and "layer" in value:
                    change["value"] = capped(value, ceilings)
                elif len(key) == 2 and isinstance(value, dict):
                    # a partial update: cap with the clip's track from the project
                    clip_id = key[1].get("id") if isinstance(key[1], dict) else None
                    current = next((c for c in project_data.get("clips") or [] if c.get("id") == clip_id), None)
                    if current is not None and ("volume" in value or "layer" in value):
                        merged = dict(current)
                        merged.update(value)
                        change["value"] = capped(merged, ceilings)
        return json.dumps(data)
    except Exception:    # pylint: disable=broad-except
        log.debug("Could not apply track volume limits to an engine update", exc_info=True)
        return payload


def push_layer(timeline, project_data, layer_number):
    """Re-send every clip on a track to the engine (its limit changed)."""
    ceilings = limits(project_data)
    changes = []
    for clip in project_data.get("clips") or []:
        if int(clip.get("layer", -1)) == int(layer_number):
            changes.append({"type": "update", "key": ["clips", {"id": clip.get("id")}],
                            "value": capped(clip, ceilings) if ceilings else clip, "partial": False})
    if changes:
        timeline.ApplyJsonDiff(json.dumps(changes))


# ------------------------------------------------------------------------------------------------ track settings
def _layer(track_id):
    from classes.query import Track
    return Track.get(id=track_id)


def set_limit(track_id, db):
    """Set (or clear with None) a track's volume ceiling in dB, and update what the engine plays."""
    from classes.app import get_app
    track = _layer(track_id)
    if track is None:
        return
    if db is None:
        track.data[LIMIT_KEY] = None    # (a removed key would be kept: the project merges saved data)
    else:
        track.data[LIMIT_KEY] = round(float(db), 1)
    track.save()
    try:
        window = get_app().window
        push_layer(window.timeline_sync.timeline, get_app().project._data, track.data.get("number"))
        window.refreshFrameSignal.emit()
    except Exception:    # pylint: disable=broad-except
        log.error("Could not refresh the engine after a volume limit change", exc_info=True)


def ask_limit(parent, track):
    """Dialog: the track's ceiling as dB, with the matching percentage shown as you type."""
    from qt_api import QtWidgets
    from classes.app import get_app
    _ = get_app()._tr
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle(_("Track volume limit"))
    col = QtWidgets.QVBoxLayout(dialog)
    note = QtWidgets.QLabel(_("No clip on this track will ever play louder than this, whatever its own volume. "
                              "Clips keep their own settings: remove the limit and they sound as before."))
    note.setWordWrap(True)
    col.addWidget(note)
    row = QtWidgets.QHBoxLayout()
    enabled = QtWidgets.QCheckBox(_("Limit to"))
    spin = QtWidgets.QDoubleSpinBox()
    spin.setRange(-60.0, 12.0)
    spin.setDecimals(1)
    spin.setSingleStep(0.5)
    spin.setSuffix(" dB")
    current = track.data.get(LIMIT_KEY)
    enabled.setChecked(current is not None)
    spin.setValue(float(current) if current is not None else 0.0)
    percent = QtWidgets.QLabel()
    row.addWidget(enabled)
    row.addWidget(spin, 1)
    row.addWidget(percent)
    col.addLayout(row)

    def sync():
        spin.setEnabled(enabled.isChecked())
        percent.setText("= %d %%" % round(db_to_gain(spin.value()) * 100) if enabled.isChecked() else "")
    enabled.toggled.connect(lambda _on: sync())
    spin.valueChanged.connect(lambda _v: sync())
    sync()
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    col.addWidget(buttons)
    if dialog.exec_() == QtWidgets.QDialog.Accepted:
        set_limit(track.id, spin.value() if enabled.isChecked() else None)


# ------------------------------------------------------------------------------------------------ magnet
def is_magnetic(layer_number, project_data):
    for layer in (project_data or {}).get("layers") or []:
        if isinstance(layer, dict) and int(layer.get("number", -1)) == int(layer_number):
            return bool(layer.get(MAGNET_KEY))
    return False


def set_magnetic(track_id, on):
    """Turn a track's magnet on (closing its gaps now) or off, as one undo step."""
    import uuid
    from classes.app import get_app
    track = _layer(track_id)
    if track is None:
        return
    updates = get_app().updates
    previous = updates.transaction_id
    updates.transaction_id = str(uuid.uuid4())
    try:
        track.data[MAGNET_KEY] = bool(on)
        track.save()
        if on:
            close_gaps(int(track.data.get("number", 0)))
    finally:
        updates.transaction_id = previous


def close_gaps(layer_number):
    """Slide the clips of a track left so they sit end to end from the start of the timeline. Returns how many moved."""
    from classes.query import Clip, Transition
    clips = sorted(Clip.filter(layer=layer_number), key=lambda c: float(c.data.get("position", 0.0)))
    transitions = list(Transition.filter(layer=layer_number))
    cursor = 0.0
    moved = []
    shifts = []    # (old start, old end, how far it moved) of every clip that moves
    for clip in clips:
        length = float(clip.data.get("end", 0.0)) - float(clip.data.get("start", 0.0))
        position = float(clip.data.get("position", 0.0))
        if abs(position - cursor) > 1e-4:
            shifts.append((position, position + max(0.0, length), cursor - position))
            clip.data["position"] = round(cursor, 6)
            moved.append(clip)
        cursor += max(0.0, length)
    # A transition goes with the clip it starts on (a fade at a clip's start or end stays on that clip)
    moved_transitions = []
    for transition in transitions:
        start = float(transition.data.get("position", 0.0))
        for old_start, old_end, delta in shifts:
            if old_start - 1e-4 <= start < old_end - 1e-4:
                transition.data["position"] = round(max(0.0, start + delta), 6)
                moved_transitions.append(transition)
                break
    for clip in moved:
        clip.data.pop("reader", None)
        clip.save()
    for transition in moved_transitions:
        transition.save()
    return len(moved)


class MagnetWatcher:
    """Listens for changes and packs magnetic tracks after the user's change, inside the same undo step."""

    def __init__(self, app):
        self.app = app
        self._busy = False
        app.updates.add_listener(self)

    def changed(self, action):
        if self._busy or action is None or not action.key or action.key[0] not in ("clips", "layers"):
            return
        updates = self.app.updates
        # Undo / redo put back exactly what was there; live drags are packed when they are committed
        if action.type == "load" or getattr(updates, "_is_processing_history", False) or updates.ignore_history:
            return
        data = self.app.project._data
        if not any(isinstance(l, dict) and l.get(MAGNET_KEY) for l in data.get("layers") or []):
            return
        from qt_api import QTimer
        QTimer.singleShot(0, self._pack)

    def _pack(self):
        if self._busy:
            return
        updates = self.app.updates
        from qt_api import QApplication, QTimer, Qt
        # wait while a drag or live edit is still going on
        if QApplication.mouseButtons() != Qt.NoButton or updates.ignore_history:
            QTimer.singleShot(150, self._pack)
            return
        data = self.app.project._data
        layers = [int(l.get("number", 0)) for l in data.get("layers") or [] if isinstance(l, dict) and l.get(MAGNET_KEY)]
        if not layers:
            return
        self._busy = True
        try:
            # join the last undo step, so one Ctrl+Z takes back the edit and the packing together
            history = getattr(updates, "actionHistory", None) or []
            previous = updates.transaction_id
            last = history[-1] if history else None
            joined = getattr(last, "transaction", None) if last is not None else None
            if joined:
                updates.transaction_id = joined
            try:
                for number in layers:
                    close_gaps(number)
            finally:
                updates.transaction_id = previous
        except Exception:    # pylint: disable=broad-except
            log.warning("Could not close the gaps on a magnetic track", exc_info=True)
        finally:
            self._busy = False
