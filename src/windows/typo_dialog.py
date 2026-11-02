"""
 @file
 @brief Ask before fixing typos: every suggested fix is listed, and only the ticked ones are applied
"""

from qt_api import QtCore, QtWidgets

from classes import spellcheck
from classes.app import get_app

Qt = QtCore.Qt


class TypoDialog(QtWidgets.QDialog):
    """`entries` is a list of (label, text, fixes). Shows each possible fix with a tick and a choice of replacement."""

    def __init__(self, parent, entries):
        super().__init__(parent)
        self.setWindowTitle("Possible typos")
        self.resize(520, 360)
        col = QtWidgets.QVBoxLayout(self)
        col.addWidget(QtWidgets.QLabel("Nothing is changed until you press Apply. Untick what you want to keep."))
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Text", "Change to"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 230)
        col.addWidget(self.tree, 1)
        self.rows = []                          # (entry index, fix, check item, combo)
        for number, (label, text, fixes) in enumerate(entries):
            for fix in fixes:
                item = QtWidgets.QTreeWidgetItem(["%s: “%s”" % (label, fix.wrong)])
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(0, Qt.Checked)
                self.tree.addTopLevelItem(item)
                combo = None
                if fix.action == "delete":
                    item.setText(1, "(remove the repeated word)")
                else:
                    combo = QtWidgets.QComboBox()
                    combo.setEditable(True)
                    combo.addItems(fix.suggestions)
                    self.tree.setItemWidget(item, 1, combo)
                self.rows.append((number, fix, item, combo))
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        skip = QtWidgets.QPushButton("Keep as it is")
        apply = QtWidgets.QPushButton("Apply")
        apply.setDefault(True)
        skip.clicked.connect(self.reject)
        apply.clicked.connect(self.accept)
        row.addWidget(skip)
        row.addWidget(apply)
        col.addLayout(row)

    def chosen(self, number):
        """The (Fix, replacement) pairs the user accepted for entry `number`."""
        pairs = []
        for index, fix, item, combo in self.rows:
            if index == number and item.checkState(0) == Qt.Checked:
                pairs.append((fix, "" if combo is None else combo.currentText()))
        return pairs


def review(parent, entries):
    """Show the fixes for `entries` [(label, text, fixes)]. Returns {entry index: corrected text} for the ones changed,
    or {} when the user keeps everything."""
    entries = [e for e in entries if e[2]]
    if not entries:
        return {}
    dialog = TypoDialog(parent, entries)
    if dialog.exec_() != QtWidgets.QDialog.Accepted:
        return {}
    result = {}
    for number, (_label, text, _fixes) in enumerate(entries):
        pairs = dialog.chosen(number)
        if pairs:
            result[number] = spellcheck.apply_fixes(text, pairs)
    return result


def check_texts(parent, items, show_nothing=False):
    """Check [(label, text)] with the method chosen in Preferences and let the user confirm the fixes.
    Returns {index in items: corrected text}. show_nothing: say so when nothing was found (for a manual check)."""
    settings = get_app().get_settings()
    if settings.get("typo-check") == "off":
        return {}
    found, notes = [], []
    for index, (label, text) in enumerate(items):
        fixes, note = spellcheck.find_fixes(text, settings)
        if note:
            notes.append(note)
            break
        found.append((index, label, text, fixes))
    if notes:
        if show_nothing:
            QtWidgets.QMessageBox.information(parent, "Typo check", notes[0])
        return {}
    shown = [(label, text, fixes) for _i, label, text, fixes in found if fixes]
    if not shown:
        if show_nothing:
            QtWidgets.QMessageBox.information(parent, "Typo check", "No typos found.")
        return {}
    answers = review(parent, shown)
    mapping = [index for index, _l, _t, fixes in found if fixes]
    return {mapping[n]: text for n, text in answers.items()}
