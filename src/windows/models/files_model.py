"""
 @file
 @brief This file contains the project file model, used by the project tree
 @author Noah Figg <eggmunkee@hotmail.com>
 @author Jonathan Thomas <jonathan@openshot.org>

 @section LICENSE

 Copyright (c) 2008-2018 OpenShot Studios, LLC
 (http://www.openshotstudios.com). This file is part of
 OpenShot Video Editor (http://www.openshot.org), an open-source project
 dedicated to delivering high quality video editing and animation solutions
 to the world.

 OpenShot Video Editor is free software: you can redistribute it and/or modify
 it under the terms of the GNU General Public License as published by
 the Free Software Foundation, either version 3 of the License, or
 (at your option) any later version.

 OpenShot Video Editor is distributed in the hope that it will be useful,
 but WITHOUT ANY WARRANTY; without even the implied warranty of
 MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 GNU General Public License for more details.

 You should have received a copy of the GNU General Public License
 along with OpenShot Library.  If not, see <http://www.gnu.org/licenses/>.
 """

import os
import json
import re
import glob
import functools
import uuid

from qt_api import (
    QMimeData, Qt, QUrl, pyqtSignal, QEventLoop, QObject,
    QSortFilterProxyModel, QItemSelectionModel, QItemSelection, QPersistentModelIndex, QModelIndex
)
from qt_api import (
    QIcon, QPixmap, QStandardItem, QStandardItemModel
)
from qt_api import QAbstractItemView, QtWidgets, QTimer
from classes import updates
from classes import info
from classes.image_types import get_media_type
from classes.path_utils import media_paths_equal, comparable_media_path
from classes.query import File
from classes.logger import log
from classes.app import get_app
from classes.thumbnail import GetThumbPath
from classes.qt_types import model_index_sibling_at_column

import openshot


# inspect_media() lives in a Qt-free module so the import worker process can share it
from classes.media_inspect import IMPORT_READER_MAX_SIZE, inspect_media  # noqa: F401

# Extensions picked up by "Import Folder" (dropping a folder onto the project files still tries every file)
MEDIA_FILE_EXTENSIONS = frozenset((
    # video
    "mp4", "m4v", "mov", "mkv", "avi", "webm", "wmv", "flv", "mpg", "mpeg", "mpe", "m2v", "mts", "m2ts",
    "ts", "3gp", "3g2", "ogv", "mxf", "vob", "asf", "divx", "f4v", "dv", "gif",
    # audio
    "mp3", "wav", "flac", "aac", "m4a", "ogg", "oga", "opus", "wma", "aif", "aiff", "ac3", "mka", "amr",
    # images
    "png", "jpg", "jpeg", "bmp", "tif", "tiff", "svg", "webp", "tga", "ico", "jp2",
))


def _select_imported_files(files_model, imported_files):
    """Select (and scroll to) newly imported File objects, clearing the previous selection"""
    files_model.selection_model.clearSelection()
    last_selected_index = QModelIndex()
    for file_object in imported_files:
        # Get the index of the newly added file in the proxy model
        index = files_model.proxy_model.get_file_index(file_object.id)
        if index.isValid():
            # Select & scroll to selection
            files_model.selection_model.select(index, QItemSelectionModel.Select | QItemSelectionModel.Rows)
            get_app().window.filesView.scrollTo(
                model_index_sibling_at_column(index, 0),
                QAbstractItemView.PositionAtCenter,
            )
            last_selected_index = index
    if last_selected_index.isValid():
        # Keep current index aligned with the newly selected file so actions
        # (preview/properties/etc.) resolve to the expected item.
        files_model.selection_model.setCurrentIndex(last_selected_index, QItemSelectionModel.NoUpdate)


class SingleColumnProxyModel(QSortFilterProxyModel):
    """Proxy that exposes only the first column for ListView accessibility"""

    def columnCount(self, parent=QModelIndex()):
        return 1

    def data(self, index, role=Qt.DisplayRole):
        """Get text data from the underlying source model (bypassing filter proxy)"""
        if index.column() == 0 and role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            # Get the actual text from the root source model (QStandardItemModel)
            # by traversing through the proxy chain
            source_index = self.mapToSource(index)
            filter_proxy = self.sourceModel()
            if filter_proxy:
                root_index = filter_proxy.mapToSource(source_index)
                root_model = filter_proxy.sourceModel()
                if root_model:
                    return root_model.data(root_index, Qt.DisplayRole)
        return super().data(index, role)


def _checked(window, name):
    action = getattr(window, name, None)
    return bool(action is not None and action.isChecked())


