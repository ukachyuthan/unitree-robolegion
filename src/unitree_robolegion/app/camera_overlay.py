"""A native, draggable camera overlay for the robot's RTSP stream.

Why this exists: the Go2 front camera streams H.264 over WebRTC, but the
QtWebEngine build bundled with PySide6 ships without the proprietary H.264
decoder — so the Control UI's in-page camera bubble negotiates the track but
renders nothing. QtMultimedia's FFmpeg backend *does* decode H.264, so we play
the robot's RTSP mirror (go2_videohub_rtsp_server, rtsp://<ip>:8551/video) in a
native QVideoWidget floated over the web view. The web view keeps driving and
the LiDAR/voxel map; this gives you the picture.

A QVideoWidget is a native-window surface, so raising it stacks it above the
QWebEngineView (also native) reliably on X11 — a normal painted widget would be
hidden behind the web view's surface.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QPoint, QUrl, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget


class CameraOverlay(QFrame):
    """Frameless, draggable RTSP camera panel. Parent it to the main window and
    call `show_stream()` / `hide_stream()`; it positions itself and starts or
    stops the player to match."""

    closed = Signal()

    SMALL = (420, 266)
    LARGE = (760, 470)

    def __init__(self, parent: QWidget, rtsp_url: str):
        super().__init__(parent)
        self._url = rtsp_url
        self._expanded = False
        self._drag_from: QPoint | None = None
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.timeout.connect(self._restart)

        self.setObjectName("cameraOverlay")
        self.setFrameShape(QFrame.NoFrame)
        # Native window so it composites above the QWebEngineView surface.
        self.setAttribute(Qt.WA_NativeWindow, True)
        self.setStyleSheet(
            "#cameraOverlay{background:#0b0d10;border:1px solid #2a2f3a;border-radius:8px;}"
            "#camHeader{background:#141820;}"
            "#camTitle{color:#c9d2e3;font-size:12px;}"
            "#camHeader QPushButton{background:transparent;color:#9aa6bd;border:none;"
            "padding:2px 8px;font-size:13px;}"
            "#camHeader QPushButton:hover{color:#fff;}"
            "#camStatus{color:#6b7484;font-size:12px;}")

        root = QVBoxLayout(self)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)

        header = QFrame()
        header.setObjectName("camHeader")
        header.setFixedHeight(26)
        header.setCursor(Qt.SizeAllCursor)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(8, 0, 4, 0)
        hl.setSpacing(2)
        title = QLabel("Camera")
        title.setObjectName("camTitle")
        hl.addWidget(title)
        hl.addStretch(1)
        self.size_b = QPushButton("⤢")
        self.size_b.setToolTip("Toggle size")
        self.size_b.setCursor(Qt.PointingHandCursor)
        self.size_b.clicked.connect(self._toggle_size)
        close_b = QPushButton("✕")
        close_b.setToolTip("Hide camera")
        close_b.setCursor(Qt.PointingHandCursor)
        close_b.clicked.connect(self._on_close)
        hl.addWidget(self.size_b)
        hl.addWidget(close_b)
        self._header = header
        root.addWidget(header)

        self.video = QVideoWidget(self)
        self.video.setStyleSheet("background:#000;")
        root.addWidget(self.video, 1)

        self.status = QLabel("Connecting to camera…", self.video)
        self.status.setObjectName("camStatus")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self.player = QMediaPlayer(self)
        self.player.setVideoOutput(self.video)
        self.player.errorOccurred.connect(self._on_error)
        self.player.mediaStatusChanged.connect(self._on_status)

        self.resize(*self.SMALL)
        self.hide()

    # --- public ------------------------------------------------------------
    def set_url(self, rtsp_url: str) -> None:
        self._url = rtsp_url

    def show_stream(self) -> None:
        self._reposition()
        self.show()
        self.raise_()
        self._start()

    def hide_stream(self) -> None:
        self._stop()
        self.hide()

    def toggle(self) -> bool:
        if self.isVisible():
            self.hide_stream()
            return False
        self.show_stream()
        return True

    # --- player lifecycle --------------------------------------------------
    def _start(self) -> None:
        self.status.setText("Connecting to camera…")
        self.status.setVisible(True)
        self.player.setSource(QUrl(self._url))
        self.player.play()

    def _stop(self) -> None:
        self._retry.stop()
        self.player.stop()
        self.player.setSource(QUrl())

    def _restart(self) -> None:
        if self.isVisible():
            self.player.setSource(QUrl())
            self._start()

    def _on_status(self, st) -> None:
        if st in (QMediaPlayer.MediaStatus.BufferedMedia,
                  QMediaPlayer.MediaStatus.BufferingMedia):
            self.status.setVisible(False)
        elif st == QMediaPlayer.MediaStatus.EndOfMedia and self.isVisible():
            # RTSP dropped — retry shortly.
            self._retry.start(1500)

    def _on_error(self, err, msg: str) -> None:
        if err == QMediaPlayer.Error.NoError:
            return
        self.status.setText(f"Camera stream error — retrying…\n{msg}")
        self.status.setVisible(True)
        if self.isVisible():
            self._retry.start(2000)

    # --- geometry / drag ---------------------------------------------------
    def _toggle_size(self) -> None:
        self._expanded = not self._expanded
        self.resize(*(self.LARGE if self._expanded else self.SMALL))
        self._clamp()

    def _reposition(self) -> None:
        # Default: top-right of the parent, clear of the toolbar.
        p = self.parentWidget()
        if p is not None:
            self.move(max(8, p.width() - self.width() - 16), 60)
        self._clamp()

    def _clamp(self) -> None:
        p = self.parentWidget()
        if p is None:
            return
        x = min(max(0, self.x()), max(0, p.width() - self.width()))
        y = min(max(0, self.y()), max(0, p.height() - self.height()))
        self.move(x, y)

    def resizeEvent(self, e):  # noqa: N802 - Qt signature
        super().resizeEvent(e)
        self.status.setGeometry(self.video.rect())

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and self._header.geometry().contains(e.position().toPoint()):
            self._drag_from = e.globalPosition().toPoint() - self.pos()
            e.accept()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag_from is not None:
            self.move(e.globalPosition().toPoint() - self._drag_from)
            self._clamp()
            e.accept()

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag_from = None

    def _on_close(self) -> None:
        self.hide_stream()
        self.closed.emit()
