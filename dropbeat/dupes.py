"""Finds the same song saved more than once: the same YouTube video twice, or the same title and artist
from different uploads (like the music video and the audio-only version)."""
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from . import theme

_ID = re.compile(r"\[([\w-]{11})\]\.mp3$")


def _norm(text: str) -> str:
    t = text.lower()
    t = re.sub(r"[\(\[][^)\]]*[\)\]]", "", t)       # drop (Official Video), [Lyrics], (feat. …)
    t = re.sub(r"\s+(feat\.?|ft\.?)\s.*$", "", t)
    return re.sub(r"[^a-z0-9]+", "", t)


def find(songs_by_playlist: dict) -> list[list]:
    """Groups of 2 or more Song objects that are the same song."""
    all_songs = [s for songs in songs_by_playlist.values() for s in songs]
    groups, used = [], set()
    by_id: dict[str, list] = {}
    for s in all_songs:
        m = _ID.search(s.path.name)
        if m:
            by_id.setdefault(m.group(1), []).append(s)
    for g in by_id.values():
        if len(g) > 1:
            groups.append(g)
            used.update(id(s) for s in g)
    by_name: dict[str, list] = {}
    for s in all_songs:
        if id(s) in used or not _norm(s.title):
            continue
        artist = _norm(s.artist.split(",")[0]) if s.artist else ""
        by_name.setdefault(_norm(s.title) + "|" + artist, []).append(s)
    groups += [g for g in by_name.values() if len(g) > 1]
    return groups


class DupesDialog(QDialog):
    def __init__(self, groups: list[list], look: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Duplicate songs")
        self.setObjectName("eqWindow")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(640, 520)
        self.to_trash: list = []
        backdrop = theme.Backdrop()
        backdrop.set_look(look)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(backdrop)
        layout = QVBoxLayout(backdrop)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(12)
        title = QLabel("Duplicate songs")
        title.setObjectName("title")
        layout.addWidget(title)

        self.boxes: list[tuple[QCheckBox, object]] = []
        if not groups:
            msg = QLabel("No duplicates found. Every song is saved only once.")
            msg.setObjectName("muted")
            layout.addWidget(msg)
            layout.addStretch(1)
            close = QPushButton("Close")
            close.clicked.connect(self.reject)
            layout.addWidget(close, 0, Qt.AlignRight)
            return

        hint = QLabel("Ticked copies go to the Trash. Copies in different playlists are left unticked, "
                      "in case you want the song in both.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        inner = QWidget()
        rows = QVBoxLayout(inner)
        rows.setSpacing(4)
        for g in groups:
            head = QLabel(f"<b>{_esc(g[0].title)}</b>  <span style='color:gray'>{_esc(g[0].artist)}</span>")
            rows.addSpacing(8)
            rows.addWidget(head)
            seen_folders = set()
            for s in sorted(g, key=lambda x: x.path.stat().st_mtime):
                size = s.path.stat().st_size / 1_048_576
                box = QCheckBox(f"{s.playlist}   ·   {s.path.name}   ·   {size:.1f} MB")
                # keep the first copy in each folder; tick later copies in the same folder
                box.setChecked(s.path.parent in seen_folders)
                seen_folders.add(s.path.parent)
                rows.addWidget(box)
                self.boxes.append((box, s))
        rows.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(inner)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        layout.addWidget(scroll, 1)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        trash = QPushButton("Move ticked to Trash")
        trash.setObjectName("primary")
        trash.clicked.connect(self._trash)
        buttons.addWidget(cancel)
        buttons.addWidget(trash)
        layout.addLayout(buttons)

    def _trash(self):
        chosen = [s for box, s in self.boxes if box.isChecked()]
        if not chosen:
            QMessageBox.information(self, "Duplicate songs", "Nothing is ticked.")
            return
        if QMessageBox.question(self, "Duplicate songs",
                                f"Move {len(chosen)} song{'s' if len(chosen) != 1 else ''} to the Trash?\n"
                                "You can get them back from the Trash in Dolphin.") == QMessageBox.Yes:
            self.to_trash = chosen
            self.accept()


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
