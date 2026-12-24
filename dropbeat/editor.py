"""Fix a song's title, artist and album, or swap its cover."""
from pathlib import Path

from mutagen import MutagenError
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QVBoxLayout)

from . import library, sync


class EditSongDialog(QDialog):
    def __init__(self, song: library.Song, radius: int, parent=None):
        super().__init__(parent)
        self.song, self.radius = song, radius
        self.new_cover: bytes | None = None
        self.setWindowTitle("Edit song info")
        self.setMinimumWidth(480)

        self.preview = QLabel()
        self.preview.setFixedSize(160, 160)
        self._show_cover(song.cover_bytes())
        choose = QPushButton("Choose image")
        choose.clicked.connect(self.choose_image)
        youtube = QPushButton("Use YouTube cover")
        youtube.clicked.connect(self.youtube_cover)
        youtube.setEnabled(sync.video_id(song.path) is not None)
        cover_col = QVBoxLayout()
        cover_col.addWidget(self.preview)
        cover_col.addWidget(choose)
        cover_col.addWidget(youtube)
        cover_col.addStretch(1)

        self.title = QLineEdit(song.title)
        self.artist = QLineEdit(song.artist)
        self.album = QLineEdit(song.album)
        form = QFormLayout()
        form.addRow("Title", self.title)
        form.addRow("Artist", self.artist)
        form.addRow("Album", self.album)
        hint = QLabel("Separate several artists with a comma.")
        hint.setObjectName("muted")
        form.addRow(hint)

        top = QHBoxLayout()
        top.addLayout(cover_col)
        top.addSpacing(12)
        top.addLayout(form, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(buttons)

    def _show_cover(self, data: bytes | None):
        pm = QPixmap()
        if data and pm.loadFromData(data):
            self.preview.setPixmap(pm.scaled(160, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.preview.setText("No cover")
            self.preview.setAlignment(Qt.AlignCenter)

    def choose_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a cover image", str(Path.home() / "Pictures"),
                                              "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            if QPixmap(path).isNull():
                QMessageBox.warning(self, "Edit song info", "That image can't be opened. Try another one.")
                return
            self.new_cover = sync.rounded_cover(Path(path).read_bytes(), self.radius)
            self._show_cover(self.new_cover)

    def youtube_cover(self):
        raw = sync.fetch_cover(sync.video_id(self.song.path))
        if not raw:
            QMessageBox.warning(self, "Edit song info", "Couldn't get the cover from YouTube. Check your internet.")
            return
        self.new_cover = sync.rounded_cover(raw, self.radius)
        self._show_cover(self.new_cover)

    def save(self):
        title = self.title.text().strip()
        if not title:
            QMessageBox.warning(self, "Edit song info", "Enter a title.")
            return
        try:
            tags = ID3(self.song.path)
        except Exception:  # a song with no tags yet
            tags = ID3()
        tags.setall("TIT2", [TIT2(encoding=3, text=[title])])
        tags.setall("TPE1", [TPE1(encoding=3, text=[self.artist.text().strip()])])
        tags.setall("TALB", [TALB(encoding=3, text=[self.album.text().strip()])])
        if self.new_cover:
            tags.delall("APIC")
            tags.add(APIC(encoding=3, mime="image/png", type=3, desc="Cover (front)", data=self.new_cover))
        try:
            tags.save(self.song.path, v2_version=3)
        except (MutagenError, OSError):
            QMessageBox.warning(self, "Edit song info",
                                "Couldn't save. The song file may be damaged, or it can't be changed.")
            return
        self.accept()
