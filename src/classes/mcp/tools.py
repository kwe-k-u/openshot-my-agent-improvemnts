"""
 @file
 @brief The tools an AI agent can call: what each one is, which permission category it needs and what it does

 Handlers run on the editor's UI thread (the Gateway sees to that). A handler returns plain data, an Image,
 or a Deferred for work that finishes later (speech to text and other background jobs).
"""

import base64
import contextlib
import copy
import json
import os
import tempfile
import threading
import time

from classes.logger import log
from classes.mcp import permissions


class ToolError(Exception):
    pass


class Image:
    def __init__(self, png, text=""):
        self.png, self.text = png, text


class Deferred:
    """A result that arrives later: the HTTP thread waits for `event`."""

    def __init__(self):
        self.event = threading.Event()
        self.result = None
        self.error = None

    def finish(self, result=None, error=None):
        self.result, self.error = result, error
        self.event.set()


class Tool:
    def __init__(self, name, category, description, schema, handler, paths=None, needs=None):
        self.name, self.category, self.description = name, category, description
        self.schema, self.handler = schema, handler
        self.paths = paths or (lambda args: [])
        self.needs = needs or (lambda args: {category})


def S(props=None, required=()):
    return {"type": "object", "properties": props or {}, "required": list(required), "additionalProperties": False}


NUM = {"type": "number"}
INT = {"type": "integer"}
STR = {"type": "string"}
BOOL = {"type": "boolean"}


class Context:
    """Everything a tool handler needs from the running editor."""

    def __init__(self, app):
        self.app = app

    @property
    def window(self):
        return self.app.window

    @property
    def service(self):
        server = getattr(self.app, "agent_server", None)
        if server is not None:
            return server.service
        if not hasattr(self, "_service"):
            from classes.agent.service import EditingService
            self._service = EditingService(self.app, "mcp", "gui")
        return self._service

    def command(self, method, params=None):
        from classes.agent.protocol import CommandError
        try:
            return self.service.execute(method, params or {})
        except CommandError as ex:
            raise ToolError("%s: %s" % (getattr(ex, "code", "error"), ex))

    @property
    def fps(self):
        fps = self.app.project.get("fps")
        return float(fps["num"]) / float(fps["den"])

    def audio_panel(self):
        window = self.window
        existed = getattr(window, "dockAudioTools", None) is not None
        dock = window._ensure_audio_dock()
        if not existed:
            # Built only so the agent can use its functions: nothing has placed it in a workspace, so left alone
            # it floats over whatever page is open (e.g. on top of the photo editor's panels).
            try:
                from qt_api import Qt
                if window.dockWidgetArea(dock) == Qt.NoDockWidgetArea and not dock.isFloating():
                    dock.hide()
            except Exception:
                dock.hide()
        return dock.widget()

    def thumbnail_editor(self):
        window = self.window
        if window.thumbnail_editor is None:
            previous = getattr(window, "ui_mode", "video")
            window.set_ui_mode("thumbnail")
            window.set_ui_mode(previous)
        return window.thumbnail_editor

    @property
    def activity(self):
        from classes.agent_activity import get_activity
        return get_activity(self.app)


@contextlib.contextmanager
def on_page(ctx, args):
    """The photo editor with the page the agent asked for (1-based `page`) showing. When nobody is following the
    agent, the page the user was on is put back afterwards."""
    editor = ctx.thumbnail_editor()
    page = args.get("page")
    previous, count = editor.current, len(editor.pages)
    if page is not None:
        number = int(page) - 1
        if not 0 <= number < count:
            raise ToolError("page must be between 1 and %d" % count)
        if number != editor.current:
            editor.goto_page(number)
    try:
        yield editor
    finally:
        if page is not None and not ctx.activity.follow and editor.current != previous \
                and len(editor.pages) == count and previous < count:
            editor.snapshot_page()
            editor.goto_page(previous)


# ---------------------------------------------------------------- observe
def project_info(ctx, args):
    reply = ctx.command("project.get")
    info = dict(reply.get("data") or reply)
    info["revision"] = reply.get("revision")
    info["ui_mode"] = getattr(ctx.window, "ui_mode", "video")
    from classes import brand_guide
    if brand_guide.project_guide(ctx.app) or brand_guide.template_guides():
        info["brand_guide"] = "The user wrote a design / brand guide. Read it with openshot_brand_guide before editing and follow it."
    try:
        info["playhead_seconds"] = round(max(0, ctx.window.preview_thread.current_frame - 1) / ctx.fps, 3)
    except Exception:    # pylint: disable=broad-except
        pass
    return info


def list_media(ctx, args):
    rows = []
    for f in ctx.app.project.get("files") or []:
        rows.append({k: f.get(k) for k in ("id", "name", "path", "media_type", "duration", "width", "height", "fps",
                                           "has_audio", "has_video") if k in f})
    return {"files": rows}


def list_timeline(ctx, args):
    project = ctx.app.project
    from classes.query import Track
    labels = {t.data["number"]: t.data.get("label", "") for t in Track.filter()}
    numbers = sorted(labels)
    clips = []
    for c in project.get("clips") or []:
        pos, length = float(c["position"]), float(c["end"]) - float(c["start"])
        if args.get("layer") is not None and c["layer"] != args["layer"]:
            continue
        if args.get("start") is not None and pos + length < args["start"]:
            continue
        if args.get("end") is not None and pos > args["end"]:
            continue
        kind = "caption" if c.get("caption") else "text" if c.get("direct_text") else "media"
        row = {"id": c["id"], "kind": kind, "layer": c["layer"], "track": labels.get(c["layer"]) or "Track %d" % (numbers.index(c["layer"]) + 1),
               "position": round(pos, 3), "length": round(length, 3), "source_start": round(float(c["start"]), 3),
               "title": c.get("title"), "file_id": c.get("file_id"),
               "has_audio": bool((c.get("reader") or {}).get("has_audio")),
               "effects": [e.get("class_name") or e.get("type") for e in c.get("effects", [])]}
        if kind != "media":
            row["text"] = (c.get("direct_text") or {}).get("text")
        clips.append(row)
    clips.sort(key=lambda r: (r["position"], r["layer"]))
    limit = int(args.get("limit") or 200)
    return {"tracks": [{"layer": n, "label": labels[n], "index": i + 1} for i, n in enumerate(numbers)],
            "clips": clips[:limit], "clip_count": len(clips), "truncated": len(clips) > limit,
            "transitions": len([e for e in project.get("effects") or []])}


def get_frame(ctx, args):
    seconds = max(0.0, float(args.get("time", 0)))
    width = max(160, min(1280, int(args.get("max_width") or 640)))
    with tempfile.TemporaryDirectory(prefix="openshot-mcp-") as folder:
        frame = int(round(seconds * ctx.fps)) + 1
        paths = ctx.window.grab_timeline_frames([frame], folder)
        if not paths:
            raise ToolError("Could not render that frame.")
        from qt_api import QtCore, QtGui
        image = QtGui.QImage(paths[0])
        if image.width() > width:
            image = image.scaledToWidth(width, QtCore.Qt.SmoothTransformation)
        buffer = QtCore.QBuffer()
        buffer.open(QtCore.QIODevice.WriteOnly)
        image.save(buffer, "PNG")
        return Image(bytes(buffer.data()), "Timeline frame at %.2f s (%dx%d)" % (seconds, image.width(), image.height()))