class FileFilterProxyModel(QSortFilterProxyModel):
    """Proxy class used for sorting and filtering model data"""

    SORT_MODES = ("added", "name", "created", "modified", "type", "duration", "size")
    sort_mode = None            # None: keep the project's own order (and header-click sorting)
    sort_descending = False
    _sort_cache = None

    def __init__(self, parent=None):
        super().__init__(parent=parent)

    # ---- sort menu support ("Sort by" in the Project Files bar)
    def set_custom_sort(self, mode, descending=False):
        """Sort the file list by name, date created, date added (import order), type, ... """
        self.sort_mode = mode if mode in self.SORT_MODES else None
        self.sort_descending = bool(descending)
        self._sort_cache = {}
        if self.sort_mode is None or (self.sort_mode == "added" and not self.sort_descending):
            self.sort(-1)
        else:
            self.sort(1, Qt.DescendingOrder if self.sort_descending else Qt.AscendingOrder)

    def clear_custom_sort(self):
        """A header click takes over from the sort menu."""
        self.sort_mode = None
        self._sort_cache = {}

    @staticmethod
    def _natural(text):
        return re.sub(r"\d+", lambda m: m.group().zfill(12), (text or "").lower())

    def _sort_key(self, file_id):
        if self._sort_cache is None:
            self._sort_cache = {}
        if file_id in self._sort_cache:
            return self._sort_cache[file_id]
        key = (0, "")
        file = File.get(id=file_id) if file_id else None
        if file is not None:
            data = file.data
            path = data.get("path") or ""
            name = data.get("name") or os.path.basename(path)
            name_key = self._natural(name)
            mode = self.sort_mode
            try:
                if mode == "name":
                    key = (name_key, "")
                elif mode == "created":
                    key = (os.path.getctime(path), name_key)
                elif mode == "modified":
                    key = (os.path.getmtime(path), name_key)
                elif mode == "size":
                    key = (os.path.getsize(path), name_key)
                elif mode == "duration":
                    key = (float(data.get("duration") or 0.0), name_key)
                elif mode == "type":
                    key = (str(data.get("media_type") or ""), name_key)
            except OSError:
                key = (0, name_key)
        self._sort_cache[file_id] = key
        return key

    def lessThan(self, left, right):
        mode = self.sort_mode
        if mode is None:
            return super().lessThan(left, right)
        if mode == "added":
            return left.row() < right.row()
        source = self.sourceModel()
        left_id = source.index(left.row(), 5, left.parent()).data()
        right_id = source.index(right.row(), 5, right.parent()).data()
        left_key, right_key = self._sort_key(left_id), self._sort_key(right_id)
        if left_key == right_key:
            return left.row() < right.row()
        return left_key < right_key

    def data(self, index, role=Qt.DisplayRole):
        """Hide text in column 0 for TreeView - name is shown in column 1"""
        if index.column() == 0 and role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            return ""
        return super().data(index, role)

    _caption_cache = (0.0, frozenset())

    def _asset_kind(self, file_id):
        """"caption", "text" or None (a media file)."""
        import time
        file = File.get(id=file_id) if file_id else None
        if file is None or not file.data.get("direct_text"):
            return None
        stamp, ids = FileFilterProxyModel._caption_cache
        if time.monotonic() - stamp > 0.5:
            from classes.direct_text import caption_file_ids
            ids = frozenset(caption_file_ids())
            FileFilterProxyModel._caption_cache = (time.monotonic(), ids)
        return "caption" if file_id in ids else "text"

    def filterAcceptsRow(self, sourceRow, sourceParent):
        """Filter for text"""
        from qt_api import isdeleted, get_proxy_filter_regex, regex_is_empty, regex_matches
        window = get_app().window
        files_filter = window.filesFilter
        filter_text = "" if isdeleted(files_filter) else files_filter.text()
        show_text = _checked(window, "actionFilesShowText")
        show_captions = _checked(window, "actionFilesShowCaptions")
        if show_text or show_captions or window.actionFilesShowImage.isChecked():
            id_index = self.sourceModel().index(sourceRow, 5, sourceParent)
            kind = self._asset_kind(self.sourceModel().data(id_index))
            # Text and Captions are tabs of their own: they gather those assets from every folder.
            if show_text or show_captions:
                if kind != ("caption" if show_captions else "text"):
                    return False
                if not filter_text:
                    return True
            elif kind is not None:    # the Image tab shows pictures, not text
                return False
        # Only the files in the folder being viewed (a text search looks in every folder)
        if not filter_text and not (show_text or show_captions):
            bar = getattr(get_app().window, "file_folders", None)
            if bar is not None:
                id_index = self.sourceModel().index(sourceRow, 5, sourceParent)
                file_id = self.sourceModel().data(id_index)
                if self.model_owner.folder_of(file_id) != bar.current:
                    return False
        if get_app().window.actionFilesShowVideo.isChecked() \
                or get_app().window.actionFilesShowAudio.isChecked() \
                or get_app().window.actionFilesShowImage.isChecked() \
                or filter_text:
            # Fetch the file name
            index = self.sourceModel().index(sourceRow, 0, sourceParent)
            file_name = self.sourceModel().data(index)  # file name (i.e. MyVideo.mp4)

            # Fetch the media_type
            index = self.sourceModel().index(sourceRow, 3, sourceParent)
            media_type = self.sourceModel().data(index)  # media type (i.e. video, image, audio)

            index = self.sourceModel().index(sourceRow, 2, sourceParent)
            tags = self.sourceModel().data(index)  # tags (i.e. intro, custom, etc...)

            if any([
                get_app().window.actionFilesShowVideo.isChecked() and media_type != "video",
                get_app().window.actionFilesShowAudio.isChecked() and media_type != "audio",
                get_app().window.actionFilesShowImage.isChecked() and media_type != "image",
            ]) and not (show_text or show_captions):
                return False

            # Match against regex pattern
            regex = get_proxy_filter_regex(self)
            if not regex_is_empty(regex):
                tag_text = tags or ""
                return regex_matches(regex, file_name) or regex_matches(regex, tag_text)
            return True

        # Continue running built-in parent filter logic
        return super().filterAcceptsRow(sourceRow, sourceParent)

    def mimeData(self, indexes):
        # Create MimeData for drag operation
        data = QMimeData()

        # Get list of selected file ids from indexes (more reliable across bindings)
        ids = []
        seen_rows = set()
        for idx in indexes:
            row = idx.row()
            if row in seen_rows:
                continue
            seen_rows.add(row)
            id_index = idx.sibling(row, 5)
            file_id = id_index.data()
            if file_id:
                ids.append(file_id)
        if not ids:
            ids = self.model_owner.selected_file_ids()
        data.setText(json.dumps(ids))
        data.setHtml("clip")
        urls = []
        for file_id in ids:
            try:
                file = File.get(id=file_id)
            except Exception:
                file = None
            if not file:
                continue
            try:
                path = file.absolute_path()
            except Exception:
                path = file.data.get("path")
            if path:
                urls.append(QUrl.fromLocalFile(path))
        if urls:
            data.setUrls(urls)

        # Return Mimedata
        return data

    def get_file_index(self, file_id):
        # Find the index in the proxy model based on the file ID
        if file_id in self.model_owner.model_ids:
            return self.mapFromSource(QModelIndex(self.model_owner.model_ids[file_id]))
        return QModelIndex()

    def __init__(self, **kwargs):
        if "parent" in kwargs:
            self.model_owner = kwargs["parent"]
            kwargs.pop("parent")

        # Call base class implementation
        super().__init__(**kwargs)


