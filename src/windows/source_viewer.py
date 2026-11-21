"""
 @file
 @brief Source viewer: watch a project file next to the timeline viewer before it goes on the timeline

 Double-click a file in Project Files (video, audio or a picture; or right-click > Preview File) and it opens here, beside the main viewer,
 with its own player: play it, scrub the ruler, mark Start and End (I / O or the Set buttons). Then

 * Put on Timeline places that part at the playhead, on the selected track (or the nearest track that takes it);
 * Create saves that part as its own item in Project Files (a split file you can reuse and drag anywhere).

 Watching a source is lighter than playing the timeline: only that one file is decoded, so it plays smoothly even when
 the edit is heavy. The panel's player is the Split File dialog's, embedded; closing the panel stops it.
"""

import copy
import json

import openshot

from qt_api import Qt, QTimer, QtWidgets

from classes.app import get_app
from classes.logger import log
from classes.query import Clip, File, Track


class SourceViewer(QtWidgets.QDockWidget):
    def __init__(self, window):
        _ = get_app()._tr
        super().__init__(_("Source"), window)
        self.window = window
        self.setObjectName("dockSource")
        self.setAllowedAreas(Qt.AllDockWidgetAreas)
        self.cutting = None
        body = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(body)
        col.setContentsMargins(4, 4, 4, 4)
        col.setSpacing(6)
        self.empty = QtWidgets.QLabel(_("Double-click a file in Project Files to watch it here. Mark a Start and End "
                                        "(I and O), then put that part on the timeline or save it as its own clip."))
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setEnabled(False)
        col.addWidget(self.empty, 1)
        self.holder = QtWidgets.QVBoxLayout()
        self.holder.setContentsMargins(0, 0, 0, 0)
        col.addLayout(self.holder, 100)
        row = QtWidgets.QHBoxLayout()
        self.status = QtWidgets.QLabel()
        self.status.setEnabled(False)
        row.addWidget(self.status, 1)
        self.put = QtWidgets.QPushButton(_("Put on Timeline"))
        self.put.setObjectName("acceptButton")
        self.put.setToolTip(_("Place the marked part at the playhead, on the selected track"))
        self.put.clicked.connect(self.put_on_timeline)
        self.put.setEnabled(False)
        row.addWidget(self.put)
        col.addLayout(row)
        self.setWidget(body)
        self.visibilityChanged.connect(self._visibility)

    # ------------------------------------------------------------------ showing a file
    def show_file(self, file):
        if file is None:
            return
        if self.cutting is not None and getattr(self.cutting, "file", None) is not None \
                and self.cutting.file.id == file.id:
            self._place()
            return
        self.close_source()
        from windows.cutting import Cutting
        try:
            cutting = Cutting(file, preview=False)
        except Exception:    # pylint: disable=broad-except
            log.error("Could not open the source viewer for %s", file.id, exc_info=True)
            return
        if not getattr(cutting, "initialized", False):
            return
        cutting.setWindowFlags(Qt.Widget)
        cutting.setSizeGripEnabled(False)
        # Its Close button closes the source here, not a window
        try:
            cutting.buttonBox.rejected.disconnect()
        except (TypeError, RuntimeError):
            pass
        cutting.buttonBox.rejected.connect(self.close_source)
        cutting.finished.connect(cutting.deleteLater)
        self.holder.addWidget(cutting)
        cutting.show()
        self.cutting = cutting
        self.empty.hide()
        self.put.setEnabled(True)
        self.status.setText(file.data.get("name") or "")
        self._place()

    def _place(self):
        """Dock beside the main viewer (half and half) the first time, then just bring it forward."""
        window = self.window
        if window.dockWidgetArea(self) == Qt.NoDockWidgetArea or not self.isVisible():
            video = getattr(window, "dockVideo", None)
            window.addDockWidget(Qt.TopDockWidgetArea, self)
            if video is not None and video.isVisible():
                window.splitDockWidget(video, self, Qt.Horizontal)
                width = max(400, video.width())
                QTimer.singleShot(0, lambda: window.resizeDocks([video, self], [width // 2, width // 2],
                                                                Qt.Horizontal))
        self.show()
        self.raise_()

    def close_source(self):
        cutting, self.cutting = self.cutting, None
        if cutting is not None:
            try:
                self.holder.removeWidget(cutting)
                cutting.reject()     # stops its player; deletes itself when finished
            except RuntimeError:
                pass
        self.empty.show()
        self.put.setEnabled(False)
        self.status.setText("")

    def _visibility(self, visible):
        if not visible and self.cutting is not None and not self.window.isMinimized():
            # closed or hidden by a workspace change: free the player
            QTimer.singleShot(0, lambda: (not self.isVisible()) and self.close_source())

    # ------------------------------------------------------------------ to the timeline
    def _target_layer(self, clip_data):
        window = self.window
        layer = None
        for track_id in list(getattr(window, "selected_tracks", []) or []):
            track = Track.get(id=track_id)
            if track is not None:
                layer = int(track.data.get("number", 0))
                break
        if layer is None:
            layers = sorted(int(l.get("number", 0)) for l in get_app().project.get("layers") or [])
            layer = layers[-1] if layers else 1
        from windows import track_types
        return track_types.route(clip_data, layer)

    def put_on_timeline(self):
        cutting = self.cutting
        if cutting is None:
            return
        app = get_app()
        file = File.get(id=cutting.file.id)
        if file is None:
            return
        fps = float(cutting.fps or 30.0)
        start = max(0.0, (int(cutting.start_frame) - 1) / fps)
        end = max(start + 1.0 / fps, int(cutting.end_frame) / fps)
        if file.data.get("media_type") == "image":
            # a still picture: the usual picture length (Preferences > Default image length)
            try:
                length = float(app.get_settings().get("default-image-length") or 10.0)
            except (TypeError, ValueError):
                length = 10.0
            start, end = 0.0, max(1.0 / fps, length)
        try:
            native = openshot.Clip(file.absolute_path())
            try:
                data = json.loads(native.Json())
            finally:
                native.Close()
        except Exception:    # pylint: disable=broad-except
            log.error("Could not read %s for the timeline", file.id, exc_info=True)
            return
        project_fps = app.project.get("fps") or {"num": 30, "den": 1}
        frame = max(1, int(getattr(self.window.preview_thread, "current_frame", 1) or 1))
        position = (frame - 1) * float(project_fps["den"]) / float(project_fps["num"])
        data.update(file_id=file.id, reader=copy.deepcopy(file.data), position=round(position, 6),
                    start=start, end=end, duration=end - start)
        data["layer"] = self._target_layer(data)
        data.pop("id", None)
        clip = Clip()
        clip.data = data
        clip.save()
        try:
            self.window.addSelection(clip.id, "clip", clear_existing=True)
            self.window.refreshFrameSignal.emit()    # the viewer shows the new clip under the playhead
        except Exception:    # pylint: disable=broad-except
            pass
        self.status.setText(app._tr("Placed %.2f s at %.2f s") % (end - start, position))


def show_file(window, file):
    """Open a project file in the source viewer (created the first time)."""
    viewer = getattr(window, "source_viewer", None)
    if viewer is None:
        viewer = window.source_viewer = SourceViewer(window)
    viewer.show_file(file)
    return viewer