def list_commands(ctx, args):
    from classes.agent import validation
    try:
        validation.arguments("x", {})
    except Exception:    # pylint: disable=broad-except
        pass
    out = {}
    for method, actions in sorted(validation.arguments._commands.items()):
        out[method] = {"category": permissions.classify_method(method),
                       "params": [{"name": a.dest, "required": bool(a.required)} for a in actions]}
    return out


def list_templates(ctx, args):
    from windows import video_templates as vt
    from windows.thumbnail_editor import TEXT_PRESETS, TemplateStore, builtin_canvas_templates
    store = TemplateStore()
    return {
        "video_templates": [{"id": t["id"], "name": t["name"], "clips": len(t["slots"]), "seconds": vt.template_length(t),
                             "about": t["about"]} for t in vt.VIDEO_TEMPLATES]
        + [{"id": e["id"], "name": e["name"], "saved_by_user": True, "seconds": e["length"]} for e in store.entries("video")],
        "thumbnail_templates": [{"id": t["id"], "name": t["name"]} for t in builtin_canvas_templates()]
        + [{"id": e["id"], "name": e["name"], "saved_by_user": True} for e in store.entries("canvas")],
        "text_styles": [{"id": p["id"], "name": p["name"]} for p in TEXT_PRESETS]
        + [{"id": e["id"], "name": e["name"], "saved_by_user": True} for e in store.entries("text")],
    }


def set_playhead(ctx, args):
    frame = int(round(float(args["time"]) * ctx.fps)) + 1
    ctx.window.preview_thread.player.Seek(frame)
    return {"playhead_seconds": float(args["time"])}


# ---------------------------------------------------------------- edit
def _passthrough(method, mapping):
    """A tool that forwards its arguments to one editor command; `mapping` renames tool args to command params."""
    def handler(ctx, args):
        params = {mapping.get(k, k): v for k, v in args.items()}
        return ctx.command(method, params)
    return handler


def apply_video_template(ctx, args):
    from classes.query import File
    from windows import video_templates as vt
    window = ctx.window
    files = [File.get(id=i) for i in args.get("file_ids", [])]
    files = [f for f in files if f]
    tid = args["template_id"]
    template = next((t for t in vt.VIDEO_TEMPLATES if t["id"] == tid), None)
    position = args.get("position")
    if template is not None:
        count = vt.apply_video_template(window, template, files, args.get("title", ""), position)
    else:
        entry = vt.TemplateStore().get("video", tid)
        if entry is None:
            raise ToolError("Unknown template_id; see openshot_list_templates.")
        count = vt.apply_user_template(window, entry, files, position)
    from windows import placeholders
    return {"items_created": count, "empty_slots": placeholders.count()}


def fill_template_slots(ctx, args):
    from classes.query import File
    from windows import placeholders
    files = [f for f in (File.get(id=i) for i in args.get("file_ids", [])) if f]
    if not files:
        raise ToolError("Give file_ids of media already in the project (see openshot_list_media).")
    return {"filled": placeholders.fill(ctx.window, files), "empty_slots_left": placeholders.count()}


def save_timeline_template(ctx, args):
    from windows import video_templates as vt
    entry = vt.save_timeline_template(ctx.window, args["name"], args.get("clip_ids") or None)
    if entry is None:
        raise ToolError("There are no clips to save.")
    return {"template_id": vt.TemplateStore().add("video", entry), "items": len(entry["items"])}


# ---------------------------------------------------------------- audio (background jobs)
def _audio_job(ctx, args, start):
    """Run one Audio-tab action; returns a Deferred that finishes with the panel's status message."""
    panel = ctx.audio_panel()
    panel.refresh_sources()
    if args.get("clip_ids"):
        panel.use_clips(args["clip_ids"])
    elif args.get("layer") is not None:
        if not panel.use_layer(args["layer"]):
            raise ToolError("No clip with audio on that layer.")
    else:
        raise ToolError("Say which audio to use: clip_ids, or a layer number.")
    deferred = Deferred()
    before = len(panel._jobs)
    panel.on_complete = lambda message, error: deferred.finish({"message": message}, error)
    start(panel)
    if len(panel._jobs) == before:    # nothing was started (nothing to do, or an input was missing)
        panel.on_complete = None
        raise ToolError(panel.status.text() or "Nothing to do.")
    return deferred


def create_captions(ctx, args):
    def start(panel):
        panel.language_combo.setCurrentIndex(max(0, panel.language_combo.findData(args.get("language", "auto"))))
        if args.get("style_id"):
            index = panel.style_combo.findData(args["style_id"])
            if index < 0:
                raise ToolError("Unknown style_id; see openshot_list_templates (text_styles).")
            panel.style_combo.setCurrentIndex(index)
        panel.words_spin.setValue(int(args.get("words_per_line", 5)))
        panel.replace_check.setChecked(bool(args.get("replace_existing", True)))
        panel.create_captions()
    return _audio_job(ctx, args, start)


def audio_cleanup(ctx, args):
    from classes import audio_tools
    kinds = {"noise": (audio_tools.NOISE_FILTER, "Remove noise"), "voice": (audio_tools.VOICE_FILTER, "Clean up voice"),
             "loudness": (audio_tools.LOUDNESS_FILTER, "Match loudness")}
    if args["kind"] not in kinds:
        raise ToolError("kind must be noise, voice or loudness")

    def start(panel):
        panel.mute_check.setChecked(bool(args.get("mute_original", True)))
        panel.clean_audio(*kinds[args["kind"]])
    return _audio_job(ctx, args, start)


def cut_silences(ctx, args):
    def start(panel):
        panel.silence_db.setValue(int(args.get("threshold_db", -35)))
        panel.silence_len.setValue(float(args.get("min_seconds", 0.4)))
        panel.cut_silences()
    return _audio_job(ctx, args, start)


def beat_sync(ctx, args):
    def start(panel):
        panel.beats_spin.setValue(int(args.get("beats_per_cut", 2)))
        if args.get("action") == "cut":
            from classes.query import Clip
            targets = args.get("target_clip_ids") or []
            if not targets:
                raise ToolError("action=cut needs target_clip_ids (the video clips to re-time).")
            panel.window.selected_items = [{"id": c, "type": "clip"} for c in targets]
            panel.cut_to_beat()
        else:
            panel.add_beat_markers()
    return _audio_job(ctx, args, start)


def duck_music(ctx, args):
    def start(panel):
        panel.refresh_sources()
        index = -1
        from classes.query import Clip
        for i in range(panel.music_combo.count()):
            ids = panel.music_combo.itemData(i)[1]
            if any((Clip.get(id=c) or object).data.get("layer") == args["music_layer"] for c in ids if Clip.get(id=c)):
                index = i
        if index < 0:
            raise ToolError("No audio clip on music_layer.")
        panel.music_combo.setCurrentIndex(index)
        panel.duck_spin.setValue(int(args.get("level_percent", 25)))
        panel.duck_music()
    return _audio_job(ctx, args, start)


