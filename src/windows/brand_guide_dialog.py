"""
 @file
 @brief The Design / Brand Guide window: describe what a project or template should look like, for you and for AI agents
"""

from qt_api import QtCore, QtWidgets

from classes import brand_guide

Qt = QtCore.Qt


class BrandGuideDialog(QtWidgets.QDialog):
    def __init__(self, title, guide, parent=None, intro=""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(640, 720)
        col = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(intro or "Describe in as much detail as you like what you are looking for. "
                                "AI agents read this before they edit, and follow it.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        col.addWidget(note)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        body = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(body)
        self.edits = {}
        for key, label, hint in brand_guide.FIELDS:
            caption = QtWidgets.QLabel(label)
            caption.setStyleSheet("font-weight: bold;")
            edit = QtWidgets.QPlainTextEdit()
            edit.setPlaceholderText(hint)
            edit.setPlainText((guide or {}).get(key, ""))
            edit.setMinimumHeight(110 if key == "overview" else 64)
            edit.setTabChangesFocus(True)
            self.edits[key] = edit
            form.addWidget(caption)
            form.addWidget(edit)
        scroll.setWidget(body)
        col.addWidget(scroll, 1)
        row = QtWidgets.QHBoxLayout()
        clear = QtWidgets.QPushButton("Clear all")
        clear.clicked.connect(lambda: [e.clear() for e in self.edits.values()])
        save = QtWidgets.QPushButton("Save")
        save.setObjectName("acceptButton")
        save.setDefault(True)
        save.clicked.connect(self.accept)
        cancel = QtWidgets.QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        row.addWidget(clear)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(save)
        col.addLayout(row)

    def guide(self):
        return brand_guide.clean({key: edit.toPlainText() for key, edit in self.edits.items()})


def edit_project_guide(window):
    from classes.app import get_app
    app = get_app()
    dialog = BrandGuideDialog("Design / brand guide - this project", brand_guide.project_guide(app), window,
                              "Saved with the project. Describe in detail what you are looking for in this project so "
                              "an AI agent knows exactly how to edit the videos and pictures.")
    if dialog.exec_() == QtWidgets.QDialog.Accepted:
        brand_guide.set_project_guide(app, dialog.guide())
        try:
            window.statusBar.showMessage("Brand guide saved with the project.", 4000)
        except Exception:    # pylint: disable=broad-except
            pass


def edit_template_guide(parent, template_id, name):
    dialog = BrandGuideDialog("Design / brand guide - %s" % name, brand_guide.template_guide(template_id), parent,
                              "Kept for this template (in your user folder, so it is not lost between projects). "
                              "Agents follow it whenever they use the template.")
    if dialog.exec_() == QtWidgets.QDialog.Accepted:
        brand_guide.set_template_guide(template_id, dialog.guide(), name)
        return True
    return False
