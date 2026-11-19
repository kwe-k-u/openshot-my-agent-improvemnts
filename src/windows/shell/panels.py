"""
 @file
 @brief Library panel tidy-up: search field on its own row, short filter chips ("All"), and a drawn star for
        Favourites (the ★ glyph is missing from the UI font and showed as an empty box).
"""

from qt_api import Qt, QSize

from classes.app import get_app
from classes.logger import log
from themes.cosmic.tokens import t
from . import icons

icons.PATHS.setdefault("star", ["fill:M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"])


def tidy(window):
    _ = get_app()._tr
    try:
        for name, text in (("actionFilesShowAll", _("All")), ("actionFilesShowImage", _("Images")),
                           ("actionEffectsShowAll", _("All")), ("actionTransitionsShowAll", _("All"))):
            action = getattr(window, name, None)
            if action is not None:
                action.setText(text)
        placeholders = {"filesFilter": _("Search media"), "effectsFilter": _("Search effects"),
                        "transitionsFilter": _("Search transitions")}
        for toolbar_name, filter_name, layout_name in (("filesToolbar", "filesFilter", "tabFiles"),
                                                       ("effectsToolbar", "effectsFilter", "tabEffects"),
                                                       ("transitionsToolbar", "transitionsFilter", "tabTransitions")):
            toolbar = getattr(window, toolbar_name, None)
            field = getattr(window, filter_name, None)
            layout = getattr(window, layout_name, None)
            if toolbar is None or field is None or layout is None:
                continue
            index = layout.indexOf(toolbar)
            layout.insertWidget(max(0, index), field)
            field.setPlaceholderText(placeholders[filter_name])
            field.setMinimumHeight(30)
            field.show()
        star = icons.icon("star", t("playhead"), t("playhead"), size=12)
        for toolbar_name in ("effectsToolbar", "transitionsToolbar"):
            toolbar = getattr(window, toolbar_name, None)
            if toolbar is None:
                continue
            for action in toolbar.actions():
                text = action.text()
                if "Favour" in text or "Favor" in text:
                    action.setText(_("Favourites"))
                    action.setIcon(star)
            toolbar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            toolbar.setIconSize(QSize(12, 12))
        # Effect and transition names wrap onto two lines instead of being cut off
        for name in ("effectsListView", "transitionsListView"):
            view = getattr(window, name, None)
            if view is not None:
                view.setUniformItemSizes(False)
                view.setWordWrap(True)
                view.setTextElideMode(Qt.ElideNone)
                view.setIconSize(QSize(88, 56))
                view.setGridSize(QSize(98, 108))
                view.setSpacing(2)
    except Exception:    # pylint: disable=broad-except
        log.error("Library panel tidy-up failed", exc_info=True)