# ---------------------------------------------------------------- thumbnail editor
def thumbnail_get(ctx, args):
    editor = ctx.thumbnail_editor()
    editor.snapshot_page()
    pages = []
    for page in editor.pages:
        pages.append({"background": page["bg"], "items": [
            dict({k: v for k, v in item.items() if k in ("kind", "name", "x", "y", "w", "h", "rot", "opacity", "text", "key", "color", "size")},
                 index=number)
            for number, item in enumerate(page["items"])]})
    return {"width": editor.width_px, "height": editor.height_px, "current_page": editor.current + 1,
            "page_count": len(pages), "pages": pages,
            "open_set": editor.set_index + 1, "open_set_name": editor.set_names()[editor.set_index], "set_count": len(editor.sets),
            "note": "page numbers start at 1 and belong to the open page set; pass page to the other thumbnail tools "
                    "(openshot_thumbnail_sets opens another set)"}


def thumbnail_set_canvas(ctx, args):
    with on_page(ctx, args) as editor:
        editor.set_canvas_size(int(args["width"]), int(args["height"]))
    return {"width": int(args["width"]), "height": int(args["height"])}


def thumbnail_apply_template(ctx, args):
    with on_page(ctx, args) as editor:
        editor.apply_canvas_template(args["template_id"])
        editor.snapshot_page()
        number = editor.current
        page = editor.pages[number]
        items = [dict({k: v for k, v in item.items() if k in ("kind", "name", "x", "y", "w", "h", "rot", "opacity", "text", "key", "color", "size")},
                      index=index) for index, item in enumerate(page["items"])]
    # Only the page the template went on: the whole design gets long with many pages (openshot_thumbnail_get has it all).
    return {"page": number + 1, "page_count": len(editor.pages), "open_set": editor.set_index + 1,
            "background": page["bg"], "items": items}


def thumbnail_add(ctx, args):
    with on_page(ctx, args) as editor:
        return _thumbnail_add(editor, args)


def _thumbnail_add(editor, args):
    kind = args["kind"]
    if kind == "text":
        if args.get("style_id"):
            editor.add_text_style(args["style_id"])
        else:
            editor.add_text(args.get("text", "Your text"), int(args.get("size", 72)))
        item = editor.single_item()
        if args.get("text"):
            item.set_text(args["text"])
            item.refit()
    elif kind == "shape":
        editor.add_shape(int(args.get("radius", 0)), bool(args.get("ellipse", False)), bool(args.get("arrow", False)))
        item = editor.single_item()
    elif kind == "photo":
        key = editor.store.add_path(args["path"])
        if not key:
            raise ToolError("That picture could not be opened.")
        editor.use_image(key)
        item = editor.single_item()
    else:
        raise ToolError("kind must be text, shape or photo")
    _place(item, args)
    editor._after_change(item, True)
    return {"added": item.name, "index": editor.scene.content_items().index(item)}


def _place(item, args):
    from qt_api import QtGui
    if "x" in args or "y" in args:
        item.setPos(float(args.get("x", item.pos().x())), float(args.get("y", item.pos().y())))
    if "width" in args or "height" in args:
        item.set_size(float(args.get("width", item.w)), float(args.get("height", item.h)))
    if "rotation" in args:
        item.setRotation(float(args["rotation"]))
    if "opacity" in args:
        item.setOpacity(float(args["opacity"]))
    if args.get("color") and hasattr(item, "color"):
        item.color = QtGui.QColor(args["color"])
        if hasattr(item, "_cache"):
            item._cache = None
        item.update()


def thumbnail_update(ctx, args):
    with on_page(ctx, args) as editor:
        return _thumbnail_update(editor, args)


def _thumbnail_update(editor, args):
    items = editor.scene.content_items()
    index = int(args["index"])
    if not 0 <= index < len(items):
        raise ToolError("index out of range (0..%d); see openshot_thumbnail_get" % (len(items) - 1))
    item = items[index]
    if args.get("delete"):
        editor.scene.removeItem(item)
        editor._refresh_layers()
        editor._changed(True)
        return {"deleted": True}
    if args.get("text") is not None and hasattr(item, "set_text"):
        item.set_text(args["text"])
        item.refit()
    _place(item, args)
    editor._after_change(item, True)
    return {"updated": item.name}


def _template_kind(args):
    kind = args.get("kind") or "canvas"
    if kind not in ("canvas", "text", "video"):
        raise ToolError("kind must be canvas, text or video")
    return kind


def install_templates(ctx, args):
    """Load saved templates / text styles from a .json file into the running editor, so nothing has to be restarted.
    The file is a list of canvas templates, or an object with "canvas", "text" and "video" lists (the same layout as
    the editor's own thumbnail_templates.json). Entries with the same name are replaced unless replace=false."""
    path = args["path"]
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise ToolError("Could not read %s: %s" % (path, exc))
    if isinstance(data, list):
        data = {"canvas": data}
    if not isinstance(data, dict):
        raise ToolError("The file must hold a list of templates or an object with canvas / text / video lists.")
    replace = args.get("replace", True)
    editor = ctx.thumbnail_editor()
    store = editor.templates
    added, replaced = {}, {}
    for kind in ("canvas", "text", "video"):
        for entry in data.get(kind) or []:
            if not isinstance(entry, dict) or not str(entry.get("name", "")).strip():
                raise ToolError("Every %s template needs a name." % kind)
            if kind == "canvas" and not all(key in entry for key in ("w", "h", "page")):
                raise ToolError("Canvas template '%s' needs w, h and page." % entry["name"])
            entry = {key: value for key, value in entry.items() if key != "id"}
            old = [e for e in store.entries(kind) if e.get("name") == entry["name"]]
            if old and not replace:
                continue
            for e in old:
                store.delete(kind, e["id"])
            if old:
                replaced[kind] = replaced.get(kind, 0) + 1
            store.add(kind, entry)
            added[kind] = added.get(kind, 0) + 1
    editor.refresh_templates()
    editor.refresh_text_gallery()
    return {"installed": added, "replaced": replaced}


def save_template(ctx, args):
    """Save a page of the photo editor as a reusable template (photos are emptied into slots)."""
    name = str(args.get("name", "")).strip()
    if not name:
        raise ToolError("name is required")
    with on_page(ctx, args) as editor:
        editor.snapshot_page()
        tid = editor.save_canvas_template_as(name, replace=args.get("replace", True))
    return {"saved": name, "template_id": tid}


