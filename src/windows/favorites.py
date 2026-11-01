"""
 @file
 @brief Favourites and recently used effects and transitions

 The Effects and Transitions panels get two toggle buttons, Recent and Favourites, that limit the list to what
 was used lately or starred. Right-click an item to star it. The lists are remembered between sessions.
"""

import json
import os

from classes import info
from classes.logger import log

KINDS = ("effects", "transitions")
RECENT_LIMIT = 16
SCOPES = ("all", "recent", "favorites")

# effects are keyed by their class name (column 4), transitions by their file path (column 3)
KEY_COLUMN = {"effects": 4, "transitions": 3}

data = {kind: {"favorites": [], "recent": []} for kind in KINDS}
scope = {kind: "all" for kind in KINDS}


def _path():
    return os.environ.get("OPENSHOT_FAVORITES") or os.path.join(info.USER_PATH, "favorites.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as handle:
            saved = json.load(handle)
        for kind in KINDS:
            for which in ("favorites", "recent"):
                values = saved.get(kind, {}).get(which, [])
                data[kind][which] = [str(v) for v in values if isinstance(v, str)]
    except (OSError, ValueError, AttributeError):
        pass


def save():
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path(), "w", encoding="utf-8") as handle:
            json.dump(data, handle)
    except OSError:
        log.warning("Could not save favourites", exc_info=True)


def normalize(kind, key):
    key = str(key)
    return os.path.normcase(os.path.normpath(key)) if kind == "transitions" else key


def is_favorite(kind, key):
    return normalize(kind, key) in data[kind]["favorites"]


def toggle_favorite(kind, key):
    key = normalize(kind, key)
    favorites = data[kind]["favorites"]
    if key in favorites:
        favorites.remove(key)
    else:
        favorites.append(key)
    save()


def touch(kind, key):
    """Remember that an effect or transition was just used."""
    key = normalize(kind, key)
    recent = data[kind]["recent"]
    if key in recent:
        recent.remove(key)
    recent.insert(0, key)
    del recent[RECENT_LIMIT:]
    save()
    if scope[kind] == "recent":
        _refresh(kind)


def accepts(kind, model, row, parent):
    """Does this row of the effects or transitions model pass the Recent / Favourites toggle?"""
    mode = scope[kind]
    if mode == "all":
        return True
    value = model.data(model.index(row, KEY_COLUMN[kind], parent))
    if value is None:
        return False
    return normalize(kind, value) in data[kind]["favorites" if mode == "favorites" else "recent"]


def key_for_index(kind, index):
    """The effect class name or transition path for an index of any view or proxy of the model."""
    if index is None or not index.isValid():
        return None
    model = index.model()
    while hasattr(model, "mapToSource"):
        index = model.mapToSource(index)
        if not index.isValid():
            return None
        model = index.model()
    value = index.sibling(index.row(), KEY_COLUMN[kind]).data()
    return str(value) if value else None


def _refresh(kind):
    from classes.app import get_app
    window = get_app().window
    signal = window.refreshEffectsSignal if kind == "effects" else window.refreshTransitionsSignal
    signal.emit()


def set_scope(kind, mode):
    scope[kind] = mode if mode in SCOPES else "all"
    _refresh(kind)


def add_toolbar_buttons(window, toolbar, kind):
    """Add the Recent and Favourites toggles to a panel's toolbar."""
    from qt_api import QAction, QActionGroup
    from classes.app import get_app
    _ = get_app()._tr
    actions = {}
    group = QActionGroup(window)
    group.setExclusive(False)
    for mode, text, tip in (("recent", "Recent", "Only what you used lately"),
                            ("favorites", "★ Favourites", "Only your starred items. Right-click an item to star it")):
        action = QAction(_(text), window)
        action.setCheckable(True)
        action.setToolTip(_(tip))
        group.addAction(action)
        toolbar.addAction(action)
        actions[mode] = action

    def changed(mode, checked):
        if checked:
            for other, act in actions.items():
                if other != mode and act.isChecked():
                    act.blockSignals(True)
                    act.setChecked(False)
                    act.blockSignals(False)
            set_scope(kind, mode)
        elif not any(a.isChecked() for a in actions.values()):
            set_scope(kind, "all")

    for mode, action in actions.items():
        action.toggled.connect(lambda checked, m=mode: changed(m, checked))
    return actions


def add_menu_action(menu, view, kind, event):
    """Put 'Add to favourites' / 'Remove from favourites' on a right-click menu for the item under the pointer."""
    pos = event.pos() if hasattr(event, "pos") else None
    index = view.indexAt(pos) if pos is not None else view.currentIndex()
    if not index.isValid():
        index = view.currentIndex()
    key = key_for_index(kind, index)
    if key is None:
        return
    starred = is_favorite(kind, key)
    action = menu.addAction("Remove from favourites" if starred else "★ Add to favourites")

    def flip():
        toggle_favorite(kind, key)
        if scope[kind] == "favorites":
            _refresh(kind)
    action.triggered.connect(flip)


load()