class FilesModel(QObject, updates.UpdateInterface):
    ModelRefreshed = pyqtSignal()
    ScanFinished = pyqtSignal(object)       # a folder scan in the media worker came back (queued to the UI thread)
    PLACEHOLDER_PREFIX = "__genjob__:"
    PROJECT_FILE_THUMB_ATTEMPTS = 3

    @staticmethod
    def _icon_from_thumbnail_source(thumb_source):
        """Create an icon from freshly loaded thumbnail bytes when possible."""
        thumb_source = str(thumb_source or "")
        if thumb_source:
            pixmap = QPixmap()
            if pixmap.load(thumb_source) and not pixmap.isNull():
                return QIcon(pixmap)
        return QIcon(thumb_source)

    def _thumbnail_source_for_file(self, file, clear_cache=False):
        """Return the thumbnail/artwork source path and display name for a file."""
        path, filename = os.path.split(file.data["path"])
        name = file.data.get("name", filename)
        media_type = file.data.get("media_type")

        if file.data.get("type") == "QtTextReader":
            from classes.direct_text import render_text
            return render_text(file.data["direct_text"], info.THUMBNAIL_PATH, black_background=True), name, media_type
        if media_type in ["video", "image"]:
            thumbnail_frame = 1
            if 'start' in file.data:
                fps = file.data["fps"]
                fps_float = float(fps["num"]) / float(fps["den"])
                thumbnail_frame = round(float(file.data['start']) * fps_float) + 1
            thumb_source = GetThumbPath(
                file.id,
                thumbnail_frame,
                clear_cache=clear_cache,
                attempts=self.PROJECT_FILE_THUMB_ATTEMPTS,
            )
        else:
            thumb_source = os.path.join(info.PATH, "images", "AudioThumbnail.svg")

        return thumb_source, name, media_type

    def _project_file_icon_for_file(self, file):
        thumb_source, name, media_type = self._thumbnail_source_for_file(file)
        return self._icon_from_thumbnail_source(thumb_source), name, media_type

    def _tooltip_for_file(self, file, name):
        tooltip = str(name or "")
        app = get_app()
        window = getattr(app, "window", None) if app else None
        proxy_service = getattr(window, "proxy_service", None) if window else None
        if not proxy_service or not file:
            return tooltip

        state = proxy_service.get_proxy_state(file)
        _ = app._tr
        if state == "queued":
            status = _("Queued for optimization")
        elif state == "running":
            job = proxy_service.get_active_job_for_file(file.id) or {}
            status = _("Optimizing for smoother playback — {}%").format(job.get("progress", 0))
        elif state == "canceling":
            status = _("Canceling optimization")
        elif state == "ready":
            status = _("Optimized for smoother playback")
        elif state == "missing":
            status = _("Optimized preview missing")
        else:
            return tooltip
        return "{}\n{}".format(tooltip, status)

    # This method is invoked by the UpdateManager each time a change happens (i.e UpdateInterface)
    def changed(self, action):

        # Something was changed in the 'files' list
        if action and ((len(action.key) >= 1 and action.key[0].lower() == "files") or action.type == "load"):
            # Refresh project files model
            if action.type == "insert":
                # Don't clear the existing items if only inserting new things
                self.update_model(clear=False)
            elif action.type == "delete" and action.key[0].lower() == "files" and len(action.key) == 2:
                # Delete a top-level file row only when the file object itself was deleted.
                self.update_model(clear=False, delete_file_id=action.key[1].get('id', ''))
            elif action.type in ("update", "delete") and action.key[0].lower() == "files" and len(action.key) >= 2:
                # Update a single file (if found)
                file_id = action.key[1].get('id', '')
                self.update_model(clear=False, update_file_id=file_id)
                # Refresh the displayed frame/name for saved range edits, including undo/redo.
                self.update_file_thumbnail(file_id)
            else:
                # Clear existing items. For full project loads, batch updates for faster UI rebuild.
                self.update_model(clear=True, progressive_ui=False)

    def refresh_folder_cache(self):
        """file id -> folder path, read once so filtering thousands of rows stays quick."""
        try:
            self._folders = {f.data["id"]: (f.data.get("folder", "") or "") for f in File.filter()}
        except Exception:    # pylint: disable=broad-except
            self._folders = {}

    def folder_of(self, file_id):
        folders = getattr(self, "_folders", None)
        if folders is None:
            self.refresh_folder_cache()
            folders = self._folders
        return folders.get(file_id, self._new_file_folder())

    @staticmethod
    def _new_file_folder():
        """New imports land in the folder being viewed."""
        bar = getattr(get_app().window, "file_folders", None)
        return bar.current if bar is not None else ""

    @staticmethod
    def _import_key(filepath):
        return os.path.normcase(os.path.normpath(filepath))

    def _folder_for_import(self, filepath):
        """Project folder a file goes into: the folder it was imported with, else the one being viewed."""
        mapping = getattr(self, "_import_folder_map", None) or {}
        folder = mapping.get(self._import_key(filepath))
        return folder if folder else self._new_file_folder()

    def _plan_folder_import(self, folder_path, recursive=True, media_paths=None):
        """Make a project folder named after `folder_path` (and one per subfolder holding media) and
        remember which project folder every media file belongs in.  Returns the new top folder."""
        from windows import file_folders
        app = get_app()
        root = os.path.normpath(folder_path)
        name = file_folders.clean_name(os.path.basename(root)) or file_folders.clean_name(root.replace(":", "").replace("\\", "")) or "Folder"
        base = file_folders.join(self._new_file_folder(), name)
        if media_paths is None:
            media_paths = self.find_media_in_folder(root, recursive)
        if getattr(self, "_import_folder_map", None) is None:
            self._import_folder_map = {}
        created = {base}
        for path in media_paths:
            rel = os.path.relpath(os.path.dirname(path), root)
            parts = [] if rel in (".", "") else [file_folders.clean_name(p) for p in rel.split(os.sep) if p and p != ".."]
            target = base
            for part in parts:
                target = file_folders.join(target, part)
                created.add(target)
            self._import_folder_map[self._import_key(path)] = target
        file_folders.store_folders(app, file_folders.all_folders(app) + sorted(created))
        return base

    def update_model(self, clear=True, delete_file_id=None, update_file_id=None, progressive_ui=True):
        log.debug("updating files model.")
        app = get_app()
        self.refresh_folder_cache()

        self.ignore_updates = True

        # Translations
        _ = app._tr

        # Delete a file (if delete_file_id passed in)
        if delete_file_id in self.model_ids:
            # Use the persistent index we stored to find the row
            id_index = self.model_ids[delete_file_id]

            # sanity check
            if not id_index.isValid() or delete_file_id != id_index.data():
                log.warning("Couldn't remove {} from model!".format(delete_file_id))
                return
            # Delete row from model
            row_num = id_index.row()
            self.model.removeRows(row_num, 1, id_index.parent())
            self.model.submit()
            self.model_ids.pop(delete_file_id)

        # Update a file (if update_file_id passed in)
        if update_file_id in self.model_ids:
            # Use the persistent index we stored to find the row
            id_index = self.model_ids[update_file_id]

            # sanity check
            if not id_index.isValid() or update_file_id != id_index.data():
                log.warning("Couldn't update {} in model!".format(update_file_id))
                return

            # lookup File object
            f = File.get(id=update_file_id)
            if f:
                # Update "tags" in model (if different)
                row_num = id_index.row()
                if f.data.get("tags") != self.model.item(row_num, 2).text():
                    self.model.item(row_num, 2).setText(f.data.get("tags"))
                path, filename = os.path.split(f.data["path"])
                name = f.data.get("name", filename)
                self.model.item(row_num, 0).setToolTip(self._tooltip_for_file(f, name))

        # Clear all items
        if clear:
            self.model_ids = {}
            self.model.clear()

        # Add Headers (all 6 columns - last 3 are hidden but must exist for proper layout)
        self.model.setHorizontalHeaderLabels([
            _("Thumb"), _("Name"), _("Tags"),
            "media_type", "path", "id"
        ])

        # Get list of files in project
        files = File.filter()  # get all files

        # add item for each file
        row_added_count = 0
        for file in files:
            id = file.data["id"]
            if id in self.model_ids and self.model_ids[id].isValid():
                # Ignore files that already exist in model
                continue

            path, filename = os.path.split(file.data["path"])
            tags = file.data.get("tags", "")
            thumb_icon, name, media_type = self._project_file_icon_for_file(file)

            row = []
            flags = Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsDragEnabled | Qt. ItemNeverHasChildren

            # Append thumbnail
            col = QStandardItem(thumb_icon, name)
            col.setToolTip(self._tooltip_for_file(file, name))
            col.setFlags(flags)
            col.setAccessibleText(name)
            row.append(col)

            # Append Filename
            col = QStandardItem(name)
            col.setFlags(flags | Qt.ItemIsEditable)
            col.setAccessibleText(name)
            row.append(col)

            # Append Tags
            col = QStandardItem(tags)
            col.setFlags(flags | Qt.ItemIsEditable)
            row.append(col)

            # Append Media Type
            col = QStandardItem(media_type)
            col.setFlags(flags)
            row.append(col)

            # Append Path
            col = QStandardItem(path)
            col.setFlags(flags)
            row.append(col)

            # Append ID
            col = QStandardItem(id)
            col.setFlags(flags | Qt.ItemIsUserCheckable)
            row.append(col)

            # Append ROW to MODEL (if does not already exist in model)
            if id not in self.model_ids:
                self.model.appendRow(row)
                # Link the file ID hash to that column of the table row by persistent index
                self.model_ids[id] = QPersistentModelIndex(row[5].index())

                row_added_count += 1
                if progressive_ui and row_added_count % 25 == 0:
                    # Update every X items
                    get_app().processEvents(QEventLoop.ExcludeUserInputEvents)

            # Refresh view/filtering incrementally during interactive updates (i.e. imports)
            if progressive_ui:
                get_app().window.resize_contents()

        self.ignore_updates = False

        # Single refresh after bulk updates (i.e. opening a project)
        if not progressive_ui:
            get_app().window.resize_contents()

        # Keep the folder bar and its filter in step (undo / redo / imports change which folder files are in)
        bar = getattr(app.window, "file_folders", None)
        if bar is not None:
            QTimer.singleShot(0, bar.refresh)

        # Emit signal when model is updated
        self.ModelRefreshed.emit()
        self._rebuild_generation_placeholders()

    def add_files(self, files, image_seq_details=None, quiet=False,
                  prevent_image_seq=False, prevent_recent_folder=False):
        # Access translations
        app = get_app()
        settings = app.get_settings()
        _ = app._tr

        # Make sure we're working with a list of files
        if not isinstance(files, (list, tuple)):
            files = [files]
        scroll_to_files = []

        start_count = len(files)
        for count, filepath in enumerate(files):
            (dir_path, filename) = os.path.split(filepath)

            # Split File entries share the path but represent explicit ranges.
            # Only the full source entry should suppress a normal reimport.
            new_file = next((file for file in File.filter()
                             if "start" not in file.data and "end" not in file.data
                             and media_paths_equal(file.data.get("path"), filepath)), None)

            # If this file is already found, exit
            if new_file:
                # Still add the file (to be selected and scrolled to)
                scroll_to_files.append(new_file)
                del new_file
                continue

            try:
                # Inspect the file with a lightweight temporary reader.
                file_data, _media_duration = inspect_media(
                    filepath,
                    max_width=IMPORT_READER_MAX_SIZE,
                    max_height=IMPORT_READER_MAX_SIZE,
                )

                # Determine media type
                file_data["media_type"] = get_media_type(file_data)

                # Check for audio-only files
                if file_data.get("has_audio") and not file_data.get("has_video"):
                    # Audio-only file should match the current project size and FPS
                    project = get_app().project
                    file_data["width"] = project.get("width")
                    file_data["height"] = project.get("height")

                # Save new file to the project data
                new_file = File()
                new_file.data = file_data

                # Is this an image sequence / animation?
                seq_info = None
                if not prevent_image_seq:
                    seq_info = image_seq_details or self.get_image_sequence_details(filepath)

                if seq_info:
                    # Update file with image sequence path & name
                    new_path = seq_info.get("path")

                    # Load image sequence (to determine duration and video_length)
                    new_file.data, media_duration = inspect_media(
                        new_path,
                        max_width=IMPORT_READER_MAX_SIZE,
                        max_height=IMPORT_READER_MAX_SIZE,
                    )
                    if media_duration > 0.0:
                        # Update file details
                        new_file.data["media_type"] = "video"
                        duration = new_file.data["duration"]

                        if seq_info and "fps" in seq_info and "length_multiplier" in seq_info:
                            # Blender Titles specify their fps in seq_info
                            fps_num = seq_info.get("fps", {}).get("num", 25)
                            fps_den = seq_info.get("fps", {}).get("den", 1)
                            log.debug("Image Sequence using specified FPS: %s / %s" % (fps_num, fps_den))
                        else:
                            # Get the project's fps, apply to the image sequence.
                            fps_num = get_app().project.get("fps").get("num", 30)
                            fps_den = get_app().project.get("fps").get("den", 1)
                            log.debug("Image Sequence using project FPS: %s / %s" % (fps_num, fps_den))

                        # Adjust FPS (difference between 25 FPS and actual FPS)
                        duration *= 25.0 / (float(fps_num) / float(fps_den))
                        new_file.data["duration"] = duration
                        new_file.data["fps"] = {"num": fps_num, "den": fps_den}
                        new_file.data["video_timebase"] = {"num": fps_den, "den": fps_num}

                        log.info(f"Imported '{new_path}' as image sequence with '{fps_num}/{fps_den}' FPS "
                                 f"and '{duration}' duration")

                        # Remove any other image sequence files from the list we're processing
                        match_glob = "{}{}.{}".format(seq_info.get("base_name"), '[0-9]*', seq_info.get("extension"))
                        log.debug("Removing files from import list with glob: {}".format(match_glob))
                        for seq_file in glob.iglob(os.path.join(seq_info.get("folder_path"), match_glob)):
                            # Don't remove the current file, or we mess up the for loop
                            if seq_file in files and seq_file != filepath:
                                files.remove(seq_file)
                    else:
                        # Failed to import image sequence
                        log.info(f"Failed to parse image sequence pattern {new_path}, ignoring...")
                        continue

                if not seq_info:
                    # Log our not-an-image-sequence import
                    log.info("Imported media file {}".format(filepath))

                # Save file (into the folder it was imported with, else the folder being viewed)
                target_folder = self._folder_for_import(filepath)
                if target_folder:
                    new_file.data["folder"] = target_folder
                new_file.save()
                scroll_to_files.append(new_file)

                if start_count > 15:
                    message = _("Importing %(count)d / %(total)d") % {
                            "count": count,
                            "total": len(files) - 1
                            }
                    app.window.statusBar.showMessage(message, 15000)

                # Let the event loop run to update the status bar
                get_app().processEvents()
                # Update the recent import path
                if not prevent_recent_folder:
                    settings.setDefaultPath(settings.actionType.IMPORT, dir_path)

            except Exception as ex:
                # Log exception
                log.warning("Failed to import {}: {}".format(filepath, ex))

                if not quiet and start_count == 1:
                    # Show message box to user (if importing a single file)
                    app.window.invalidImage(filename)

        # Reset list of ignored paths
        self.ignore_image_sequence_paths = []

        _select_imported_files(self, scroll_to_files)

        message = _("Imported %(count)d files") % {"count": len(files) - 1}
        app.window.statusBar.showMessage(message, 3000)

    def import_files_async(self, files, quiet=False, prevent_image_seq=False,
                           prevent_recent_folder=False, transaction_id=None):
        """Import files without blocking the UI.

        Opening each file (to read its metadata) happens in a worker process, which probes
        files in parallel threads. This method returns immediately; File entries are added
        on the UI thread as results arrive, and progress is shown in the status bar.
        """
        app = get_app()
        updates_manager = app.updates
        files = list(files) if isinstance(files, (list, tuple)) else [files]

        # Index the project's existing source files once, instead of rescanning per imported file
        known_files = {}
        for existing in File.filter():
            if "start" not in existing.data and "end" not in existing.data:
                known_files.setdefault(comparable_media_path(existing.data.get("path")), existing)

        scroll_to_files = []   # File objects to select when the import finishes
        to_inspect = []        # new paths that need to be probed
        seen = set()
        sequence_members = set()

        previous_tid = updates_manager.transaction_id
        if transaction_id:
            updates_manager.transaction_id = transaction_id
        try:
            for filepath in files:
                if filepath in sequence_members:
                    continue
                key = comparable_media_path(filepath)
                if key in known_files:
                    # Already in the project: just select it afterwards
                    scroll_to_files.append(known_files[key])
                    continue
                if key in seen:
                    continue
                seen.add(key)

                seq_info = None if prevent_image_seq else self.get_image_sequence_details(filepath)
                if seq_info:
                    # Image sequences are rare and may prompt the user, so import them directly
                    self.add_files([filepath], image_seq_details=seq_info, quiet=quiet,
                                   prevent_image_seq=True, prevent_recent_folder=prevent_recent_folder)
                    match_glob = "{}{}.{}".format(seq_info.get("base_name"), '[0-9]*', seq_info.get("extension"))
                    sequence_members.update(glob.iglob(os.path.join(seq_info.get("folder_path"), match_glob)))
                    continue
                to_inspect.append(filepath)
        finally:
            updates_manager.transaction_id = previous_tid

        # Reset list of ignored paths
        self.ignore_image_sequence_paths = []

        total = len(to_inspect)
        stats = {"imported": 0}
        settings = app.get_settings()
        _ = app._tr

        def on_result(filepath, file_data, _duration, error):
            """Runs on the UI thread, once per file, in the original order"""
            previous = updates_manager.transaction_id
            if transaction_id:
                updates_manager.transaction_id = transaction_id
            try:
                new_file = self._register_inspected_file(filepath, file_data, error, quiet,
                                                         single=(total == 1))
            finally:
                updates_manager.transaction_id = previous
            if new_file:
                stats["imported"] += 1
                scroll_to_files.append(new_file)
                if not prevent_recent_folder:
                    settings.setDefaultPath(settings.actionType.IMPORT, os.path.dirname(filepath))

        def on_finished(cancelled, _worker_failed):
            _select_imported_files(self, scroll_to_files)
            message = _("Imported %(count)d files") % {"count": stats["imported"]}
            if cancelled:
                message = _("Import cancelled (%(count)d files imported)") % {"count": stats["imported"]}
            self._import_summary = message
            app.window.statusBar.showMessage(message, 3000)

        self._get_import_manager().submit(to_inspect, on_result, on_finished)

    def _register_inspected_file(self, filepath, file_data, error, quiet, single=False):
        """Create and save the File entry for one probed media file (UI thread). Returns the
        File, or None if the file could not be imported."""
        app = get_app()
        filename = os.path.basename(filepath)
        try:
            if error or not file_data:
                raise RuntimeError(error or "No media information")

            # Determine media type
            file_data["media_type"] = get_media_type(file_data)

            # Audio-only files should match the current project size and FPS
            if file_data.get("has_audio") and not file_data.get("has_video"):
                project = app.project
                file_data["width"] = project.get("width")
                file_data["height"] = project.get("height")

            new_file = File()
            new_file.data = file_data
            target_folder = self._folder_for_import(filepath)
            if target_folder:
                new_file.data["folder"] = target_folder
            new_file.save()
            log.info("Imported media file {}".format(filepath))
            return new_file
        except Exception as ex:
            log.warning("Failed to import {}: {}".format(filepath, ex))
            if not quiet and single:
                # Show message box to user (if importing a single file)
                app.window.invalidImage(filename)
            return None

    def _get_import_manager(self):
        """Lazily create the background import manager and its status bar progress UI"""
        if self.import_manager is None:
            from classes.import_manager import ImportManager
            self.import_manager = ImportManager(self)
            self._init_import_progress_ui(self.import_manager)
        return self.import_manager

    def _init_import_progress_ui(self, manager):
        """Show import progress as a notification banner (with a progress bar and Cancel button).
        The status bar is hidden by the themes, so it is not used for progress."""
        from windows.notifications import NotificationBanner, notification_area
        window = get_app().window
        _ = get_app()._tr
        state = {"banner": None, "bar": None}

        def remove_banner(only_if_idle=False):
            if only_if_idle and manager.active:
                return
            if state["banner"] is not None:
                notification_area(window).remove("import")
                state["banner"] = state["bar"] = None

        def show_banner():
            area = notification_area(window)
            banner = NotificationBanner(
                window, _("Importing files..."), _("Cancel"), manager.cancel, remove_banner, _,
                icon_name="update")
            progress_bar = QtWidgets.QProgressBar(banner)
            progress_bar.setFixedWidth(180)
            progress_bar.setTextVisible(False)
            # Place the bar between the message and the Cancel button
            banner.layout().insertWidget(banner.layout().count() - 2, progress_bar)
            banner.close_button.setToolTip(_("Hide (the import continues)"))
            area.add("import", banner)
            state["banner"], state["bar"] = banner, progress_bar

        def update_progress(done, total, name):
            if state["banner"] is None:
                return
            state["bar"].setMaximum(max(total, 1))
            state["bar"].setValue(min(done, max(total, 1)))
            text = _("Importing %(done)d / %(total)d") % {"done": done, "total": total}
            if name:
                text += "  " + (name if len(name) <= 36 else name[:17] + "..." + name[-16:])
            state["banner"].message.setText(text)

        def active_changed(active):
            if active:
                show_banner()
            elif state["banner"] is not None:
                # Leave the result visible briefly, then clear the banner
                state["banner"].message.setText(getattr(self, "_import_summary", _("Import finished")))
                state["banner"].primary.hide()
                state["bar"].setValue(state["bar"].maximum())
                QTimer.singleShot(3000, functools.partial(remove_banner, True))

        manager.progress_changed.connect(update_progress)
        manager.active_changed.connect(active_changed)

    @staticmethod
    def find_media_in_folder(folder_path, recursive=True):
        """Return the media files in a folder (sorted, optionally including subfolders).
        Hidden files and folders are skipped."""
        media_paths = []
        for root, dirs, names in os.walk(folder_path):
            if recursive:
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            else:
                dirs[:] = []
            for name in sorted(names):
                if name.startswith("."):
                    continue
                if os.path.splitext(name)[1].lower().lstrip(".") in MEDIA_FILE_EXTENSIONS:
                    media_paths.append(os.path.join(root, name))
        return media_paths

    def import_folder(self, folder_path, recursive=True):
        """Import every media file in a folder (and its subfolders) in the background.
        Returns the number of media files found."""
        app = get_app()
        _ = app._tr
        try:
            media_paths = self.find_media_in_folder(folder_path, recursive)
        except OSError:
            log.warning("Unable to read folder %s", folder_path, exc_info=True)
            media_paths = []

        if not media_paths:
            app.window.statusBar.showMessage(_("No media files found in %s") % folder_path, 5000)
            return 0

        log.info("Importing %d media files from folder %s", len(media_paths), folder_path)
        settings = app.get_settings()
        settings.setDefaultPath(settings.actionType.IMPORT, folder_path)
        # One transaction, so the whole folder import (folders included) is a single Undo step
        transaction_id = str(uuid.uuid4())
        app.updates.transaction_id = transaction_id
        try:
            base_folder = self._plan_folder_import(folder_path, recursive, media_paths)
        finally:
            app.updates.transaction_id = None
        self.import_files_async(media_paths, quiet=True, prevent_recent_folder=True,
                                transaction_id=transaction_id)
        bar = getattr(app.window, "file_folders", None)
        if bar is not None:
            bar.open_folder(base_folder)
        return len(media_paths)

    def shutdown_import(self):
        """Stop any background import worker (called when the application closes)"""
        if self.import_manager is not None:
            self.import_manager.shutdown()

    def get_image_sequence_details(self, file_path):
        """Inspect a file path and determine if this is an image sequence"""

        # Get just the file name
        (dirName, fileName) = os.path.split(file_path)

        # Image sequence imports are one per directory per run
        if dirName in self.ignore_image_sequence_paths:
            return None

        extensions = ["png", "jpg", "jpeg", "tif", "svg"]
        match = re.findall(r"(.*[^\d])?(0*)(\d+)\.(%s)" % "|".join(extensions), fileName, re.I)

        if not match:
            # File name does not match an image sequence
            return None

        # Get the parts of image name
        base_name = match[0][0]
        fixlen = match[0][1] > ""
        number = int(match[0][2])
        digits = len(match[0][1] + match[0][2])
        extension = match[0][3]

        full_base_name = os.path.join(dirName, base_name)

        # Check for images which the file names have the different length
        fixlen = fixlen or not (
            glob.glob("%s%s.%s" % (full_base_name, "[0-9]" * (digits + 1), extension))
            or glob.glob("%s%s.%s" % (full_base_name, "[0-9]" * ((digits - 1) if digits > 1 else 3), extension))
        )

        # Check for previous or next image
        for x in range(max(0, number - 100), min(number + 101, 50000)):
            if x != number and os.path.exists(
               "%s%s.%s" % (full_base_name, str(x).rjust(digits, "0") if fixlen else str(x), extension)):
                break  # found one!
        else:
            # We didn't discover an image sequence
            return None

        # Found a sequence, ignore this path (no matter what the user answers)
        # To avoid issues with overlapping/conflicting sets of files,
        # we only attempt one image sequence match per directory
        log.debug("Ignoring path for image sequence imports: {}".format(dirName))
        self.ignore_image_sequence_paths.append(dirName)

        log.info('Prompt user to import sequence starting from {}'.format(fileName))
        if not get_app().window.promptImageSequence(fileName):
            # User said no, don't import as a sequence
            return None

        # generate file glob pattern (for this image sequence)
        if not fixlen:
            zero_pattern = "%d"
        else:
            zero_pattern = "%%0%sd" % digits
        pattern = "%s%s.%s" % (base_name, zero_pattern, extension)
        new_file_path = os.path.join(dirName, pattern)

        # Yes, import image sequence
        parameters = {
            "folder_path": dirName,
            "base_name": base_name,
            "fixlen": fixlen,
            "digits": digits,
            "extension": extension,
            "pattern": pattern,
            "path": new_file_path
        }
        return parameters

    def _plan_dropped_folders(self, paths):
        """Folders dropped on the Project Files keep their folder structure inside the project."""
        for path in paths:
            if path and os.path.isdir(path):
                try:
                    self._plan_folder_import(path, True)
                except Exception:
                    log.warning("Could not plan the folder structure for %s", path, exc_info=True)

    def process_urls(self, qurl_list, import_quietly=False, prevent_image_seq=False,
                     transaction_id=None, background=False):
        """Recursively process QUrls from a QDropEvent

        With background=True the files are inspected in a separate worker process and
        added as results arrive (with progress shown in the status bar); this method
        then returns before the import has finished. Callers that need the File objects
        immediately must leave background=False."""
        media_paths = []

        if background:
            # Folders are walked by the media worker process; the import carries on when the list comes back
            if not getattr(self, "_scan_connected", False):
                self.ScanFinished.connect(self._after_scan)
                self._scan_connected = True
            paths = [uri.toLocalFile() for uri in qurl_list]
            self._plan_dropped_folders(paths)
            request = {"paths": paths, "quiet": import_quietly, "prevent_image_seq": prevent_image_seq,
                       "transaction_id": transaction_id}
            from classes.worker_process import get_worker
            get_worker("media").submit(
                "scan", paths, on_done=lambda result, error, r=request: self.ScanFinished.emit((r, result, error)))
            return

        # Transaction — use caller's transaction_id when provided so the
        # caller can group file imports with subsequent operations (e.g.
        # clip creation on timeline drop) into a single undo step.
        owns_transaction = transaction_id is None
        if owns_transaction:
            transaction_id = str(uuid.uuid4())
        get_app().updates.transaction_id = transaction_id

        for uri in qurl_list:
            filepath = uri.toLocalFile()
            if not os.path.exists(filepath):
                continue
            if filepath.endswith(".osp") and os.path.isfile(filepath):
                # Auto load project passed as argument
                get_app().window.OpenProjectSignal.emit(filepath)
                return True
            if os.path.isdir(filepath):
                import_quietly = True
                log.info("Recursively importing {}".format(filepath))
                try:
                    found = []
                    for r, dirs, f in os.walk(filepath):
                        dirs.sort()
                        found.extend([os.path.join(r, p) for p in sorted(f)])
                    media_paths.extend(found)
                    planner = getattr(self, "_plan_folder_import", None)
                    if planner is not None:
                        planner(filepath, True, found)
                except OSError:
                    log.warning("Directory recursion failed", exc_info=1)
            elif os.path.isfile(filepath):
                media_paths.append(filepath)
        if not media_paths:
            if owns_transaction:
                get_app().updates.transaction_id = None
            return
        # Import all new media files
        # Preserve the incoming path order (selection/drop order) instead of
        # forcing filename sorting.
        log.debug("Importing file list: {}".format(media_paths))
        if background:
            self.import_files_async(media_paths, quiet=import_quietly, prevent_image_seq=prevent_image_seq,
                                    transaction_id=transaction_id)
        else:
            self.add_files(media_paths, quiet=import_quietly, prevent_image_seq=prevent_image_seq)
        if owns_transaction:
            get_app().updates.transaction_id = None

    def _after_scan(self, payload):
        """UI thread: the media worker listed the files; start the (also off-thread) import."""
        from classes.worker_process import WorkerError
        request, result, error = payload
        if error is not None:
            if isinstance(error, WorkerError) and error.unavailable:
                log.warning("Media worker unavailable (%s); listing the files in the editor process", error)
                self.process_urls([QUrl.fromLocalFile(p) for p in request["paths"]], request["quiet"],
                                  request["prevent_image_seq"], request["transaction_id"], background=False)
            else:
                log.warning("Could not list the files to import: %s", error)
            return
        files, projects, had_dir = result
        if projects:
            get_app().window.OpenProjectSignal.emit(projects[0])
            return
        if not files:
            return
        owns_transaction = request["transaction_id"] is None
        transaction_id = request["transaction_id"] or str(uuid.uuid4())
        get_app().updates.transaction_id = transaction_id
        log.debug("Importing file list: {}".format(files))
        self.import_files_async(files, quiet=request["quiet"] or had_dir,
                                prevent_image_seq=request["prevent_image_seq"], transaction_id=transaction_id)
        if owns_transaction:
            get_app().updates.transaction_id = None

    def update_file_thumbnail(self, file_id):
        """Update/re-generate the thumbnail of a specific file"""
        file = File.get(id=file_id)
        if not file:
            return
        path, filename = os.path.split(file.data["path"])
        name = file.data.get("name", filename)

        # Refresh thumbnail for updated file
        self.ignore_updates = True
        m = self.model

        if file_id in self.model_ids:
            # Look up stored index to ID column
            id_index = self.model_ids[file_id]
            if not id_index.isValid():
                return

            thumb_source, _, _ = self._thumbnail_source_for_file(file, clear_cache=True)
            thumb_icon = self._icon_from_thumbnail_source(thumb_source)

            # Update thumb for file
            thumb_index = id_index.sibling(id_index.row(), 0)
            item = m.itemFromIndex(thumb_index)
            item.setIcon(thumb_icon)
            item.setText(name)
            item.setToolTip(self._tooltip_for_file(file, name))
            item.setAccessibleText(name)

            # Update display name
            text_index = id_index.sibling(id_index.row(), 1)
            item = m.itemFromIndex(text_index)
            item.setText(name)

            # Emit signal when model is updated
            self.ModelRefreshed.emit()

        self.ignore_updates = False

    def selected_file_ids(self):
        """ Get a list of file IDs for all selected files """
        # Get the indexes for column 5 of all selected rows
        selected = self.selection_model.selectedRows(5)
        ids = []
        for idx in selected:
            file_id = idx.data()
            if not file_id or self._is_generation_placeholder(file_id):
                continue
            ids.append(file_id)
        return ids

    def selected_files(self):
        """ Get a list of File objects representing the current selection """
        files = []
        for id in self.selected_file_ids():
            files.append(File.get(id=id))
        return files

    def current_file_id(self):
        """ Get the file ID of the current files-view item, or the first selection """
        # Prefer selected rows first, since currentIndex can become stale when
        # switching between details/list views with separate selection models.
        selected_rows = self.selection_model.selectedRows(5)
        if selected_rows:
            selected_ids = set()
            for row_index in selected_rows:
                file_id = row_index.data()
                if file_id and not self._is_generation_placeholder(file_id):
                    selected_ids.add(file_id)

            current = self.selection_model.currentIndex()
            if current and current.isValid():
                current_id = current.sibling(current.row(), 5).data()
                if current_id and current_id in selected_ids:
                    return current_id
            for row_index in selected_rows:
                file_id = row_index.data()
                if file_id and not self._is_generation_placeholder(file_id):
                    return file_id

        cur = self.selection_model.currentIndex()
        if cur and cur.isValid():
            file_id = cur.sibling(cur.row(), 5).data()
            if file_id and not self._is_generation_placeholder(file_id):
                return file_id

    def current_file(self):
        """ Get the File object for the current files-view item, or the first selection """
        cur_id = self.current_file_id()
        if cur_id:
            return File.get(id=cur_id)
        else:
            return None

    def value_updated(self, item):
        """ Table cell change event - when tags are updated on a file"""
        if item.column() == 2:
            # Get updated tag value
            tags_value = item.data(0)
            f = self.current_file()
            if f:
                # Save tags to file object
                f.data["tags"] = tags_value
                f.save()

    def _sync_tree_to_list_selection(self, selected, deselected):
        """Sync selection from TreeView (proxy_model) to ListView (list_proxy_model)"""
        if self._syncing_selection:
            return
        self._syncing_selection = True
        try:
            # Map selected indexes from proxy_model to list_proxy_model
            list_selection = QItemSelection()
            first_list_index = QModelIndex()
            for index in self.selection_model.selectedRows(0):
                list_index = self.list_proxy_model.mapFromSource(index)
                if list_index.isValid():
                    list_selection.select(list_index, list_index)
                    if not first_list_index.isValid():
                        first_list_index = list_index
            self.list_selection_model.select(
                list_selection,
                QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows
            )
            if first_list_index.isValid():
                self.list_selection_model.setCurrentIndex(first_list_index, QItemSelectionModel.NoUpdate)
        finally:
            self._syncing_selection = False

    def _sync_list_to_tree_selection(self, selected, deselected):
        """Sync selection from ListView (list_proxy_model) to TreeView (proxy_model)"""
        if self._syncing_selection:
            return
        self._syncing_selection = True
        try:
            # Map selected indexes from list_proxy_model to proxy_model
            tree_selection = QItemSelection()
            first_tree_index = QModelIndex()
            for index in self.list_selection_model.selectedRows(0):
                tree_index = self.list_proxy_model.mapToSource(index)
                if tree_index.isValid():
                    tree_selection.select(tree_index, tree_index)
                    if not first_tree_index.isValid():
                        first_tree_index = tree_index
            self.selection_model.select(
                tree_selection,
                QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows
            )
            if first_tree_index.isValid():
                self.selection_model.setCurrentIndex(first_tree_index, QItemSelectionModel.NoUpdate)
        finally:
            self._syncing_selection = False

    def __init__(self, *args, generation_queue=None, proxy_service=None):
        self.generation_queue = generation_queue
        self.proxy_service = proxy_service

        # Add self as listener to project data updates
        # (undo/redo, as well as normal actions handled within this class all update the model)
        app = get_app()
        app.updates.add_listener(self)

        # Create standard model
        self.model = QStandardItemModel()
        self.model.setColumnCount(6)
        self.model_ids = {}
        self.ignore_updates = False
        self.ignore_image_sequence_paths = []
        self.import_manager = None  # created on first background import

        # Create proxy model (for sorting and filtering) - used by TreeView
        self.proxy_model = FileFilterProxyModel(parent=self)
        self.proxy_model.setDynamicSortFilter(True)
        self.proxy_model.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.proxy_model.setSortCaseSensitivity(Qt.CaseSensitive)
        self.proxy_model.setSourceModel(self.model)
        self.proxy_model.setSortLocaleAware(True)

        # Create single-column proxy for ListView (wraps proxy_model for accessibility)
        self.list_proxy_model = SingleColumnProxyModel()
        self.list_proxy_model.setSourceModel(self.proxy_model)

        # Connect data changed signal
        self.model.itemChanged.connect(self.value_updated)

        # Create selection models for each view
        self.selection_model = QItemSelectionModel(self.proxy_model)
        self.list_selection_model = QItemSelectionModel(self.list_proxy_model)

        # Sync selections between the two selection models
        self._syncing_selection = False
        self.selection_model.selectionChanged.connect(self._sync_tree_to_list_selection)
        self.list_selection_model.selectionChanged.connect(self._sync_list_to_tree_selection)

        # Connect signal
        app.window.FileUpdated.connect(self.update_file_thumbnail)
        app.window.refreshFilesSignal.connect(
            functools.partial(self.update_model, clear=False))
        if self.generation_queue:
            self.generation_queue.file_job_changed.connect(self._refresh_file_generation_display)
            self.generation_queue.queue_changed.connect(self._refresh_all_generation_displays)
            self.generation_queue.job_added.connect(self._on_generation_job_added)
            self.generation_queue.job_updated.connect(self._on_generation_job_updated)
            self.generation_queue.job_finished.connect(self._on_generation_job_finished)
            self.generation_queue.job_removed.connect(self._on_generation_job_removed)
        if self.proxy_service:
            self.proxy_service.file_job_changed.connect(self._refresh_file_generation_display)
            self.proxy_service.queue_changed.connect(self._refresh_all_generation_displays)

        # Call init for superclass QObject
        super().__init__(*args)

        # Attempt to load model testing interface, if requested
        # (will only succeed with Qt 5.11+)
        if info.MODEL_TEST:
            try:
                # Create model tester objects
                from qt_api import QAbstractItemModelTester
                self.model_tests = []
                for m in [self.proxy_model, self.model]:
                    self.model_tests.append(
                        QAbstractItemModelTester(
                            m, QAbstractItemModelTester.FailureReportingMode.Warning)
                    )
                log.info("Enabled {} model tests for emoji data".format(len(self.model_tests)))
            except ImportError:
                pass

    def _is_generation_placeholder(self, file_id):
        return str(file_id or "").startswith(self.PLACEHOLDER_PREFIX)

    def _placeholder_id_for_job(self, job_id):
        return "{}{}".format(self.PLACEHOLDER_PREFIX, str(job_id or ""))

    def _job_id_from_placeholder(self, file_id):
        file_id = str(file_id or "")
        if not self._is_generation_placeholder(file_id):
            return None
        return file_id[len(self.PLACEHOLDER_PREFIX):]

    def _placeholder_row_for_job(self, job_id):
        placeholder_id = self._placeholder_id_for_job(job_id)
        if placeholder_id not in self.model_ids:
            return None
        id_index = self.model_ids[placeholder_id]
        if not id_index.isValid():
            return None
        return id_index.row()

    def _generation_icon_for_job(self, job):
        icon_name = "tool-generate-sparkle.svg"
        try:
            app = get_app()
            window = getattr(app, "window", None)
            generation_service = getattr(window, "generation_service", None)
            if generation_service and isinstance(job, dict):
                template_id = str(job.get("template_id") or "").strip()
                template = generation_service.template_registry.get_template(template_id)
                if template:
                    resolved_icon = generation_service.icon_for_template(template)
                    if resolved_icon:
                        icon_name = resolved_icon
        except Exception:
            pass

        icon_path = os.path.join(info.PATH, "themes", "cosmic", "images", icon_name)
        if os.path.exists(icon_path):
            return QIcon(icon_path)

        emoji_icon_path = os.path.join(info.PATH, "emojis", "color", "svg", "2728.svg")
        if os.path.exists(emoji_icon_path):
            return QIcon(emoji_icon_path)
        return QIcon(":/icons/Humanity/actions/16/media-record.svg")

    def _add_generation_placeholder(self, job_id):
        job = self.generation_queue.get_job(job_id) if self.generation_queue else None
        if not job:
            return
        if job.get("source_file_id"):
            return

        placeholder_id = self._placeholder_id_for_job(job_id)
        if placeholder_id in self.model_ids and self.model_ids[placeholder_id].isValid():
            self._update_generation_placeholder(job_id)
            return

        name = str(job.get("name") or "generation")
        status = str(job.get("status") or "queued")
        progress = int(job.get("progress", 0))
        progress_detail = str(job.get("progress_detail") or "").strip()
        label = name
        if status == "running":
            label = "{} ({}%)".format(name, progress)
            if progress_detail:
                label = "{} [{}]".format(label, progress_detail)
        elif status == "queued":
            label = "{} (Queued)".format(name)
        elif status == "canceling":
            label = "{} (Canceling...)".format(name)

        row = []
        icon = self._generation_icon_for_job(job)
        flags = Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemNeverHasChildren

        col = QStandardItem(icon, label)
        col.setFlags(flags)
        row.append(col)

        col = QStandardItem(label)
        col.setFlags(flags)
        row.append(col)

        col = QStandardItem("generation")
        col.setFlags(flags)
        row.append(col)

        col = QStandardItem("generation_job")
        col.setFlags(flags)
        row.append(col)

        col = QStandardItem("")
        col.setFlags(flags)
        row.append(col)

        col = QStandardItem(placeholder_id)
        col.setFlags(flags)
        row.append(col)

        self.model.appendRow(row)
        self.model_ids[placeholder_id] = QPersistentModelIndex(row[5].index())
        self.ModelRefreshed.emit()

    def _update_generation_placeholder(self, job_id):
        row = self._placeholder_row_for_job(job_id)
        if row is None:
            self._add_generation_placeholder(job_id)
            return
        job = self.generation_queue.get_job(job_id) if self.generation_queue else None
        if not job:
            return

        name = str(job.get("name") or "generation")
        status = str(job.get("status") or "queued")
        progress = int(job.get("progress", 0))
        progress_detail = str(job.get("progress_detail") or "").strip()
        label = name
        if status == "running":
            label = "{} ({}%)".format(name, progress)
            if progress_detail:
                label = "{} [{}]".format(label, progress_detail)
        elif status == "queued":
            label = "{} (Queued)".format(name)
        elif status == "canceling":
            label = "{} (Canceling...)".format(name)

        self.model.item(row, 0).setIcon(self._generation_icon_for_job(job))
        self.model.item(row, 0).setText(label)
        self.model.item(row, 1).setText(label)
        left = self.model.index(row, 0)
        right = self.model.index(row, 1)
        self.model.dataChanged.emit(left, right, [Qt.DisplayRole, Qt.AccessibleTextRole])
        self.ModelRefreshed.emit()

    def _remove_generation_placeholder(self, job_id):
        placeholder_id = self._placeholder_id_for_job(job_id)
        if placeholder_id not in self.model_ids:
            return
        id_index = self.model_ids.get(placeholder_id)
        if not id_index or not id_index.isValid():
            self.model_ids.pop(placeholder_id, None)
            return
        row = id_index.row()
        self.model.removeRows(row, 1, id_index.parent())
        self.model.submit()
        self.model_ids.pop(placeholder_id, None)
        self.ModelRefreshed.emit()

    def _rebuild_generation_placeholders(self):
        if not self.generation_queue:
            return
        for job in list(self.generation_queue.jobs.values()):
            if job.get("source_file_id"):
                continue
            if job.get("status") in ("completed", "failed", "canceled"):
                self._remove_generation_placeholder(job.get("id"))
            else:
                self._add_generation_placeholder(job.get("id"))

    def _on_generation_job_added(self, job_id, source_file_id):
        if source_file_id:
            return
        self._add_generation_placeholder(job_id)

    def _on_generation_job_updated(self, job_id, status, progress):
        job = self.generation_queue.get_job(job_id) if self.generation_queue else None
        if not job or job.get("source_file_id"):
            return
        if status in ("completed", "failed", "canceled"):
            self._remove_generation_placeholder(job_id)
        else:
            self._update_generation_placeholder(job_id)

    def _on_generation_job_finished(self, job_id, status):
        job = self.generation_queue.get_job(job_id) if self.generation_queue else None
        if not job or job.get("source_file_id"):
            return
        self._remove_generation_placeholder(job_id)

    def _on_generation_job_removed(self, job_id):
        self._remove_generation_placeholder(job_id)

    def _refresh_file_generation_display(self, file_id):
        file_id = str(file_id or "")
        if not file_id:
            return
        if file_id not in self.model_ids:
            return
        id_index = self.model_ids[file_id]
        if not id_index.isValid():
            return
        row = id_index.row()
        file_obj = File.get(id=file_id)
        if file_obj:
            _, filename = os.path.split(file_obj.data["path"])
            name = file_obj.data.get("name", filename)
            self.model.item(row, 0).setToolTip(self._tooltip_for_file(file_obj, name))
        left = self.model.index(row, 0)
        right = self.model.index(row, 0)
        self.model.dataChanged.emit(left, right, [Qt.DisplayRole, Qt.AccessibleTextRole])
        self.ModelRefreshed.emit()

    def _refresh_all_generation_displays(self):
        if self.model.rowCount() < 1:
            return
        left = self.model.index(0, 0)
        right = self.model.index(self.model.rowCount() - 1, 0)
        self.model.dataChanged.emit(left, right, [Qt.DisplayRole, Qt.AccessibleTextRole])
        self.ModelRefreshed.emit()