def delete_templates(ctx, args):
    """Delete saved templates by template_id or by name_prefix (built-in ones cannot be deleted)."""
    kind = _template_kind(args)
    editor = ctx.thumbnail_editor()
    store = editor.templates
    ids = []
    if args.get("template_id"):
        ids = [args["template_id"]]
    elif args.get("name_prefix"):
        ids = [e["id"] for e in store.entries(kind) if e.get("name", "").startswith(args["name_prefix"])]
    else:
        raise ToolError("give template_id or name_prefix")
    removed = [tid for tid in ids if store.get(kind, tid) is not None]
    for tid in removed:
        store.delete(kind, tid)
    editor.refresh_templates()
    editor.refresh_text_gallery()
    return {"deleted": len(removed)}


def thumbnail_export(ctx, args):
    from windows.thumbnail_editor import render_scene
    with on_page(ctx, args) as editor:
        editor.snapshot_page()
        return _thumbnail_export(editor, args, render_scene)


def _thumbnail_export(editor, args, render_scene):
    path = args["path"]
    if not path.lower().endswith((".png", ".jpg", ".jpeg")):
        raise ToolError("path must end in .png or .jpg")
    if os.path.exists(path) and not args.get("overwrite"):
        raise ToolError("That file exists; pass overwrite=true to replace it.")
    render_scene(editor.scene).save(path, quality=95)
    return {"saved": path}


def thumbnail_preview(ctx, args):
    with on_page(ctx, args) as editor:
        return _thumbnail_preview(editor, args)


