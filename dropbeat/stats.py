"""Listening stats: how long you listen, and your most played songs and artists. Kept only on this computer."""
import datetime as dt
import json
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)

from . import config, theme

FILE = config.CONFIG_DIR / "stats.json"
PLAY_AFTER_S = 30  # a song counts as "played" after 30 seconds (or half the song, if it's short)


class Stats:
    def __init__(self):
        try:
            self.data = json.loads(FILE.read_text())
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("plays", {})
        self.data.setdefault("seconds", {})
        self.data.setdefault("days", {})
        self.dirty = False

    def listen(self, path: Path, seconds: float):
        key, today = str(path), dt.date.today().isoformat()
        self.data["seconds"][key] = self.data["seconds"].get(key, 0) + seconds
        self.data["days"][today] = self.data["days"].get(today, 0) + seconds
        self.dirty = True

    def count_play(self, path: Path):
        key = str(path)
        self.data["plays"][key] = self.data["plays"].get(key, 0) + 1
        self.dirty = True

    def plays(self, path: Path) -> int:
        return self.data["plays"].get(str(path), 0)

    def save(self):
        if self.dirty:
            FILE.parent.mkdir(parents=True, exist_ok=True)
            FILE.write_text(json.dumps(self.data))
            self.dirty = False

    def reset(self):
        self.data = {"plays": {}, "seconds": {}, "days": {}}
        self.dirty = True
        self.save()

    def week(self) -> list[tuple[str, float]]:
        """(weekday letter, seconds) for the last 7 days, oldest first."""
        today = dt.date.today()
        days = [today - dt.timedelta(days=i) for i in range(6, -1, -1)]
        return [(d.strftime("%a")[:3], self.data["days"].get(d.isoformat(), 0)) for d in days]


def fmt_duration(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 60:
        return f"{m} min"
    return f"{m // 60} h {m % 60} min"


class WeekChart(QWidget):
    def __init__(self, week, accent: QColor, parent=None):
        super().__init__(parent)
        self.week, self.accent = week, accent
        self.setMinimumHeight(130)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        text = self.palette().color(self.foregroundRole())
        top = max([s for _, s in self.week] + [60])
        n = len(self.week)
        slot = self.width() / n
        bar_w = min(26, slot * 0.5)
        chart_h = self.height() - 24
        for i, (day, secs) in enumerate(self.week):
            x = i * slot + (slot - bar_w) / 2
            track = QColor(text)
            track.setAlphaF(0.08)
            p.setPen(Qt.NoPen)
            p.setBrush(track)
            p.drawRoundedRect(QRectF(x, 0, bar_w, chart_h), bar_w / 2, bar_w / 2)
            h = max(bar_w if secs else 0, chart_h * secs / top)
            if h:
                c = QColor(self.accent)
                c.setAlphaF(1.0 if i == n - 1 else 0.7)
                p.setBrush(c)
                p.drawRoundedRect(QRectF(x, chart_h - h, bar_w, h), bar_w / 2, bar_w / 2)
            label = QColor(text)
            label.setAlphaF(0.55)
            p.setPen(label)
            p.drawText(QRectF(i * slot, chart_h + 4, slot, 20), Qt.AlignCenter, "Today" if i == n - 1 else day)


class StatsWindow(QDialog):
    def __init__(self, stats: Stats, by_path: dict, cover_pixmap, look: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Your stats")
        self.setObjectName("eqWindow")  # same see-through style as the equalizer
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMinimumWidth(620)
        self.stats = stats
        backdrop = theme.Backdrop()
        backdrop.set_look(look)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(backdrop)
        layout = QVBoxLayout(backdrop)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(14)

        title = QLabel("Your stats")
        title.setObjectName("title")
        reset = QPushButton("Reset")
        reset.setObjectName("ghost")
        reset.clicked.connect(self._reset)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(reset)
        layout.addLayout(head)

        week = stats.week()
        total_week = sum(s for _, s in week)
        total_all = sum(stats.data["days"].values())
        plays_all = sum(stats.data["plays"].values())
        tiles = QHBoxLayout()
        for big, small in ((fmt_duration(total_week), "this week"), (fmt_duration(total_all), "all time"),
                           (str(plays_all), "songs played")):
            box = QVBoxLayout()
            b = QLabel(big)
            b.setObjectName("statBig")
            s = QLabel(small)
            s.setObjectName("muted")
            box.addWidget(b)
            box.addWidget(s)
            tiles.addLayout(box)
        layout.addLayout(tiles)
        layout.addWidget(WeekChart(week, QColor(look["accent"])))

        # top songs and artists
        ranked = sorted(((n, p) for p, n in stats.data["plays"].items() if p in by_path), reverse=True)[:8]
        artists: dict[str, int] = {}
        for p, n in stats.data["plays"].items():
            song = by_path.get(p)
            if song and song.artist:
                for a in [x.strip() for x in song.artist.split(",")][:1]:
                    artists[a] = artists.get(a, 0) + n
        cols = QHBoxLayout()
        cols.setSpacing(30)
        songs_col, artists_col = QGridLayout(), QVBoxLayout()
        songs_col.setHorizontalSpacing(10)
        songs_col.setVerticalSpacing(6)
        songs_col.setColumnStretch(1, 1)
        h1 = QLabel("MOST PLAYED")
        h1.setObjectName("section")
        songs_col.addWidget(h1, 0, 0, 1, 3)
        if not ranked:
            empty = QLabel("Play some songs and they'll show up here.")
            empty.setObjectName("muted")
            songs_col.addWidget(empty, 1, 0, 1, 3)
        for row, (n, p) in enumerate(ranked, 1):
            song = by_path[p]
            cover = QLabel()
            cover.setPixmap(cover_pixmap(song, 34))
            name = QLabel(f"<b>{_esc(song.title)}</b><br><span style='opacity:.6'>{_esc(song.artist)}</span>")
            count = QLabel(f"{n} play{'s' if n != 1 else ''}")
            count.setObjectName("muted")
            songs_col.addWidget(cover, row, 0)
            songs_col.addWidget(name, row, 1)
            songs_col.addWidget(count, row, 2, Qt.AlignRight)
        h2 = QLabel("TOP ARTISTS")
        h2.setObjectName("section")
        artists_col.addWidget(h2)
        for a, n in sorted(artists.items(), key=lambda x: -x[1])[:8]:
            line = QLabel(f"{_esc(a)}  <span style='color:gray'>· {n}</span>")
            artists_col.addWidget(line)
        artists_col.addStretch(1)
        cols.addLayout(songs_col, 3)
        cols.addLayout(artists_col, 2)
        layout.addLayout(cols)

    def _reset(self):
        if QMessageBox.question(self, "Reset stats", "Clear all your listening stats? This can't be undone.") \
                == QMessageBox.Yes:
            self.stats.reset()
            self.accept()


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
