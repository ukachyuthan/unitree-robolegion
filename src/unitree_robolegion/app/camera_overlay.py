"""A native, draggable camera overlay for the robot's RTSP stream.

Why this exists: the Go2 front camera streams H.264 over WebRTC, but the
QtWebEngine build bundled with PySide6 ships without the proprietary H.264
decoder — so the Control UI's in-page camera bubble negotiates the track but
renders nothing. So we decode the robot's RTSP mirror
(go2_videohub_rtsp_server, rtsp://<ip>:8551/video) ourselves and float the
picture over the web view. The web view keeps driving and the LiDAR/voxel map.

PyAV rather than QMediaPlayer: Qt 6.7 always asks for RTP over UDP and has no
option for it, and every packet lost on WiFi smears the picture until the next
keyframe. RTP over TCP resends lost packets.

The overlay is a native window so that it stacks above the QWebEngineView (also
native) on X11.
"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QPoint, QRect, QTimer, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)


class _Stream(threading.Thread):
    """Decodes one RTSP session. Keeps only the newest frame, so a slow UI never builds up delay."""

    def __init__(self, url: str, on_frame, on_end):
        super().__init__(daemon=True, name="camera-rtsp")
        self._url, self._on_frame, self._on_end = url, on_frame, on_end
        self._halt = threading.Event()
        self._lock = threading.Lock()
        self._latest: QImage | None = None

    def halt(self) -> None:
        self._halt.set()

    def take(self) -> QImage | None:
        with self._lock:
            img, self._latest = self._latest, None
        return img

    def run(self) -> None:
        why = "stream ended"
        try:
            import av
            with av.open(self._url, timeout=(5.0, 3.0), options={
                    "rtsp_transport": "tcp", "fflags": "nobuffer", "flags": "low_delay"}) as c:
                for f in c.decode(video=0):
                    if self._halt.is_set():
                        break
                    a = f.to_ndarray(format="rgb24")
                    img = QImage(a.data, f.width, f.height, a.strides[0], QImage.Format_RGB888).copy()
                    with self._lock:
                        fresh, self._latest = self._latest is None, img
                    if fresh:  # otherwise the UI has a wake-up pending already
                        self._on_frame()
        except Exception as e:  # any failure = show it and let the overlay retry
            why = str(e) or type(e).__name__
        if not self._halt.is_set():
            try:
                self._on_end(self, why)
            except RuntimeError:  # overlay already destroyed (app closing)
                pass


class _Picture(QWidget):
    """Paints the newest frame, letterboxed."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._img: QImage | None = None

    def show_image(self, img: QImage | None) -> None:
        self._img = img
        self.update()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.black)
        if self._img is not None:
            size = self._img.size().scaled(self.size(), Qt.KeepAspectRatio)
            box = QRect(0, 0, size.width(), size.height())
            box.moveCenter(self.rect().center())
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(box, self._img)


class CameraOverlay(QFrame):
    """Frameless, draggable RTSP camera panel. Parent it to the main window and
    call `show_stream()` / `hide_stream()`; it positions itself and starts or
    stops the player to match."""

    closed = Signal()
    _frame = Signal()
    _ended = Signal(object, str)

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

        self.video = _Picture(self)
        root.addWidget(self.video, 1)

        self.status = QLabel("Connecting to camera…", self.video)
        self.status.setObjectName("camStatus")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        # emitted from the stream thread, delivered on the UI thread
        self._stream: _Stream | None = None
        self._frame.connect(self._show_frame, Qt.QueuedConnection)
        self._ended.connect(self._on_ended, Qt.QueuedConnection)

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
        self._stop()
        self.status.setText("Connecting to camera…")
        self.status.setVisible(True)
        self._stream = _Stream(self._url, self._frame.emit, self._ended.emit)
        self._stream.start()

    def _stop(self) -> None:
        self._retry.stop()
        if self._stream is not None:
            self._stream.halt()  # exits at its next frame, or its 3 s read timeout
            self._stream = None
        self.video.show_image(None)

    def _restart(self) -> None:
        if self.isVisible():
            self._start()

    def _show_frame(self) -> None:
        img = self._stream.take() if self._stream is not None else None
        if img is not None:
            self.status.setVisible(False)
            self.video.show_image(img)

    def _on_ended(self, stream, why: str) -> None:
        if stream is not self._stream or not self.isVisible():
            return
        self.video.show_image(None)
        self.status.setText(f"Camera stream lost — retrying…\n{why}")
        self.status.setVisible(True)
        self._retry.start(1500)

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