def _thumbnail_preview(editor, args):
    from qt_api import QtCore
    from windows.thumbnail_editor import render_scene
    editor.snapshot_page()
    width = max(200, min(1000, int(args.get("max_width") or 540)))
    image = render_scene(editor.scene, width / float(editor.width_px))
    buffer = QtCore.QBuffer()
    buffer.open(QtCore.QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    return Image(bytes(buffer.data()), "Thumbnail page %d" % (editor.current + 1))


def thumbnail_page(ctx, args):
    action = args["action"]
    with on_page(ctx, args) as editor:
        if action == "add":
            editor.add_page()
        elif action == "duplicate":
            editor.duplicate_page()
        elif action == "delete":
            if len(editor.pages) == 1:
                raise ToolError("A design needs at least one page.")
            editor.delete_page()
        elif action == "background":
            if not args.get("color"):
                raise ToolError("color is required, e.g. #101820")
            editor.scene.set_background(args["color"])
            editor._changed(True)
        else:
            raise ToolError("action must be add, duplicate, delete or background")
        editor.snapshot_page()
        return {"pages": len(editor.pages), "current_page": editor.current + 1}


def _set_summary(editor):
    """The page sets of the photo editor (1-based numbers) and which one is open."""
    editor.snapshot_page()
    sets = [{"set": number + 1, "name": name, "pages": len(editor.set_pages(number)), "open": number == editor.set_index}
            for number, name in enumerate(editor.set_names())]
    return {"sets": sets, "open_set": editor.set_index + 1, "open_set_name": editor.set_names()[editor.set_index]}


def _set_number(editor, args, required=True):
    value = args.get("set")
    if value is None:
        if required:
            raise ToolError("set is required (a set number from action=list)")
        return editor.set_index
    number = int(value) - 1
    if not 0 <= number < len(editor.sets):
        raise ToolError("set must be between 1 and %d" % len(editor.sets))
    return number


def thumbnail_sets(ctx, args):
    """List, open, add, duplicate, rename or delete the photo editor's page sets. The page tools always work on
    the open set, so open (or add) a set first and then edit its pages."""
    editor = ctx.thumbnail_editor()
    action = args.get("action") or "list"
    name = (args.get("name") or "").strip() or None
    if action == "list":
        return _set_summary(editor)
    if action == "switch":
        editor.switch_set(_set_number(editor, args))
    elif action == "add":
        editor.add_set(duplicate=False, name=name)
    elif action == "duplicate":
        editor.switch_set(_set_number(editor, args, required=False))
        editor.add_set(duplicate=True, name=name)
    elif action == "rename":
        if not name:
            raise ToolError("name is required to rename a set")
        editor.rename_set(_set_number(editor, args, required=False), name)
    elif action == "delete":
        if len(editor.sets) < 2:
            raise ToolError("A design needs at least one page set.")
        editor.delete_set(_set_number(editor, args))
    else:
        raise ToolError("action must be list, switch, add, duplicate, rename or delete")
    editor._refresh_set_tabs()
    return _set_summary(editor)


def ui_state(ctx, args):
    window = ctx.window
    editor = window.thumbnail_editor
    state = {"mode": getattr(window, "ui_mode", "video"), "follow_agent": ctx.activity.follow}
    if editor is not None:
        editor.snapshot_page()
        state["thumbnail"] = {"open": True, "current_page": editor.current + 1, "pages": [
            {"page": i + 1, "items": len(p["items"]), "background": p["bg"]} for i, p in enumerate(editor.pages)]}
        state["thumbnail"].update(_set_summary(editor))
    else:
        state["thumbnail"] = {"open": False}
    return state


def ui_switch(ctx, args):
    window = ctx.window
    mode = args.get("mode")
    if mode not in (None, "video", "thumbnail"):
        raise ToolError("mode must be video or thumbnail")
    if mode == "thumbnail" or (mode is None and args.get("page") is not None):
        ctx.thumbnail_editor()
        if getattr(window, "ui_mode", "video") != "thumbnail":
            window.set_ui_mode("thumbnail")
        if args.get("page") is not None:
            editor = window.thumbnail_editor
            number = int(args["page"]) - 1
            if not 0 <= number < len(editor.pages):
                raise ToolError("page must be between 1 and %d" % len(editor.pages))
            editor.goto_page(number)
    elif mode == "video" and getattr(window, "ui_mode", "video") != "video":
        window.set_ui_mode("video")
    return ui_state(ctx, {})


def agent_history(ctx, args):
    return {"steps": ctx.activity.as_list()}


def agent_undo(ctx, args):
    activity = ctx.activity
    agent_id = args["_agent_id"]
    try:
        if args.get("all"):
            count = activity.undo_all(agent_id)
        elif args.get("to_step") is not None:
            count = activity.revert_from(int(args["to_step"]), agent_id)
        else:
            count = activity.undo_last(agent_id, int(args.get("steps") or 1))
    except ValueError as ex:
        raise ToolError(str(ex))
    return {"undone": count, "remaining": len(activity.active_steps())}


def brand_guide_get(ctx, args):
    from classes import brand_guide
    return brand_guide.for_agent(ctx.app, args.get("scope") or "all")


# ---------------------------------------------------------------- slots: read the design, swap only the media
def _kf_value(clip, key):
    """A clip property as (first value, animated?) from its keyframes."""
    prop = clip.get(key)
    if isinstance(prop, dict):
        points = prop.get("Points") or []
        if points:
            return points[0].get("co", {}).get("Y"), len(points) > 1
        return None, False
    return prop, False


def _bounds(x, y, w, h, rotation):
    """Box that holds a w x h item turned by `rotation` degrees around its centre."""
    import math
    angle = math.radians(rotation or 0)
    bw = abs(w * math.cos(angle)) + abs(h * math.sin(angle))
    bh = abs(w * math.sin(angle)) + abs(h * math.cos(angle))
    cx, cy = x + w / 2.0, y + h / 2.0
    return {"left": round(cx - bw / 2, 1), "top": round(cy - bh / 2, 1), "right": round(cx + bw / 2, 1),
            "bottom": round(cy + bh / 2, 1)}


def _picture_facts(editor, key, frame_w, frame_h, zoom):
    """What the frame shows of its picture: the picture's size, how much is cropped, whether it is stretched up."""
    pixmap = editor.store.pixmap(key) if key else None
    if pixmap is None:
        return {}
    pw, ph = pixmap.width(), pixmap.height()
    scale = max(frame_w / float(pw), frame_h / float(ph)) * zoom
    shown = min(1.0, frame_w / (pw * scale)) * min(1.0, frame_h / (ph * scale))
    return {"picture_size": [pw, ph], "picture_aspect": round(pw / float(ph), 3),
            "cropped_percent": round((1 - shown) * 100, 1), "enlarged": scale > 1.0}


def _photo_slot(editor, index, data):
    key = data.get("key")
    row = {"index": index, "name": data.get("name"), "x": round(data["x"], 1), "y": round(data["y"], 1),
           "width": round(data["w"], 1), "height": round(data["h"], 1), "rotation": round(data.get("rot", 0), 2),
           "center": [round(data["x"] + data["w"] / 2.0, 1), round(data["y"] + data["h"] / 2.0, 1)],
           "bounds": _bounds(data["x"], data["y"], data["w"], data["h"], data.get("rot", 0)),
           "aspect": round(data["w"] / float(data["h"]), 3) if data["h"] else None,
           "opacity": data.get("opacity", 1.0), "visible": data.get("visible", True),
           "corner_radius": data.get("radius", 0), "template_frame": bool(data.get("slot")),
           "empty": not key, "picture": key if key and not key.startswith("frame:") else (editor.store.label(key) if key else None),
           "zoom": round(data.get("zoom", 1.0), 3), "focus_x": round(data.get("fx", 0.5), 3),
           "focus_y": round(data.get("fy", 0.5), 3)}
    row.update(_picture_facts(editor, key, data["w"], data["h"], data.get("zoom", 1.0)))
    return row


def _text_box(index, data):
    keys = ("family", "size", "bold", "italic", "align", "color", "outline_color", "outline_width", "box", "box_color",
            "shadow", "curve")
    row = {"index": index, "text": data.get("text", ""), "x": round(data["x"], 1), "y": round(data["y"], 1),
           "width": round(data["w"], 1), "height": round(data["h"], 1), "rotation": round(data.get("rot", 0), 2),
           "bounds": _bounds(data["x"], data["y"], data["w"], data["h"], data.get("rot", 0)),
           "opacity": data.get("opacity", 1.0), "visible": data.get("visible", True)}
    row["style"] = {k: data[k] for k in keys if k in data}
    return row


def _thumbnail_pages(ctx, args):
    editor = ctx.thumbnail_editor()
    editor.snapshot_page()
    if args.get("page") is not None:
        number = int(args["page"])
        if not 1 <= number <= len(editor.pages):
            raise ToolError("page must be between 1 and %d" % len(editor.pages))
        return editor, [(number, editor.pages[number - 1])]
    return editor, list(enumerate(editor.pages, 1))


def _clip_geometry(clip):
    row = {}
    for key, label in (("location_x", "x_offset"), ("location_y", "y_offset"), ("scale_x", "scale_x"), ("scale_y", "scale_y"),
                       ("rotation", "rotation"), ("alpha", "opacity"), ("volume", "volume")):
        value, animated = _kf_value(clip, key)
        if value is not None:
            row[label] = round(value, 4) if isinstance(value, float) else value
            if animated:
                row.setdefault("animated", []).append(label)
    names = {0: "crop to fill", 1: "fit", 2: "stretch", 3: "none"}
    row["scale_mode"] = names.get(clip.get("scale"), clip.get("scale"))
    row["gravity"] = clip.get("gravity")
    return row


def _video_slots(ctx, args):
    project = ctx.app.project
    width, height = project.get("width"), project.get("height")
    rows = []
    for c in project.get("clips") or []:
        if c.get("direct_text") or c.get("caption"):
            continue
        if args.get("layer") is not None and c["layer"] != args["layer"]:
            continue
        reader = c.get("reader") or {}
        pos, length = float(c["position"]), float(c["end"]) - float(c["start"])
        row = {"clip_id": c["id"], "layer": c["layer"], "position": round(pos, 3), "length": round(length, 3),
               "source_start": round(float(c["start"]), 3), "title": c.get("title"), "file_id": c.get("file_id"),
               "media_type": reader.get("media_type"), "media_size": [reader.get("width"), reader.get("height")],
               "media_seconds": reader.get("duration"), "has_audio": bool(reader.get("has_audio")),
               "empty_placeholder": bool(c.get("placeholder")), "effects": [e.get("class_name") or e.get("type") for e in c.get("effects", [])]}
        row.update(_clip_geometry(c))
        rows.append(row)
    rows.sort(key=lambda r: (r["position"], r["layer"]))
    return {"project_size": [width, height], "clips": rows[:int(args.get("limit") or 200)], "clip_count": len(rows)}


def list_slots(ctx, args):
    scope = args.get("scope") or "all"
    if scope not in ("all", "thumbnail", "video"):
        raise ToolError("scope must be all, thumbnail or video")
    out = {"note": "Swap pictures with openshot_swap_photo (thumbnail) and videos or pictures on the timeline with "
                   "openshot_swap_clip_media; both keep the position, size, rotation, crop mode, motion and effects."}
    if scope in ("all", "thumbnail"):
        editor, pages = _thumbnail_pages(ctx, args)
        out["thumbnail"] = {"canvas": [editor.width_px, editor.height_px], "pages": [
            {"page": number, "background": page["bg"],
             "photos": [_photo_slot(editor, i, d) for i, d in enumerate(page["items"]) if d.get("kind") == "image"],
             "text_boxes": [_text_box(i, d) for i, d in enumerate(page["items"]) if d.get("kind") == "text"],
             "other_items": [{"index": i, "kind": d.get("kind"), "name": d.get("name")}
                             for i, d in enumerate(page["items"]) if d.get("kind") not in ("image", "text")]}
            for number, page in pages]}
    if scope in ("all", "video"):
        out["video"] = _video_slots(ctx, args)
    return out


def get_texts(ctx, args):
    """Every piece of text in the design, read without changing anything."""
    scope = args.get("scope") or "all"
    if scope not in ("all", "thumbnail", "video"):
        raise ToolError("scope must be all, thumbnail or video")
    out = {}
    if scope in ("all", "thumbnail"):
        _editor, pages = _thumbnail_pages(ctx, args)
        out["thumbnail"] = [{"page": number, "texts": [_text_box(i, d) for i, d in enumerate(page["items"])
                                                         if d.get("kind") == "text"]} for number, page in pages]
    if scope in ("all", "video"):
        rows = []
        for c in ctx.app.project.get("clips") or []:
            direct = c.get("direct_text")
            if not (direct or c.get("caption")):
                continue
            if args.get("layer") is not None and c["layer"] != args["layer"]:
                continue
            style = {k: v for k, v in (direct or {}).items() if k != "text" and isinstance(v, (str, int, float, bool))}
            rows.append({"clip_id": c["id"], "kind": "caption" if c.get("caption") else "text", "layer": c["layer"],
                         "position": round(float(c["position"]), 3), "length": round(float(c["end"]) - float(c["start"]), 3),
                         "text": (direct or {}).get("text") if direct else c.get("caption"), "style": style})
        rows.sort(key=lambda r: (r["position"], r["layer"]))
        out["video"] = rows[:int(args.get("limit") or 300)]
    return out


def swap_photo(ctx, args):
    with on_page(ctx, args) as editor:
        return _swap_photo(editor, args)


def _swap_photo(editor, args):
    """Put another picture in a photo frame. Only the picture changes: the frame keeps its position, size, rotation,
    corners, opacity and layer, and nothing else on the page is touched."""
    from windows.thumbnail_editor import ImageItem, MAX_PHOTO_ZOOM
    items = editor.scene.content_items()
    index = int(args["index"])
    if not 0 <= index < len(items):
        raise ToolError("index out of range (0..%d); see openshot_list_slots" % (len(items) - 1))
    item = items[index]
    if not isinstance(item, ImageItem):
        raise ToolError("Item %d is not a photo frame." % index)
    path = args.get("path")
    if args.get("clear"):
        key = None
    else:
        if not path:
            raise ToolError("path (a picture in the allowed folders) is required, or clear=true to empty the frame.")
        key = editor.store.add_path(path)
        if not key:
            raise ToolError("That picture could not be opened.")
        editor._add_library(key)
    frame = (item.pos().x(), item.pos().y(), item.w, item.h, item.rotation())
    item.key = key
    if args.get("keep_framing") and key is not None:
        pass
    else:
        item.zoom, item.focus_x, item.focus_y = 1.0, 0.5, 0.5
    if args.get("zoom") is not None:
        item.zoom = min(MAX_PHOTO_ZOOM, max(1.0, float(args["zoom"])))
    if args.get("focus_x") is not None:
        item.focus_x = min(1.0, max(0.0, float(args["focus_x"])))
    if args.get("focus_y") is not None:
        item.focus_y = min(1.0, max(0.0, float(args["focus_y"])))
    item.update()
    editor._retitle(item)
    editor._after_change(item, True)
    assert frame == (item.pos().x(), item.pos().y(), item.w, item.h, item.rotation())    # the frame did not move
    result = {"swapped": item.name, "index": index, "frame": {"x": round(frame[0], 1), "y": round(frame[1], 1),
                                                              "width": round(frame[2], 1), "height": round(frame[3], 1),
                                                              "rotation": round(frame[4], 2)}}
    result.update(_picture_facts(editor, key, item.w, item.h, item.zoom))
    if result.get("enlarged"):
        result["warning"] = "The picture is smaller than the frame and is enlarged; it may look soft."
    return result


def _find_file(ctx, args):
    from classes.query import File
    if args.get("file_id"):
        found = File.get(id=args["file_id"])
        if not found:
            raise ToolError("Unknown file_id; see openshot_list_media.")
        return found
    if args.get("path"):
        data = ctx.command("file.import", {"path": args["path"]})
        data = data.get("data") if isinstance(data, dict) and "data" in data and "id" not in data else data
        found = File.get(id=(data or {}).get("id"))
        if not found:
            raise ToolError("That file could not be imported.")
        return found
    raise ToolError("Give file_id (from openshot_list_media) or path (a file in the allowed folders).")


def swap_clip_media(ctx, args):
    return _swap_clip(ctx, args)


def _swap_clip(ctx, args):
    """Replace the media in a timeline clip. The clip keeps its place, track, length, crop mode, size, position, motion
    keyframes, fades and effects; only what it plays changes."""
    from classes.query import Clip
    clip = Clip.get(id=args["clip_id"])
    if not clip:
        raise ToolError("Unknown clip_id; see openshot_list_timeline.")
    data = clip.data
    if data.get("direct_text") or data.get("caption"):
        raise ToolError("That clip is text. Use openshot_get_texts to read it; text is not media.")
    file = _find_file(ctx, args)
    media = file.data
    if media.get("type") == "QtTextReader":
        raise ToolError("That file is a text clip, not media.")
    fps = ctx.fps
    snap = lambda t: round(t * fps) / fps
    old_length = float(data["end"]) - float(data["start"])
    still = media.get("media_type") == "image"
    start = snap(max(0.0, float(args.get("source_start") or 0.0))) if not still else 0.0
    duration = float(media.get("duration") or 0.0)
    length = old_length
    note = None
    if not still:
        available = max(duration - start, 1.0 / fps)
        if available < old_length - 1e-6:
            length = snap(available)
            note = "The new video is shorter (%.2f s) than the slot (%.2f s), so the clip is now shorter." % (available, old_length)
    updates = get_app_updates(ctx)
    previous = updates.transaction_id
    if previous is None:
        import uuid
        updates.transaction_id = str(uuid.uuid4())
    try:
        import copy
        data["file_id"] = file.id
        data["reader"] = copy.deepcopy(media)
        data["title"] = media.get("name") or os.path.basename(str(media.get("path", "")))
        data["start"] = start
        data["end"] = start + length
        default_length = ctx.app.get_settings().get("default-image-length") or 10.0
        data["duration"] = max(float(default_length), data["end"]) if still else duration
        clip.save()
    finally:
        updates.transaction_id = previous
    ctx.window.timeline.update()
    result = {"clip_id": clip.id, "file_id": file.id, "title": data["title"], "position": data["position"],
              "layer": data["layer"], "length": round(length, 3), "kept": "position, track, size, crop mode, motion, fades and effects"}
    if note:
        result["warning"] = note
    return result


def get_app_updates(ctx):
    return ctx.app.updates


def swap_media(ctx, args):
    """Many swaps in one call (one undo step per call): photos on thumbnail pages and clips on the timeline."""
    results = []
    updates = get_app_updates(ctx)
    previous = updates.transaction_id
    import uuid
    updates.transaction_id = previous or str(uuid.uuid4())
    try:
        for entry in args.get("swaps") or []:
            try:
                if entry.get("clip_id"):
                    results.append(dict(_swap_clip(ctx, entry), ok=True))
                else:
                    with on_page(ctx, entry) as editor:
                        results.append(dict(_swap_photo(editor, entry), ok=True))
            except (ToolError, AssertionError) as ex:
                results.append({"ok": False, "error": str(ex), "request": {k: v for k, v in entry.items() if k != "path"}})
    finally:
        updates.transaction_id = previous
    return {"results": results, "done": len([r for r in results if r["ok"]]), "failed": len([r for r in results if not r["ok"]])}


def swap_paths(args):
    found = [args["path"]] if args.get("path") else []
    for entry in args.get("swaps") or []:
        if isinstance(entry, dict) and entry.get("path"):
            found.append(entry["path"])
    return found


def swap_needs(args):
    needs = {"swap"}
    entries = [args] + [e for e in (args.get("swaps") or []) if isinstance(e, dict)]
    if any(e.get("clip_id") and e.get("path") for e in entries):
        needs.add("import")    # a file that is not in the project yet is imported first
    return needs


# ---------------------------------------------------------------- raw command
def raw_command(ctx, args):
    return ctx.command(args["method"], args.get("params") or {})


def raw_needs(args):
    return {"raw"} | permissions.command_needs(args.get("method", ""), args.get("params"))


def raw_paths(args):
    return permissions.command_paths(args.get("method", ""), args.get("params"))


def build_tools():
    t = []
    add = lambda *a, **k: t.append(Tool(*a, **k))
    add("openshot_project_info", "observe", "Project size, frame rate, track layers, counts, playhead and editor mode.", S(), project_info)
    add("openshot_list_media", "observe", "The media files in the project (id, name, type, duration, size, audio).", S(), list_media)
    add("openshot_list_timeline", "observe", "Tracks and clips on the timeline with positions in seconds, kind (media/text/caption), effects. Filter by layer or time.",
        S({"layer": INT, "start": NUM, "end": NUM, "limit": INT}), list_timeline)
    add("openshot_get_frame", "observe", "Render the timeline at a time (seconds) and return it as a picture so you can see the edit.",
        S({"time": NUM, "max_width": INT}), get_frame)
    add("openshot_list_templates", "observe", "Video templates, thumbnail templates and text/caption styles you can use.", S(), list_templates)
    add("openshot_list_commands", "observe", "Every editor command and its parameters (for openshot_command).", S(), list_commands)
    add("openshot_set_playhead", "observe", "Move the playhead to a time in seconds.", S({"time": NUM}, ["time"]), set_playhead)

    add("openshot_add_clip", "edit", "Put a project media file on a track. layer is a track number from openshot_project_info.",
        S({"file_id": STR, "layer": INT, "position": NUM, "start": NUM, "end": NUM, "volume": NUM}, ["file_id", "layer"]),
        _passthrough("clip.add", {}))
    add("openshot_update_clip", "edit", "Change clip properties: values is an object like {\"position\": 5, \"alpha\": {\"Points\": [...]}} (see openshot_command clip.properties).",
        S({"id": STR, "values": {"type": "object"}}, ["id", "values"]), _passthrough("clip.set", {}),
        paths=lambda a: permissions.command_paths("clip.set", a))    # a clip's source file path must stay in the allowed folders
    add("openshot_remove_clip", "edit", "Remove a clip from the timeline.", S({"id": STR}, ["id"]), _passthrough("clip.remove", {}))
    add("openshot_split_clip", "edit", "Cut a clip in two at a time (seconds on the timeline).", S({"id": STR, "at": NUM}, ["id", "at"]), _passthrough("clip.split", {}))
    add("openshot_add_text", "edit", "Add an editable text clip. layer is a track number; place may be top, center, bottom, lower-third...",
        S({"text": STR, "layer": INT, "position": NUM, "duration": NUM, "place": STR, "font_family": STR, "font_size": NUM,
           "color": STR, "background": STR, "stroke": STR, "stroke_width": NUM, "alignment": STR}, ["text", "layer"]),
        _passthrough("text.add", {}))
    add("openshot_add_effect", "edit", "Attach an effect to a clip (type from openshot_command effect.types).", S({"clip_id": STR, "type": STR}, ["clip_id", "type"]),
        _passthrough("effect.add", {}))
    add("openshot_undo", "edit", "Undo the last change.", S(), lambda ctx, a: ctx.command("history.undo"))
    add("openshot_redo", "edit", "Redo the last undone change.", S(), lambda ctx, a: ctx.command("history.redo"))
    add("openshot_apply_video_template", "edit", "Lay out a video template (cut, motion, editable titles). file_ids fill the slots in order; "
        "slots without media become numbered placeholders (see openshot_fill_template_slots). See openshot_list_templates.",
        S({"template_id": STR, "file_ids": {"type": "array", "items": STR}, "title": STR, "position": NUM}, ["template_id"]),
        apply_video_template)
    add("openshot_fill_template_slots", "edit", "Pour project media into the empty template placeholders on the timeline, first to last.",
        S({"file_ids": {"type": "array", "items": STR}}, ["file_ids"]), fill_template_slots)
    add("openshot_save_timeline_template", "edit", "Save the timeline (or just the given clips) as a reusable video template.",
        S({"name": STR, "clip_ids": {"type": "array", "items": STR}}, ["name"]), save_timeline_template)

    add("openshot_import_media", "import", "Import a video, picture or audio file from the allowed folders into the project.",
        S({"path": STR}, ["path"]), _passthrough("file.import", {}), paths=lambda a: [a.get("path", "")])

    src = {"clip_ids": {"type": "array", "items": STR, "description": "Clips whose audio to use"},
           "layer": {"type": "integer", "description": "Or: every audio clip on this track"}}
    add("openshot_create_captions", "audio", "Auto-caption the speech in the chosen audio. Captions become editable text clips on a Captions track. Takes a while; use style_id from openshot_list_templates.",
        S(dict(src, language=STR, style_id=STR, words_per_line=INT, replace_existing=BOOL)), create_captions)
    add("openshot_audio_cleanup", "audio", "Make a cleaned copy of the audio: kind = noise, voice or loudness.",
        S(dict(src, kind=STR, mute_original=BOOL), ["kind"]), audio_cleanup)
    add("openshot_cut_silences", "audio", "Remove silent parts from the chosen audio clips.", S(dict(src, threshold_db=INT, min_seconds=NUM)), cut_silences)
    add("openshot_beat_sync", "audio", "Detect the beat of the chosen music: action = markers (add beat markers) or cut (re-time target_clip_ids on the beat).",
        S(dict(src, action=STR, target_clip_ids={"type": "array", "items": STR}, beats_per_cut=INT)), beat_sync)
    add("openshot_duck_music", "audio", "Lower the music track while the voice (the chosen audio) is speaking.",
        S(dict(src, music_layer=INT, level_percent=INT), ["music_layer"]), duck_music)

    add("openshot_ui_state", "observe", "Which parts of the editor are open: the mode showing (video or thumbnail), the photo editor's pages and "
        "whether the user is following you.", S(), ui_state)
    add("openshot_ui_switch", "observe", "Move the editor to the video timeline or to a page of the photo editor so the user can see it (pages start at 1). "
        "You do not need to switch to edit a page: the thumbnail tools take a page argument.", S({"mode": STR, "page": INT}), ui_switch)
    add("openshot_brand_guide", "observe", "The design / brand guide the user wrote for this project and its template: what the video or pictures should look like. "
        "Read it before you edit and follow it. scope: all, project or template.", S({"scope": STR}), brand_guide_get)
    add("openshot_agent_history", "observe", "What AI agents changed, in order, with step numbers (see openshot_agent_undo).", S(), agent_history)
    add("openshot_agent_undo", "observe", "Take back your own recent changes: steps=N (default 1), to_step=<id> (undo that step and everything after it) or all=true. "
        "It only undoes AI changes, and refuses if someone else changed things after.",
        S({"steps": INT, "to_step": INT, "all": BOOL}), agent_undo)
    add("openshot_thumbnail_page", "thumbnail", "Add, duplicate or delete a page of the photo editor, or set a page background colour.",
        S({"action": STR, "page": INT, "color": STR}, ["action"]), thumbnail_page)
    add("openshot_thumbnail_sets", "thumbnail", "Page sets of the photo editor (like separate carousels in one project, each exported to its "
        "own folder): action = list (default), switch (open set N), add (new empty set, opened), duplicate (copy set N or the open "
        "one, opened), rename (set N or the open one) or delete (set N). Sets are numbered from 1. The page tools always work on the "
        "open set, so open a set before editing its pages.",
        S({"action": STR, "set": INT, "name": STR}), thumbnail_sets,
        needs=lambda a: {"observe"} if (a.get("action") or "list") == "list" else {"thumbnail"})
    add("openshot_list_slots", "observe", "Where every picture sits, without changing anything: thumbnail photo frames (position, size, rotation, "
        "bounds, corner radius, picture, zoom/focus, crop and enlargement) and video/picture clips on the timeline (track, time, length, size, "
        "position, rotation, opacity, crop mode). scope: all, thumbnail or video; page and layer narrow it.",
        S({"scope": STR, "page": INT, "layer": INT, "limit": INT}), list_slots)
    add("openshot_get_texts", "observe", "Read all the text without editing it: thumbnail text boxes (text, position, size, style) and video text "
        "and caption clips (text, time, track). scope: all, thumbnail or video.", S({"scope": STR, "page": INT, "layer": INT, "limit": INT}), get_texts)
    add("openshot_swap_photo", "swap", "Put another picture in a photo frame of the thumbnail editor. The frame, the text and everything else on "
        "the page stay exactly as designed; only the picture changes (reset to fill the frame, or keep_framing / zoom / focus_x / focus_y 0..1 to "
        "frame it). index from openshot_list_slots. clear=true empties the frame.",
        S({"index": INT, "path": STR, "page": INT, "keep_framing": BOOL, "zoom": NUM, "focus_x": NUM, "focus_y": NUM, "clear": BOOL}, ["index"]),
        swap_photo, paths=swap_paths, needs=swap_needs)
    add("openshot_swap_clip_media", "swap", "Replace the video or picture in a timeline clip. The clip keeps its place, track, length, size, "
        "position, crop mode, motion, fades and effects; only the media changes. Give file_id (project media) or path (imported first). "
        "source_start = seconds into the new video to begin from.",
        S({"clip_id": STR, "file_id": STR, "path": STR, "source_start": NUM}, ["clip_id"]), swap_clip_media, paths=swap_paths, needs=swap_needs)
    add("openshot_swap_media", "swap", "Do many swaps in one call, for mass production: swaps is a list of {page, index, path} for photo frames "
        "or {clip_id, file_id|path} for timeline clips. One bad entry does not stop the rest.",
        S({"swaps": {"type": "array", "items": {"type": "object"}}}, ["swaps"]), swap_media, paths=swap_paths, needs=swap_needs)
    add("openshot_thumbnail_get", "observe", "The current thumbnail design: canvas size, pages and items with numbers for updating.", S(), thumbnail_get)
    add("openshot_thumbnail_preview", "observe", "The current thumbnail page as a picture.", S({"max_width": INT, "page": INT}), thumbnail_preview)
    add("openshot_thumbnail_set_canvas", "thumbnail", "Set the thumbnail canvas size in pixels (e.g. 1080x1920 for TikTok).",
        S({"width": INT, "height": INT, "page": INT}, ["width", "height"]), thumbnail_set_canvas)
    add("openshot_thumbnail_apply_template", "thumbnail", "Apply a thumbnail template to the current page.", S({"template_id": STR, "page": INT}, ["template_id"]), thumbnail_apply_template)
    add("openshot_thumbnail_add", "thumbnail", "Add text, a shape or a photo to the thumbnail page. photo needs a path in the allowed folders.",
        S({"kind": STR, "text": STR, "style_id": STR, "size": INT, "path": STR, "x": NUM, "y": NUM, "width": NUM, "height": NUM,
           "rotation": NUM, "opacity": NUM, "color": STR, "radius": INT, "ellipse": BOOL, "arrow": BOOL, "page": INT}, ["kind"]),
        thumbnail_add, paths=lambda a: [a["path"]] if a.get("path") else [])
    add("openshot_install_templates", "thumbnail", "Install saved templates and text styles into the running editor from a .json file "
        "(a list of canvas templates, or {canvas, text, video} lists in the editor's own template format). Same-name entries are replaced "
        "unless replace=false. No restart needed.", S({"path": STR, "replace": BOOL}, ["path"]), install_templates,
        paths=lambda a: [a.get("path", "")])
    add("openshot_thumbnail_save_template", "thumbnail", "Save a page of the photo editor as a template (photos become empty slots).",
        S({"name": STR, "page": INT, "replace": BOOL}, ["name"]), save_template)
    add("openshot_delete_templates", "thumbnail", "Delete saved templates: kind = canvas, text or video; give template_id or name_prefix.",
        S({"kind": STR, "template_id": STR, "name_prefix": STR}), delete_templates)
    add("openshot_thumbnail_update", "thumbnail", "Change or delete an item (index from openshot_thumbnail_get).",
        S({"index": INT, "text": STR, "x": NUM, "y": NUM, "width": NUM, "height": NUM, "rotation": NUM, "opacity": NUM,
           "color": STR, "delete": BOOL, "page": INT}, ["index"]), thumbnail_update)

    add("openshot_export_video", "export", "Export the project to a video file (output in an allowed folder). Use wait=true to wait for it to finish.",
        S({"output": STR, "preset": STR, "profile": STR, "quality": STR, "start_frame": INT, "end_frame": INT, "wait": BOOL}, ["output"]),
        _passthrough("export.start", {}), paths=lambda a: [a.get("output", "")])
    add("openshot_save_project", "export", "Save the project as an .osp file in an allowed folder.",
        S({"path": STR, "overwrite": BOOL}, ["path"]), _passthrough("project.save", {}), paths=lambda a: [a.get("path", "")])
    add("openshot_thumbnail_export", "export", "Save the current thumbnail page as a .png or .jpg in an allowed folder.",
        S({"path": STR, "overwrite": BOOL, "page": INT}, ["path"]), thumbnail_export, paths=lambda a: [a.get("path", "")])

    add("openshot_command", "raw", "Run any editor command by name (see openshot_list_commands). Each command still needs its own permission.",
        S({"method": STR, "params": {"type": "object"}}, ["method"]), raw_command, paths=raw_paths, needs=raw_needs)
    return {tool.name: tool for tool in t}
