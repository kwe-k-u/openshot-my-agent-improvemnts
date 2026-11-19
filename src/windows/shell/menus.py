"""
 @file
 @brief Menu layout: File, Edit, Clip, Timeline, View, AI, Help.

 Edit gains Cut / Copy / Paste / Delete / Select All (they already existed as keyboard shortcuts),
 Clip and Timeline gather the clip and timeline commands, and the AI items move out of File.
"""

from qt_api import QAction, QMenu

from classes.app import get_app
from classes.logger import log


def _shortcut_label(window, name):
    try:
        keys = window.getShortcutByName(name)
    except Exception:    # pylint: disable=broad-except
        keys = None
    if isinstance(keys, (list, tuple)):
        keys = next((k for k in keys if k and not k.isEmpty()), None)
    if keys is None:
        return ""
    return keys.toString() if hasattr(keys, "toString") else str(keys)


def _method_action(window, parent, text, method, tip=""):
    """Menu entry that calls a window method that is already bound to a keyboard shortcut. The key is shown in the
    menu but not registered again (that would make the shortcut ambiguous)."""
    label = _shortcut_label(window, method)
    action = QAction(text + ("\t" + label if label else ""), parent)
    action.setObjectName("shellMenu_" + method)
    if tip:
        action.setToolTip(tip)

    def run(checked=False):
        target = getattr(window, method, None)
        if callable(target):
            try:
                target()
            except TypeError:
                target(True)
    action.triggered.connect(run)
    return action


def _tidy(menu):
    """Remove leading, trailing and doubled separators."""
    previous_separator = True
    actions = menu.actions()
    for action in actions:
        if action.isSeparator():
            if previous_separator:
                menu.removeAction(action)
                continue
            previous_separator = True
        elif action.isVisible():
            previous_separator = False
    actions = menu.actions()
    while actions and actions[-1].isSeparator():
        menu.removeAction(actions[-1])
        actions = menu.actions()


def _move(window, names, source, target):
    moved = []
    for name in names:
        action = getattr(window, name, None)
        if action is None:
            continue
        if source is not None:
            source.removeAction(action)
        target.addAction(action)
        moved.append(action)
    return moved


def _add(menu, window, names):
    for name in names:
        if name is None:
            menu.addSeparator()
            continue
        action = getattr(window, name, None)
        if action is not None:
            menu.addAction(action)


