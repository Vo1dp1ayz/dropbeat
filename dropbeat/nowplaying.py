"""Big cover mode: the song's cover large, its blurred colors behind, and lyrics that scroll along with the song."""
from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import theme


class LyricsView(QWidget):
    """Synced lyrics: the line being sung sits in the middle, bright; click a line to jump there.
    Plain lyrics (no timings): just scroll with the mouse wheel."""
    seek = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lines: list[tuple[int, str]] = []
        self.synced = False
        self.message = ""
        self.current = -1
        self._offset = 0.0  # scroll position in pixels
        self._layout: list[tuple[float, float]] = []  # (top, height) of each line
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(450)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._set_offset)
        self.setMinimumWidth(320)
        self.setCursor(Qt.PointingHandCursor)

    def _fonts(self):
        big = QFont(self.font())
        big.setPixelSize(24)
        big.setWeight(QFont.Bold)
        return big

    def set_message(self, text: str):
        self.lines, self.synced, self.message, self.current = [], False, text, -1
        self._offset = 0
        self._relayout()
        self.update()

    def set_lyrics(self, data: dict):
        if data.get("synced"):
            self.lines, self.synced = [(ms, t or "♪") for ms, t in data["synced"]], True
        else:
            self.lines, self.synced = [(0, t) for t in data.get("plain", "").splitlines()], False
        self.message, self.current, self._offset = "", -1, 0.0
        self._relayout()
        self.update()

    def _relayout(self):
        fm = QFontMetrics(self._fonts())
        width = max(100, self.width() - 40)
        y, self._layout = 0.0, []
        for _, text in self.lines:
            h = fm.boundingRect(0, 0, width, 10000, Qt.TextWordWrap, text or " ").height()
            self._layout.append((y, h))
            y += h + fm.height() * 0.75

    def resizeEvent(self, event):
        self._relayout()
        self._scroll_to_current(animate=False)

    def set_position(self, ms: int):
        if not self.synced or not self.lines:
            return
        idx = -1
        for i, (t, _) in enumerate(self.lines):
            if t <= ms + 150:
                idx = i
            else:
                break
        if idx != self.current:
            self.current = idx
            self._scroll_to_current()
            self.update()

    def _scroll_to_current(self, animate=True):
        if not self.synced or not self._layout:
            return
        top, h = self._layout[max(0, self.current)]
        target = top + h / 2 - self.height() * 0.42
        if animate:
            self._anim.stop()
            self._anim.setStartValue(float(self._offset))
            self._anim.setEndValue(float(target))
            self._anim.start()
        else:
            self._set_offset(target)

    def _set_offset(self, v):
        self._offset = float(v)
        self.update()

    def wheelEvent(self, event):
        if not self.synced and self._layout:
            last_top, last_h = self._layout[-1]
            self._offset = max(0.0, min(last_top + last_h - self.height() * 0.5, self._offset - event.angleDelta().y() * 0.6))
            self.update()

    def mousePressEvent(self, event):
        if not self.synced:
            return
        y = event.position().y() + self._offset
        for i, (top, h) in enumerate(self._layout):
            if top <= y <= top + h:
                self.seek.emit(self.lines[i][0])
                return

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        text_color = self.palette().color(self.foregroundRole())
        if self.message:
            dim = QColor(text_color)
            dim.setAlphaF(0.55)
            p.setPen(dim)
            p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self.message)
            return
        p.setFont(self._fonts())
        width = self.width() - 40
        for i, ((_, text), (top, h)) in enumerate(zip(self.lines, self._layout)):
            y = top - self._offset
            if y + h < -40 or y > self.height() + 40:
                continue
            c = QColor(text_color)
            if self.synced:
                distance = abs(i - self.current) if self.current >= 0 else 3
                alpha = 1.0 if distance == 0 else max(0.2, 0.45 - 0.06 * distance)
            else:
                alpha = 0.85
            # fade lines out softly near the top and bottom edges
            edge = min(y + h / 2, self.height() - (y + h / 2)) / (self.height() * 0.15)
            c.setAlphaF(alpha * max(0.0, min(1.0, edge)))
            p.setPen(c)
            p.drawText(QRectF(20, y, width, h), Qt.AlignLeft | Qt.TextWordWrap, text)


class CoverArt(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.pm: QPixmap | None = None
        self.setMinimumSize(220, 220)

    def set_pixmap(self, pm: QPixmap | None):
        self.pm = pm
        self.update()

    def paintEvent(self, event):
        side = min(self.width(), self.height())
        r = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(r, side * 0.06, side * 0.06)
        p.setClipPath(path)
        if self.pm and not self.pm.isNull():
            p.drawPixmap(r.toRect(), self.pm)
        else:
            p.fillRect(r, QColor(255, 255, 255, 25))


class NowPlayingView(QWidget):
    """The whole big-cover page."""
    back = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.background: QPixmap | None = None
        back = QPushButton("←  Back")
        back.setObjectName("ghost")
        back.clicked.connect(self.back.emit)
        self.cover = CoverArt()
        self.title = QLabel("Nothing playing")
        self.title.setObjectName("npTitle")
        self.title.setWordWrap(True)
        self.artist = QLabel("")
        self.artist.setObjectName("npArtist")
        self.artist.setWordWrap(True)
        self.lyrics = LyricsView()

        left = QVBoxLayout()
        left.addWidget(back, 0, Qt.AlignLeft)
        left.addSpacing(10)
        left.addWidget(self.cover, 1)
        left.addSpacing(14)
        left.addWidget(self.title)
        left.addWidget(self.artist)
        left.addStretch(0)
        row = QHBoxLayout(self)
        row.setContentsMargins(28, 10, 28, 10)
        row.setSpacing(36)
        row.addLayout(left, 5)
        row.addWidget(self.lyrics, 6)

    def set_song(self, song, cover_bytes: bytes | None):
        pm = QPixmap()
        if not (cover_bytes and pm.loadFromData(cover_bytes)):
            pm = None
        self.cover.set_pixmap(pm)
        self.background = theme.blurred(pm, pm.size(), 30) if pm else None
        self.title.setText(song.title)
        self.artist.setText(song.artist)
        self.update()

    def paintEvent(self, event):
        if not self.background:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setOpacity(0.35)  # the cover's colors glow softly through the glass
        scaled = self.background.scaled(self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        x, y = (scaled.width() - self.width()) // 2, (scaled.height() - self.height()) // 2
        p.drawPixmap(QPointF(0, 0), scaled, QRectF(x, y, self.width(), self.height()))
