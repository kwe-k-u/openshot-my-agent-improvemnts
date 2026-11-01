"""
 @file
 @brief What AI agents did, and how to take it back; and what they are doing right now (for "Follow agent")

 Every tool call that changes the project or the photo editor becomes a Step holding the state from just before it:
 the whole photo-editor design, and how long the video project's own undo list was. Reverting to a step restores
 those, so it works the same for the user's "Undo all AI changes" and for an agent's own undo tool. Anything done
 by hand after the step is undone with it, which the Changes window says before it asks.
"""

import itertools
import json
import time

from qt_api import QObject, pyqtSignal

from classes.logger import log

TRACKED = {"edit", "import", "audio", "thumbnail", "project", "raw"}
NOT_STEPS = {"openshot_undo", "openshot_redo", "openshot_agent_undo"}
MAX_STEPS = 300
_ids = itertools.count(1)


def where_for(name, args):
    """('video' | 'thumbnail', page number or None): the part of the editor a tool call works in."""
    if name.startswith("openshot_thumbnail"):
        page = args.get("page")
        return "thumbnail", int(page) if isinstance(page, (int, float)) else None
    if name == "openshot_ui_switch":
        mode = args.get("mode") or "video"
        return mode, args.get("page")
    return "video", None


def describe(name, args):
    label = name.replace("openshot_", "").replace("_", " ")
    bits = []
    for key in ("kind", "text", "template_id", "action", "layer", "index", "page", "path", "output", "file_id"):
        if args.get(key) not in (None, ""):
            value = str(args[key])
            bits.append("%s %s" % (key, value if len(value) < 28 else value[:25] + "..."))
    return label[:1].upper() + label[1:] + (" (" + ", ".join(bits[:3]) + ")" if bits else "")


class Step:
    def __init__(self, agent, tool, args):
        self.id = next(_ids)
        self.time = time.time()
        self.agent_id, self.agent = agent.get("id", ""), agent.get("name", "Agent")
        self.tool = tool.name
        self.summary = describe(tool.name, args)
        self.mode, self.page = where_for(tool.name, args)
        self.thumb_before = None       # (design json, page index)
        self.video_before = None       # length of the project's undo list
        self.reverted = False

    @property
    def where(self):
        if self.mode == "thumbnail":
            return "Photo editor" + (" - page %d" % self.page if self.page else "")
        return "Video timeline"


class AgentActivity(QObject):
    changed = pyqtSignal()             # the step list changed
    working = pyqtSignal(dict)         # an agent is doing something: {agent, summary, where, time}

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.steps = []
        self.follow = False
        self.last = None               # the latest {agent, summary, where, time}

    # ---- the editor's current state
    def _editor(self):
        return getattr(self.app.window, "thumbnail_editor", None)

    def _video_len(self):
        return len(self.app.updates.actionHistory)

    def tracked(self, tool):
        return tool.category in TRACKED and tool.name not in NOT_STEPS

    # ---- recording
    def begin(self, ctx, agent, tool, args):
        info = {"agent": agent.get("name", "Agent"), "summary": describe(tool.name, args), "time": time.time(),
                "mode": where_for(tool.name, args)[0], "page": where_for(tool.name, args)[1]}
        info["where"] = "Photo editor" if info["mode"] == "thumbnail" else "Video timeline"
        self.last = info
        self.working.emit(info)
        if not self.tracked(tool):
            return None
        step = Step(agent, tool, args)
        if tool.name.startswith("openshot_thumbnail") or tool.category == "thumbnail":
            ctx.thumbnail_editor()    # make sure there is a design to snapshot
        editor = self._editor()
        if editor is not None:
            step.thumb_before = (editor._state_key(), editor.current)
        step.video_before = self._video_len()
        return step

    def focus(self, ctx, tool, args):
        """With Follow agent on, take the user to the part of the editor the agent is about to work in."""
        if not self.follow:
            return
        mode, page = where_for(tool.name, args)
        window = self.app.window
        try:
            if mode == "thumbnail":
                editor = ctx.thumbnail_editor()
                if getattr(window, "ui_mode", "video") != "thumbnail":
                    window.set_ui_mode("thumbnail")
                if page and 0 < page <= len(editor.pages):
                    editor.goto_page(page - 1)
            elif getattr(window, "ui_mode", "video") != "video":
                window.set_ui_mode("video")
        except Exception:    # pylint: disable=broad-except
            log.warning("Follow agent could not move the view", exc_info=True)

    def end(self, step, deferred=False):
        if step is None:
            return
        editor = self._editor()
        changed = deferred
        if editor is not None and step.thumb_before is not None:
            after = editor._state_key()
            if after != step.thumb_before[0]:
                changed = True
                step.page = step.page or editor.current + 1
                if step.mode == "video":
                    step.mode = "thumbnail"
            else:
                step.thumb_before = None
        else:
            step.thumb_before = None
        if self._video_len() != step.video_before:
            changed = True
        else:
            step.video_before = None if not deferred else step.video_before
        if not changed:
            return
        self.steps.append(step)
        del self.steps[:-MAX_STEPS]
        self.changed.emit()

    def reset(self):
        self.steps = []
        self.changed.emit()

    # ---- taking changes back
    def active_steps(self):
        return [s for s in self.steps if not s.reverted]

    def revert_from(self, step_id, agent_id=None):
        """Undo this step and every later one. Returns how many steps were taken back."""
        index = next((i for i, s in enumerate(self.steps) if s.id == step_id), None)
        if index is None:
            raise ValueError("No such step")
        chosen = [s for s in self.steps[index:] if not s.reverted]
        if not chosen:
            return 0
        if agent_id is not None and any(s.agent_id != agent_id for s in chosen):
            raise ValueError("Someone else (another agent) changed things after that step, so it cannot be undone from here. "
                             "Ask the user to use the AI Changes window.")
        thumb = next((s for s in chosen if s.thumb_before is not None), None)
        video = next((s for s in chosen if s.video_before is not None), None)
        if thumb is not None:
            editor = self._editor()
            if editor is not None:
                key, page = thumb.thumb_before
                editor._restore(key, page)
                editor.commit()
        if video is not None:
            self._undo_video_to(video.video_before)
        for s in chosen:
            s.reverted = True
        self.changed.emit()
        return len(chosen)

    def _undo_video_to(self, length):
        updates = self.app.updates
        guard = 0
        while len(updates.actionHistory) > length and guard < 500:
            before = len(updates.actionHistory)
            updates.undo()
            guard += 1
            if len(updates.actionHistory) >= before:
                log.warning("Agent undo stopped: the project undo list did not shrink")
                break

    def undo_last(self, agent_id=None, count=1):
        live = self.active_steps()
        if not live:
            return 0
        count = max(1, min(int(count), len(live)))
        return self.revert_from(live[-count].id, agent_id)

    def undo_all(self, agent_id=None):
        live = self.active_steps()
        if not live:
            return 0
        return self.revert_from(live[0].id, agent_id)

    def as_list(self):
        return [{"id": s.id, "agent": s.agent, "action": s.summary, "where": s.where,
                 "time": time.strftime("%H:%M:%S", time.localtime(s.time)), "undone": s.reverted} for s in self.steps]


_activity = None


def get_activity(app=None):
    global _activity
    if _activity is None:
        from classes.app import get_app
        _activity = AgentActivity(app or get_app())
    return _activity
