"""
 @file
 @brief Several timelines in one project

 A project can hold any number of timelines (sequences). They share the project's files, profile and settings; each
 has its own clips, transitions, tracks, markers, length, zoom and playhead.

 The timeline being edited lives where it always has, at the top level of the project ("clips", "effects",
 "layers"...), so every part of the editor keeps working unchanged. The project's "timelines" list names every
 timeline and holds the content of the ones not being edited; "active_timeline" says which one is open.
 Switching moves the open timeline's content into its entry and the chosen one's content to the top level, then
 reloads the editor from the project (this starts a fresh undo history).
"""

import copy

from classes.app import get_app
from classes.logger import log

# What belongs to one timeline (everything else in the project is shared)
TIMELINE_KEYS = ("clips", "effects", "layers", "markers", "duration", "playhead_position", "scale", "tick_pixels")
DEFAULT_NAME = "Timeline %d"


def _data():
    return get_app().project._data


def ensure():
    """Give an older project (one timeline, no list) its list. Returns the list."""
    data = _data()
    entries = data.get("timelines")
    if not isinstance(entries, list) or not entries:
        entries = [{"id": "T1", "name": DEFAULT_NAME % 1}]
        data["timelines"] = entries
    ids = [e.get("id") for e in entries]
    if data.get("active_timeline") not in ids:
        data["active_timeline"] = ids[0]
    return entries


def entries():
    return ensure()


def active_id():
    ensure()
    return _data()["active_timeline"]


def entry(timeline_id):
    return next((e for e in ensure() if e.get("id") == timeline_id), None)


def name_of(timeline_id):
    found = entry(timeline_id)
    return (found or {}).get("name") or "Timeline"


def content(timeline_id):
    """A copy of one timeline's clips, transitions, tracks... (the open one is read from the project itself)."""
    data = _data()
    if timeline_id == active_id():
        return {key: copy.deepcopy(data.get(key)) for key in TIMELINE_KEYS if key in data}
    stored = entry(timeline_id) or {}
    return {key: copy.deepcopy(stored.get(key)) for key in TIMELINE_KEYS if key in stored}


def project_for(timeline_id, project_data):
    """`project_data` (a copy of the project, as export makes) turned into the given timeline."""
    stored_fps = None if timeline_id == active_id() else (entry(timeline_id) or {}).get("fps")
    for key, value in content(timeline_id).items():
        project_data[key] = value
    catch_up(project_data, stored_fps)
    return project_data


def _fps_float(fps):
    try:
        return float(fps["num"]) / float(fps["den"])
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return 0.0


def catch_up(project_data, stored_fps):
    """Bring a timeline that was stored away up to date with the project it now sits in (top-level keys of
    `project_data`):
      - the project's frame rate changed since: snap timing to the new frame grid and move keyframes so they stay
        at the same time (what the editor does to the open timeline when the frame rate changes);
      - clips follow their file's current path, and clips whose file was removed from the project are dropped
        (what opening a project does for the open timeline)."""
    import types
    fps = project_data.get("fps")
    old, new = _fps_float(stored_fps), _fps_float(fps)
    if old > 0 and new > 0 and abs(old - new) > 1e-9:
        from classes.convert_framerate import change_profile
        from classes.keyframe_scaler import KeyframeScaler
        from classes.direct_text import sync_text_fps
        profile = types.SimpleNamespace(info=types.SimpleNamespace(
            fps=types.SimpleNamespace(num=int(fps["num"]), den=int(fps["den"]))))
        change_profile((project_data.get("clips") or []) + (project_data.get("effects") or []), profile)
        KeyframeScaler(factor=new / old)(project_data)
        sync_text_fps(project_data)
        log.info("Timeline converted from %.3f to %.3f fps", old, new)
    paths = {f.get("id"): f.get("path") for f in project_data.get("files") or []}
    kept = []
    for clip in project_data.get("clips") or []:
        file_id = clip.get("file_id")
        if file_id and file_id not in paths:
            log.info("Dropped a clip whose file is no longer in the project: %s", clip.get("title") or file_id)
            continue
        reader = clip.get("reader")
        if file_id and isinstance(reader, dict) and paths.get(file_id) is not None and not clip.get("direct_text"):
            reader["path"] = paths[file_id]
        kept.append(clip)
    if "clips" in project_data:
        project_data["clips"] = kept
    return project_data