def build(window, shell):
    _ = get_app()._tr
    menubar = window.menuBar()
    try:
        # ---------------- Edit
        edit = getattr(window, "menuEdit", None) or window.menu_Edit
        anchor = getattr(window, "actionPreferences", None)
        entries = [
            None,
            _method_action(window, edit, _("Cut"), "cutAll"),
            _method_action(window, edit, _("Copy"), "copyAll"),
            _method_action(window, edit, _("Paste"), "pasteAll"),
            None,
            _method_action(window, edit, _("Delete"), "deleteItem"),
            _method_action(window, edit, _("Select All"), "selectAll"),
            _method_action(window, edit, _("Deselect"), "selectNone"),
            None,
        ]
        find = QAction(_("Find Action...") + "\tCtrl+Shift+P", edit)
        find.setObjectName("actionFindAction")
        find.triggered.connect(lambda checked=False: shell.show_palette())
        entries.append(find)
        entries.append(None)
        for entry in entries:
            if entry is None:
                sep = QAction(edit)
                sep.setSeparator(True)
                entry = sep
            if anchor is not None:
                edit.insertAction(anchor, entry)
            else:
                edit.addAction(entry)
        _tidy(edit)

        # ---------------- Clip
        clip = QMenu(_("&Clip"), menubar)
        clip.setObjectName("menuClip")
        clip.addAction(_method_action(window, clip, _("Split at Playhead"), "sliceSelectedKeepBothSides"))
        clip.addAction(_method_action(window, clip, _("Split, Keep Left"), "sliceSelectedKeepLeftSide"))
        clip.addAction(_method_action(window, clip, _("Split, Keep Right"), "sliceSelectedKeepRightSide"))
        clip.addSeparator()
        _add(clip, window, ["actionDuplicate", "actionProperties"])
        add_effect = QAction(_("Add Effect..."), clip)
        add_effect.triggered.connect(lambda checked=False: shell.open_library("effects"))
        clip.addAction(add_effect)
        add_mask = QAction(_("Add Mask..."), clip)
        add_mask.setToolTip(_("Open the Mask section of the inspector for the selected clip"))
        add_mask.triggered.connect(lambda checked=False: shell.focus_inspector("mask"))
        clip.addAction(add_mask)
        colour = QAction(_("Colour..."), clip)
        colour.triggered.connect(lambda checked=False: shell.focus_inspector("colour"))
        clip.addAction(colour)
        clip.addSeparator()
        clip.addAction(_method_action(window, clip, _("Insert Keyframe"), "actionInsertKeyframe"))
        clip.addAction(_method_action(window, clip, _("Ripple Delete"), "actionRippleDelete"))
        clip.addAction(_method_action(window, clip, _("Delete"), "deleteItem"))
        _tidy(clip)

        # ---------------- Timeline (absorbs the Title menu)
        timeline = QMenu(_("&Timeline"), menubar)
        timeline.setObjectName("menuTimeline")
        _add(timeline, window, ["actionAddTrack", None, "actionText", "actionTitle", "actionAnimatedTitle", None,
                                "actionAddMarker", "actionPreviousMarker", "actionNextMarker", None,
                                "actionSnappingTool", "actionAutoKeyframes", "actionRazorTool", "actionTimingTool", None,
                                "actionFitToClips", "actionTimelineZoomIn", "actionTimelineZoomOut",
                                "actionCenterOnPlayhead", None, "actionRemoveAllGaps", "actionSaveFrame"])
        _tidy(timeline)
        title_menu = getattr(window, "menuTitle", None)
        if title_menu is not None:
            title_menu.menuAction().setVisible(False)

        # ---------------- AI
        ai = QMenu(_("&AI"), menubar)
        ai.setObjectName("menuAI")
        _move(window, ["actionGenerate"], None, ai)
        ai.addSeparator()
        _move(window, ["actionAIChanges", "actionAIAgents", "actionTasks"], window.menuFile, ai)
        status = getattr(window, "studio_status", None)
        if status is not None:
            follow = QAction(_("Follow Agent"), ai)
            follow.setCheckable(True)
            follow.toggled.connect(status.follow.setChecked)
            status.follow.toggled.connect(follow.setChecked)
            ai.addAction(follow)
        ai.addSeparator()
        _move(window, ["actionBrandGuide", "actionAutoOptimize"], window.menuFile, ai)
        _tidy(ai)
        _tidy(window.menuFile)

        # ---------------- View: workspaces first; the older fixed views are replaced by them
        view = window.menuView
        first = view.actions()[0] if view.actions() else None
        workspaces = QMenu(_("Workspaces"), view)
        for key, action in shell.topbar.workspace_actions.items():
            workspaces.addAction(action)
        reset = QAction(_("Reset Layout"), view)
        reset.triggered.connect(lambda checked=False: shell.set_workspace(shell.workspaces.current or "edit", force=True))
        palette = QAction(_("Command Palette...") + "\tCtrl+Shift+P", view)
        palette.triggered.connect(lambda checked=False: shell.show_palette())
        if first is not None:
            view.insertMenu(first, workspaces)
            view.insertAction(first, reset)
            view.insertAction(first, palette)
            view.insertSeparator(first)
        else:
            view.addMenu(workspaces)
            view.addAction(reset)
            view.addAction(palette)
        for name in ("actionSimple_View", "actionColor_Grade_View", "actionAudio_Recording_View"):
            action = getattr(window, name, None)
            if action is not None:
                action.setVisible(False)
        _tidy(view)

        # ---------------- order: File, Edit, Clip, Timeline, View, AI, Help
        help_action = window.menuHelp.menuAction() if hasattr(window, "menuHelp") else None
        view_action = view.menuAction()
        menubar.insertMenu(view_action, clip)
        menubar.insertMenu(view_action, timeline)
        if help_action is not None:
            menubar.insertMenu(help_action, ai)
        else:
            menubar.addMenu(ai)
        window.menuClip, window.menuTimeline, window.menuAI = clip, timeline, ai
    except Exception:    # pylint: disable=broad-except
        log.error("Menu reorganisation failed", exc_info=True)
