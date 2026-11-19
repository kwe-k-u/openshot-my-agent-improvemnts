"""
 @file
 @brief Library panel tidy-up: search field on its own row, short filter chips ("All"), and a drawn star for
        Favourites (the ★ glyph is missing from the UI font and showed as an empty box).
"""

from qt_api import Qt, QSize, QtCore, QtWidgets

from classes.app import get_app
from classes.logger import log
from themes.cosmic.tokens import t
from . import icons

icons.PATHS.setdefault("star", ["fill:M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"])


class FlowLayout(QtWidgets.QLayout):
    """Lays widgets out left to right and wraps onto the next line when the row is full."""

    def __init__(self, parent=None, spacing=4):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QtCore.QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, apply=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _place(self, rect, apply):
        x, y, line = rect.x(), rect.y(), 0
        for item in self._items:
            if item.widget() is not None and item.widget().isHidden():
                continue
            hint = item.sizeHint()
            if x + hint.width() > rect.right() + 1 and line > 0:
                x, y, line = rect.x(), y + line + self._spacing, 0
            if apply:
                item.setGeometry(QtCore.QRect(QtCore.QPoint(x, y), hint))
            x += hint.width() + self._spacing
            line = max(line, hint.height())
        return y + line - rect.y()


def _wrap_chips(window, toolbar_name, layout_name):
    """Show a panel's filter chips in rows that wrap, instead of a toolbar that hides the last ones behind >>."""
    toolbar = getattr(window, toolbar_name, None)
    layout = getattr(window, layout_name, None)
    if toolbar is None or layout is None:
        return
    chips = [a for a in toolbar.actions() if a.text() and a.isCheckable()]
    if not chips:
        return
    row = QtWidgets.QWidget()
    row.setObjectName("shellChipRow")
    flow = FlowLayout(row, spacing=4)
    for action in chips:
        button = QtWidgets.QToolButton(row)
        button.setObjectName("shellChip")
        button.setDefaultAction(action)
        button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        button.setCursor(Qt.PointingHandCursor)
        flow.addWidget(button)
    row.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Minimum)
    layout.insertWidget(max(0, layout.indexOf(toolbar)), row)
    toolbar.hide()
    setattr(window, toolbar_name + "Chips", row)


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
        # Media has six filters (All, Video, Audio, Images, Text, Captions): let them wrap
        _wrap_chips(window, "filesToolbar", "tabFiles")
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