def _empty_layers():
    """The open timeline's tracks, emptied (same names, types and order; new ids)."""
    project = get_app().project
    layers = []
    for layer in copy.deepcopy(_data().get("layers") or []):
        layer["id"] = "L%s" % project.generate_id(6)
        layer["lock"] = False
        layers.append(layer)
    return layers or [{"id": "L1", "label": "", "number": 1000000, "y": 0, "lock": False}]


def _unique_name(base):
    names = {e.get("name") for e in ensure()}
    if base not in names:
        return base
    number = 2
    while "%s %d" % (base, number) in names:
        number += 1
    return "%s %d" % (base, number)


def _new_id():
    used = {e.get("id") for e in ensure()}
    number = len(used) + 1
    while "T%d" % number in used:
        number += 1
    return "T%d" % number


def _store_open():
    """Move the open timeline's content into its entry (top level keeps a copy until replaced)."""
    data = _data()
    current = entry(active_id())
    for key in TIMELINE_KEYS:
        if key in data:
            current[key] = copy.deepcopy(data[key])
    # the frame rate its timing and keyframes are in (the project's may change before it is opened again)
    current["fps"] = copy.deepcopy(data.get("fps"))


def _reload(window):
    project = get_app().project
    project.has_unsaved_changes = True
    if window is not None:
        try:
            window.clearSelections()
        except Exception:    # pylint: disable=broad-except
            pass
    get_app().updates.load(project._data, reset_history=True)
    if window is not None:
        for name in ("timeline_tabs",):
            tabs = getattr(window, name, None)
            if tabs is not None:
                tabs.refresh()


def switch(timeline_id, window=None):
    """Open another timeline for editing."""
    if timeline_id == active_id() or entry(timeline_id) is None:
        return False
    _store_open()
    data = _data()
    target = entry(timeline_id)
    for key in TIMELINE_KEYS:
        if key in target:
            data[key] = target.pop(key)
        elif key in ("clips", "effects", "markers"):
            data[key] = []
    catch_up(data, target.pop("fps", None))
    data["active_timeline"] = timeline_id
    log.info("Switched to timeline %s (%s)", timeline_id, target.get("name"))
    _reload(window)
    return True


def add(window=None, name=None, duplicate=False):
    """A new timeline (empty, or a copy of the open one), opened at once. Returns its id."""
    ensure()
    timeline_id = _new_id()
    if duplicate:
        base = _unique_name("%s copy" % name_of(active_id()))
        new = {"id": timeline_id, "name": name or base}
        new.update(content(active_id()))
        project = get_app().project
        for item in (new.get("clips") or []) + (new.get("effects") or []):
            item["id"] = project.generate_id()
    else:
        new = {"id": timeline_id, "name": name or _unique_name(DEFAULT_NAME % (len(ensure()) + 1)),
               "clips": [], "effects": [], "markers": [], "layers": _empty_layers(), "duration": 300,
               "playhead_position": 0}
    new["fps"] = copy.deepcopy(_data().get("fps"))
    _data()["timelines"].append(new)
    switch(timeline_id, window)
    return timeline_id


def rename(timeline_id, name):
    found = entry(timeline_id)
    name = (name or "").strip()
    if found is None or not name:
        return False
    found["name"] = name
    get_app().project.has_unsaved_changes = True
    return True


def delete(timeline_id, window=None):
    """Remove a timeline (never the last one). Deleting the open one opens a neighbour first."""
    items = ensure()
    if len(items) < 2 or entry(timeline_id) is None:
        return False
    if timeline_id == active_id():
        index = next(i for i, e in enumerate(items) if e.get("id") == timeline_id)
        neighbour = items[index - 1 if index > 0 else 1]["id"]
        switch(neighbour, window)
    _data()["timelines"] = [e for e in ensure() if e.get("id") != timeline_id]
    get_app().project.has_unsaved_changes = True
    if window is not None and getattr(window, "timeline_tabs", None) is not None:
        window.timeline_tabs.refresh()
    return True


def move(timeline_id, new_index):
    items = ensure()
    found = entry(timeline_id)
    if found is None:
        return
    items.remove(found)
    items.insert(max(0, min(len(items), new_index)), found)
    get_app().project.has_unsaved_changes = True
