"""A small floating player that stays on top of other windows. Drag it anywhere."""
from PySide6.QtCore import QPoint, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget


class MiniPlayer(QWidget):
    def __init__(self, window):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.window = window
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(340, 84)
        self._drag_from: QPoint | None = None

        self.cover = QLabel()
        self.cover.setFixedSize(60, 60)
        self.title = QLabel("Nothing playing")
        self.title.setStyleSheet("font-weight: 600;")
        self.artist = QLabel("")
        self.artist.setObjectName("muted")
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addStretch(1)
        text.addWidget(self.title)
        text.addWidget(self.artist)
        text.addStretch(1)

        def tool(icon_name, slot, tip):
            from .app import themed_icon_name
            btn = QToolButton()
            btn.setIcon(themed_icon_name(icon_name))
            btn.setIconSize(QSize(20, 20))
            btn.setToolTip(tip)
            btn.clicked.connect(slot)
            return btn

        self.play_btn = tool("media-playback-start", window.toggle_play, "Play / pause")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 12, 8, 12)
        layout.addWidget(self.cover)
        layout.addSpacing(6)
        layout.addLayout(text, 1)
        layout.addWidget(tool("media-skip-backward", lambda: window.step(-1), "Previous"))
        layout.addWidget(self.play_btn)
        layout.addWidget(tool("media-skip-forward", lambda: window.step(1), "Next"))
        layout.addWidget(tool("window-close", self.hide, "Close mini player"))

    def update_song(self, song, cover_pixmap):
        self.cover.setPixmap(cover_pixmap)
        metrics = self.title.fontMetrics()
        self.title.setText(metrics.elidedText(song.title, Qt.ElideRight, 150))
        self.artist.setText(metrics.elidedText(song.artist, Qt.ElideRight, 150))

    def update_state(self, playing: bool):
        from .app import themed_icon_name
        self.play_btn.setIcon(themed_icon_name("media-playback-pause" if playing else "media-playback-start"))

    def paintEvent(self, event):
        lk = self.window.current_look()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 16, 16)
        tint = QColor(lk["tint"])
        tint.setAlphaF(max(lk["opacity"], 85) / 100)
        p.fillPath(path, tint)
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            handle = self.windowHandle()
            if handle and handle.startSystemMove():  # Wayland: let KDE move the window
                return
            self._drag_from = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_from is not None:
            self.move(event.globalPosition().toPoint() - self._drag_from)

    def mouseReleaseEvent(self, event):
        self._drag_from = None
