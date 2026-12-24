"""Dropbeat's window: playlists, song grid, player, drag-and-drop, sync and Send to iPhone."""
import shutil
import subprocess
import sys
from html import escape as html_escape
from pathlib import Path

from PySide6.QtCore import QMimeData, QSize, QSortFilterProxyModel, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (QActionGroup, QColor, QIcon, QPainter, QPainterPath, QPalette, QPixmap,
                           QStandardItem, QStandardItemModel)
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (QAbstractItemView, QStackedWidget, QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListView, QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QMessageBox, QPushButton, QSlider, QStyle, QSystemTrayIcon, QToolButton,
                               QVBoxLayout, QWidget)

import random

from PySide6.QtCore import QFile

from . import config, iphone, library, sync, theme
from .editor import EditSongDialog
from .miniplayer import MiniPlayer
from .mpris import Mpris
from . import android, kdeconnect, usb
from .qrshare import QrDialog
from .audio import EqPlayer
from .eqwindow import EqualizerWindow
from . import dupes, loudness, lyrics, net
from .nowplaying import NowPlayingView
from .stats import Stats, StatsWindow
import threading
import time

PATH_ROLE = Qt.UserRole + 1
SEARCH_ROLE = Qt.UserRole + 2
COVER = 150


# ---------- helpers ----------

ICON_FILE = Path(__file__).with_name("icon.png")


def app_icon() -> QIcon:
    if ICON_FILE.exists():
        return QIcon(str(ICON_FILE))
    return QIcon.fromTheme("media-optical-audio", QApplication.style().standardIcon(QStyle.SP_MediaPlay))


_THEME_NAMES = {
    QStyle.SP_MediaPlay: "media-playback-start",
    QStyle.SP_MediaPause: "media-playback-pause",
    QStyle.SP_MediaSkipBackward: "media-skip-backward",
    QStyle.SP_MediaSkipForward: "media-skip-forward",
}


def themed_icon(standard) -> QIcon:
    """The desktop's own icon (Breeze), falling back to Qt's built-in one."""
    return QIcon.fromTheme(_THEME_NAMES.get(standard, ""), QApplication.style().standardIcon(standard))


def themed_icon_name(name: str) -> QIcon:
    fallback = {v: k for k, v in _THEME_NAMES.items()}.get(name)
    if fallback is not None:
        return QIcon.fromTheme(name, QApplication.style().standardIcon(fallback))
    return QIcon.fromTheme(name)


SHELF_COVER = 96


def placeholder_cover(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, size, size, size * 0.08, size * 0.08)
    p.fillPath(path, QColor("#3a3a3a"))
    p.end()
    return pm


def cover_pixmap(song: library.Song, size: int) -> QPixmap:
    data = song.cover_bytes()
    pm = QPixmap()
    if data and pm.loadFromData(data):
        return pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return placeholder_cover(size)


def notify(tray: QSystemTrayIcon | None, title: str, text: str) -> None:
    if tray and tray.isVisible() and QSystemTrayIcon.supportsMessages():
        tray.showMessage(title, text, app_icon(), 8000)
    elif shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "Dropbeat", "-i", str(ICON_FILE) if ICON_FILE.exists() else "media-optical-audio", title, text])


def fmt_time(ms: int) -> str:
    s = max(ms, 0) // 1000
    return f"{s // 60}:{s % 60:02d}"


class Worker(QThread):
    """Runs a slow job off the main thread so the window stays responsive."""
    log = Signal(str)
    finished_with = Signal(object)

    def __init__(self, job):
        super().__init__()
        self.job = job

    def run(self):
        try:
            result = self.job(self.log.emit)
        except Exception as e:  # show the problem instead of silently doing nothing
            self.log.emit(f"Something went wrong: {e}")
            return
        self.finished_with.emit(result)


class SongModel(QStandardItemModel):
    """Lets songs be dragged out of the app as real files (into VLC's page, folders, Discord…)."""

    def mimeTypes(self):
        return ["text/uri-list"]

    def mimeData(self, indexes):
        data = QMimeData()
        paths = {idx.data(PATH_ROLE) for idx in indexes if idx.data(PATH_ROLE)}
        data.setUrls([QUrl.fromLocalFile(p) for p in sorted(paths)])
        return data

    def supportedDragActions(self):
        return Qt.CopyAction


class AddPlaylistDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add playlist")
        self.name = QLineEdit()
        self.name.setPlaceholderText("my feelz")
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://music.youtube.com/playlist?list=…")
        form = QFormLayout(self)
        form.addRow("Name", self.name)
        form.addRow("Playlist link", self.url)
        form.addRow(QLabel("The playlist must be Public or Unlisted on YouTube."))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)


class AddSongDialog(QDialog):
    """Paste a song link, or type a song's name and pick it from YouTube search results."""

    def __init__(self, playlists: list[str], current: str | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add song")
        self.setMinimumWidth(560)
        self._search_worker = None
        self._thumb_workers = []
        self.url = QLineEdit()
        self.url.setPlaceholderText("Paste a link, or type a song name and artist")
        self.url.setClearButtonEnabled(True)
        clip = QApplication.clipboard().text().strip()
        if sync.is_youtube_link(clip) and ("watch?v=" in clip or "youtu.be/" in clip):
            self.url.setText(clip)  # a song link is already copied: fill it in
        self.search_btn = QPushButton("Search")
        self.search_btn.clicked.connect(self.run_search)
        self.url.returnPressed.connect(self._enter)
        self.url.textChanged.connect(self._text_changed)
        top = QHBoxLayout()
        top.addWidget(self.url, 1)
        top.addWidget(self.search_btn)

        self.results = QListWidget()
        self.results.setIconSize(QSize(96, 54))
        self.results.setMinimumHeight(300)
        self.results.setVisible(False)
        self.results.itemDoubleClicked.connect(lambda _: self.accept())
        self.results.currentItemChanged.connect(lambda *_: self._update_ok())
        self.status = QLabel("Works with YouTube and YouTube Music links, or search by name.")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)

        self.where = QComboBox()
        names = list(dict.fromkeys(playlists + ["Singles"]))
        self.where.addItems(names)
        if current in names:
            self.where.setCurrentText(current)
        where_row = QHBoxLayout()
        where_row.addWidget(QLabel("Put it in"))
        where_row.addWidget(self.where, 1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Download")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.results, 1)
        layout.addWidget(self.status)
        layout.addLayout(where_row)
        layout.addWidget(self.buttons)
        self._text_changed(self.url.text())

    def chosen_url(self) -> str:
        """The link typed in, or the search result that's picked."""
        text = self.url.text().strip()
        if sync.is_youtube_link(text):
            return text
        item = self.results.currentItem()
        return item.data(Qt.UserRole) if item and self.results.isVisible() else ""

    def _text_changed(self, text):
        is_link = sync.is_youtube_link(text.strip())
        self.search_btn.setVisible(not is_link)
        if is_link:
            self.results.setVisible(False)
        self._update_ok()

    def _update_ok(self):
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(self.chosen_url()))

    def _enter(self):
        if sync.is_youtube_link(self.url.text().strip()):
            self.accept()
        else:
            self.run_search()

    def run_search(self):
        query = self.url.text().strip()
        if not query or (self._search_worker and self._search_worker.isRunning()):
            return
        self.status.setText(f"Searching YouTube for “{query}”…")
        self.search_btn.setEnabled(False)
        self._search_worker = Worker(lambda log: sync.search(query) if net.online() else None)
        self._search_worker.finished_with.connect(self._show_results)
        self._search_worker.finished.connect(lambda: self.search_btn.setEnabled(True))
        self._search_worker.start()

    def _show_results(self, results):
        self.results.clear()
        if results is None:
            self.results.setVisible(False)
            self.status.setText("You're offline, so YouTube can't be searched right now. Try again when you're back online.")
            self._update_ok()
            return
        if not results:
            self.results.setVisible(False)
            self.status.setText("Nothing found. Try the song name and the artist.")
            self._update_ok()
            return
        for r in results:
            length = f"{r['duration'] // 60}:{r['duration'] % 60:02d}" if r["duration"] else ""
            item = QListWidgetItem(f"{r['title']}\n{r['channel']}   {length}")
            item.setData(Qt.UserRole, r["url"])
            item.setIcon(QIcon(placeholder_cover(54)))
            self.results.addItem(item)
            self._load_thumb(item, r["id"])
        self.results.setVisible(True)
        self.results.setCurrentRow(0)
        self.status.setText("Pick one and click Download (or double-click it). "
                            "“Official Audio” or “Topic” uploads usually sound best.")
        self._update_ok()

    def _load_thumb(self, item, vid):
        def job(log):
            import urllib.request
            with urllib.request.urlopen(f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg", timeout=8) as r:
                return r.read()
        w = Worker(job)
        def done(data, item=item):
            pm = QPixmap()
            if data and pm.loadFromData(data):
                try:
                    item.setIcon(QIcon(pm.scaled(96, 54, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)))
                except RuntimeError:
                    pass  # the window was closed
        w.finished_with.connect(done)
        self._thumb_workers.append(w)
        w.start()

    def done(self, result):
        for w in [self._search_worker, *self._thumb_workers]:
            if w is not None:
                w.wait(3000)
        super().done(result)


class LooksDialog(QDialog):
    """Pick a theme, how see-through the window is, and an optional background photo. Changes show live."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Looks")
        self.setMinimumWidth(420)
        lk = theme.look(window.settings)
        self.original = dict(window.settings.get("look", {}))

        self.theme = QComboBox()
        self.theme.addItems(list(theme.THEMES))
        self.theme.setCurrentText(lk["theme"])
        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(20, 100)
        self.opacity.setValue(lk["opacity"])
        self.photo_label = QLabel(Path(lk["background_image"]).name if lk["background_image"] else "None")
        self.photo_label.setObjectName("muted")
        pick = QPushButton("Choose photo")
        pick.clicked.connect(self.pick_photo)
        clear = QPushButton("Remove")
        clear.clicked.connect(self.clear_photo)
        photo_row = QHBoxLayout()
        photo_row.addWidget(self.photo_label, 1)
        photo_row.addWidget(pick)
        photo_row.addWidget(clear)
        self.dim = QSlider(Qt.Horizontal)
        self.dim.setRange(0, 95)
        self.dim.setValue(lk["image_dim"])
        self.blur = QCheckBox("Blurred wallpaper instead of see-through")
        self.blur.setChecked(lk["blur"])
        self.photo = lk["background_image"]

        form = QFormLayout(self)
        form.addRow("Theme", self.theme)
        form.addRow("See-through", self.opacity)
        form.addRow("Background photo", photo_row)
        form.addRow("Photo darkness", self.dim)
        form.addRow(self.blur)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        self.theme.currentTextChanged.connect(self.theme_changed)
        for w in (self.opacity, self.dim):
            w.valueChanged.connect(self.preview)
        self.blur.toggled.connect(self.preview)

    def current(self) -> dict:
        return {"theme": self.theme.currentText(), "opacity": self.opacity.value(),
                "background_image": self.photo, "image_dim": self.dim.value(), "blur": self.blur.isChecked()}

    def theme_changed(self, name):
        self.opacity.blockSignals(True)
        self.opacity.setValue(theme.THEMES[name]["opacity"])
        self.opacity.blockSignals(False)
        self.preview()

    def pick_photo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a background photo", str(Path.home() / "Pictures"),
                                              "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.photo = path
            self.photo_label.setText(Path(path).name)
            self.preview()

    def clear_photo(self):
        self.photo = ""
        self.photo_label.setText("None")
        self.preview()

    def preview(self):
        self.window.settings["look"] = self.current()
        self.window.apply_look()

    def save(self):
        self.preview()
        config.save_settings(self.window.settings)
        self.accept()

    def reject(self):
        self.window.settings["look"] = self.original
        self.window.apply_look()
        super().reject()


# ---------- main window ----------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = config.load_settings()
        self.state = config.load_state()
        self.songs: dict[str, list[library.Song]] = {}
        self.by_path: dict[str, library.Song] = {}
        self.queue: list[library.Song] = []
        self.up_next: list[library.Song] = []  # songs picked with "Play next"
        self.current = -1
        self._current_deleted = False  # the current song was deleted; self.current is the one before it
        self.now_song: library.Song | None = None
        self.worker: Worker | None = None
        self._waiting: list[tuple] = []  # jobs asked for while another one was running

        self.setWindowTitle("Dropbeat")
        self.setWindowIcon(app_icon())
        self.resize(1100, 720)

        self.setAttribute(Qt.WA_TranslucentBackground)
        self._build_header()
        self._build_body()
        self._build_player()
        root = self.backdrop = theme.Backdrop()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.now_view = NowPlayingView()
        self.now_view.back.connect(lambda: self.show_now_view(False))
        self.now_view.lyrics.seek.connect(self.player.setPosition)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.body)
        self.stack.addWidget(self.now_view)
        layout.addWidget(self.header)
        layout.addWidget(self.stack, 1)
        layout.addWidget(self.player_bar)
        self.setCentralWidget(root)

        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(app_icon(), self)
            menu = QMenu()
            menu.addAction("Show Dropbeat", self.showNormal)
            menu.addAction("Sync now", self.sync_now)
            menu.addAction("Quit", QApplication.quit)
            self.tray.setContextMenu(menu)
            self.tray.setToolTip("Dropbeat")
            self.tray.activated.connect(lambda reason: self.showNormal() if reason == QSystemTrayIcon.Trigger else None)
            self.tray.show()

        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(self._auto_send_tick)
        self.auto_timer.start(30_000)  # every 30 seconds: is VLC sharing on? then send new songs
        self.mini = MiniPlayer(self)
        self.mpris = Mpris(self)
        self.statusBar().setSizeGripEnabled(False)
        self.stats = Stats()
        self._listened = 0.0          # seconds of the current song heard so far
        self._play_counted = False
        self._lyrics_for = None       # path of the song whose lyrics are shown
        self._lyrics_workers = []
        self.sleep_deadline = None    # time.monotonic() when the sleep timer stops the music
        self.sleep_end_of_song = False
        self.second_timer = QTimer(self)
        self.second_timer.timeout.connect(self._every_second)
        self.second_timer.start(1000)
        QApplication.instance().aboutToQuit.connect(self.stats.save)
        self.apply_look()
        self.reload()
        self._scan_loudness()
        self._net_worker = None
        self._net_timer = QTimer(self, interval=30000, timeout=self._check_internet)
        self._net_timer.start()
        QTimer.singleShot(1500, self._check_internet)

    def current_look(self) -> dict:
        return theme.look(self.settings)

    def apply_look(self):
        lk = theme.look(self.settings)
        QApplication.instance().setStyleSheet(theme.stylesheet(lk))
        self.backdrop.set_look(lk)
        if hasattr(self, "mini"):
            self.mini.update()
        if getattr(self, "eq_window", None) is not None:
            self.eq_window.set_look(lk)

    def open_looks(self):
        LooksDialog(self).exec()

    def moveEvent(self, event):
        super().moveEvent(event)
        self.backdrop.update()  # keep the frosted wallpaper lined up with the desktop

    # ----- layout -----

    def _build_header(self):
        self.header = QWidget()
        h = QHBoxLayout(self.header)
        h.setContentsMargins(20, 16, 20, 10)
        h.setSpacing(10)
        title = QLabel("dropbeat")
        title.setObjectName("title")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(260)
        self.sync_btn = QPushButton("Sync")
        self.sync_btn.clicked.connect(self.sync_now)
        self.send_btn = QPushButton("Send to iPhone")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(lambda: self.send_to_iphone())
        looks = QPushButton("Looks")
        looks.setToolTip("Themes, see-through level and background photo")
        looks.clicked.connect(self.open_looks)
        self.view_btn = QPushButton()
        self.view_btn.setToolTip("Switch between grid and list")
        self.view_btn.clicked.connect(self.toggle_view)
        self.offline_badge = QLabel("Offline")
        self.offline_badge.setObjectName("offlineBadge")
        self.offline_badge.setToolTip("No internet. Everything you've downloaded still plays.\n"
                                      "Sync, Add song and new lyrics come back when you're online.")
        self.offline_badge.setVisible(False)
        h.addWidget(title)
        h.addWidget(self.offline_badge)
        h.addStretch(1)
        h.addWidget(self.search)
        h.addWidget(self.view_btn)
        h.addWidget(self.sync_btn)
        self.send_btn.setObjectName("splitMain")
        split = QHBoxLayout()
        split.setSpacing(0)  # the two halves touch, like one button
        split.addWidget(self.send_btn)
        h.addLayout(split)
        self.send_more = QPushButton("▾")
        self.send_more.setObjectName("splitArrow")
        self.send_more.setToolTip("More ways to send")
        menu = QMenu(self)
        def heading(text, first=False):
            # Qt's own section titles don't show in every style, so draw a small grey heading instead
            if not first:
                menu.addSeparator()
            act = menu.addAction(text.upper())
            act.setEnabled(False)
            f = act.font(); f.setPointSizeF(max(7.0, f.pointSizeF() * 0.8) if f.pointSizeF() > 0 else 8.0); f.setBold(True); act.setFont(f)
        heading("iPhone", first=True)
        menu.addAction("Send over Wi-Fi (VLC)", lambda: self.send_to_iphone())
        menu.addAction("Send with USB cable", lambda: self.send_usb())
        heading("Android")
        menu.addAction("Send with USB cable ", lambda: self.send_android_usb())
        menu.addAction("Open VLC's Remote access page…", self.open_android_vlc)
        menu.addAction("Set up Syncthing (automatic)…", self.show_syncthing)
        heading("Any phone")
        menu.addAction("Send with KDE Connect", lambda: self.send_kdeconnect())
        menu.addAction("Show QR code", self.show_qr)
        menu.addSeparator()
        self.auto_action = menu.addAction("Auto-send when VLC sharing is on")
        self.auto_action.setCheckable(True)
        self.auto_action.setChecked(self.settings.get("auto_send", False))
        self.auto_action.toggled.connect(self._auto_send_changed)
        self.send_more.setMenu(menu)
        split.addWidget(self.send_more)
        h.addWidget(looks)
        more = QPushButton("⋯")
        more.setToolTip("More settings")
        more_menu = QMenu(self)
        quality_menu = more_menu.addMenu("Song quality (new downloads)")
        self.quality_group = QActionGroup(self)
        for key, label in (("best", "Best sound"), ("small", "Smaller files (128 kbps)"),
                           ("smallest", "Smallest files (96 kbps)")):
            act = quality_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(self.settings.get("quality", "best") == key)
            act.triggered.connect(lambda _=False, k=key: self._set_quality(k))
            self.quality_group.addAction(act)
        self.level_action = more_menu.addAction("Volume leveling")
        self.level_action.setCheckable(True)
        self.level_action.setChecked(self.settings.get("leveling", True))
        self.level_action.setToolTip("Plays every song at about the same loudness")
        self.level_action.toggled.connect(self._set_leveling)
        fade_menu = more_menu.addMenu("Crossfade")
        self.fade_group = QActionGroup(self)
        for secs in (0, 2, 4, 6, 8):
            act = fade_menu.addAction("Off" if secs == 0 else f"{secs} seconds")
            act.setCheckable(True)
            act.setChecked(self.settings.get("crossfade", 0) == secs)
            act.triggered.connect(lambda _=False, v=secs: self._set_crossfade(v))
            self.fade_group.addAction(act)
        sleep_menu = more_menu.addMenu("Sleep timer")
        self.sleep_group = QActionGroup(self)
        for minutes, label in ((0, "Off"), (15, "15 minutes"), (30, "30 minutes"), (45, "45 minutes"),
                               (60, "1 hour"), (-1, "End of this song")):
            act = sleep_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(minutes == 0)
            act.triggered.connect(lambda _=False, m=minutes: self.set_sleep(m))
            self.sleep_group.addAction(act)
        more_menu.addSeparator()
        more_menu.addAction("Your stats…", self.show_stats)
        more_menu.addAction("Find duplicate songs…", self.find_dupes)
        more_menu.addAction("Save all lyrics for offline", self.save_lyrics_offline)
        more_menu.addSeparator()
        more_menu.addAction("Open music folder", lambda: subprocess.Popen(["xdg-open", self.settings["music_dir"]]))
        more.setMenu(more_menu)
        h.addWidget(more)

    def _build_body(self):
        self.body = QWidget()
        b = QHBoxLayout(self.body)
        b.setContentsMargins(12, 0, 12, 0)
        b.setSpacing(12)

        side = QVBoxLayout()
        section = QLabel("PLAYLISTS")
        section.setObjectName("section")
        side.addWidget(section)
        self.playlist_list = QListWidget()
        self.playlist_list.setFixedWidth(210)
        self.playlist_list.currentRowChanged.connect(self.show_playlist)
        self.playlist_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.playlist_list.customContextMenuRequested.connect(self.playlist_menu)
        add_song = QPushButton("+  Add song")
        add_song.setObjectName("ghost")
        add_song.clicked.connect(self.add_song)
        add = QPushButton("+  Add playlist")
        add.setObjectName("ghost")
        add.clicked.connect(self.add_playlist)
        side.addWidget(self.playlist_list, 1)
        side.addWidget(add_song)
        side.addWidget(add)

        self.model = SongModel(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterRole(SEARCH_ROLE)
        self.proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.search.textChanged.connect(self.proxy.setFilterFixedString)

        def song_view():
            view = QListView()
            view.setMovement(QListView.Static)
            view.setWordWrap(True)
            view.setUniformItemSizes(True)
            view.setSelectionMode(QAbstractItemView.ExtendedSelection)
            view.setDragEnabled(True)
            view.setDragDropMode(QAbstractItemView.DragOnly)
            view.setDefaultDropAction(Qt.CopyAction)
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(lambda pos, v=view: self.song_menu(v, pos))
            return view

        # "Recently added" shelf: newest songs from every playlist, in one row
        self.shelf_model = SongModel(self)
        self.shelf = song_view()
        self.shelf.setModel(self.shelf_model)
        self.shelf.setViewMode(QListView.IconMode)
        self.shelf.setFlow(QListView.LeftToRight)
        self.shelf.setWrapping(False)
        self.shelf.setIconSize(QSize(SHELF_COVER, SHELF_COVER))
        self.shelf.setGridSize(QSize(SHELF_COVER + 24, SHELF_COVER + 52))
        self.shelf.setFixedHeight(SHELF_COVER + 62)
        self.shelf.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.shelf.doubleClicked.connect(lambda idx: self.play_from(self.shelf_songs, idx.data(PATH_ROLE)))
        self.shelf_label = QLabel("RECENTLY ADDED")
        self.shelf_label.setObjectName("section")
        self.grid_label = QLabel("")
        self.grid_label.setObjectName("section")

        self.grid = song_view()
        self.grid.setModel(self.proxy)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.doubleClicked.connect(self.play_index)
        self.grid.setSpacing(4)
        self.shelf_songs: list[library.Song] = []

        main = QVBoxLayout()
        main.setSpacing(2)
        main.addWidget(self.shelf_label)
        main.addWidget(self.shelf)
        main.addWidget(self.grid_label)
        main.addWidget(self.grid, 1)
        b.addLayout(side)
        b.addLayout(main, 1)
        self._apply_view_mode()

    def _build_player(self):
        self.player = EqPlayer(self)  # plays through the equalizer
        self.player.setVolume(0.8)
        self.player.set_leveling(self.settings.get("leveling", True))
        self.player.crossfade_s = self.settings.get("crossfade", 0)
        self.player.aboutToFinish.connect(self._queue_crossfade)
        self.player.advanced.connect(self._crossfaded)
        eq_settings = self.settings.get("eq", {})
        self.player.set_eq(eq_settings.get("enabled", False), eq_settings.get("gains", [0] * 10))
        self.eq_window = None

        self.player_bar = QWidget()
        p = QHBoxLayout(self.player_bar)
        p.setContentsMargins(20, 10, 20, 14)
        p.setSpacing(10)
        self.now_cover = QLabel()
        self.now_cover.setPixmap(placeholder_cover(44))
        self.now_title = QLabel("Nothing playing")
        self.now_title.setObjectName("muted")
        self.now_title.setMinimumWidth(200)
        for w in (self.now_cover, self.now_title):
            w.setCursor(Qt.PointingHandCursor)
            w.setToolTip("Big cover and lyrics")
            w.installEventFilter(self)
        self.sleep_label = QLabel("")
        self.sleep_label.setObjectName("muted")
        self.sleep_label.setToolTip("Sleep timer")

        def tool(icon, slot, tip):
            btn = QToolButton()
            btn.setIcon(themed_icon(icon))
            btn.setIconSize(QSize(22, 22))
            btn.setAutoRaise(True)
            btn.setToolTip(tip)
            btn.clicked.connect(slot)
            return btn

        self.play_btn = tool(QStyle.SP_MediaPlay, self.toggle_play, "Play / pause")
        prev_btn = tool(QStyle.SP_MediaSkipBackward, lambda: self.step(-1), "Previous")
        next_btn = tool(QStyle.SP_MediaSkipForward, lambda: self.step(1), "Next")

        def toggle_tool(icon_name, tip):
            btn = QToolButton()
            btn.setIcon(themed_icon_name(icon_name))
            btn.setIconSize(QSize(18, 18))
            btn.setCheckable(True)
            btn.setToolTip(tip)
            return btn

        self.shuffle_btn = toggle_tool("media-playlist-shuffle", "Shuffle")
        self.shuffle_btn.setChecked(self.settings.get("shuffle", False))
        self.shuffle_btn.toggled.connect(self._shuffle_changed)
        self.repeat_btn = toggle_tool("media-playlist-repeat", "Repeat: off")
        self.repeat_btn.setCheckable(False)
        self.repeat_btn.clicked.connect(self._cycle_repeat)
        mini_btn = QToolButton()
        mini_btn.setIcon(themed_icon_name("window-new"))
        mini_btn.setIconSize(QSize(18, 18))
        mini_btn.setToolTip("Mini player")
        mini_btn.clicked.connect(self.show_mini)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.time_label = QLabel("0:00 / 0:00")
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.setFixedWidth(90)
        self.volume.valueChanged.connect(lambda v: self.player.setVolume(v / 100))

        for w in (self.now_cover, self.now_title, self.shuffle_btn, prev_btn, self.play_btn, next_btn,
                  self.repeat_btn):
            p.addWidget(w)
        p.addWidget(self.seek, 1)
        self.time_label.setObjectName("muted")
        p.addWidget(self.time_label)
        vol_icon = QLabel()
        vol_icon.setPixmap(QIcon.fromTheme("audio-volume-medium").pixmap(16, 16))
        p.addWidget(vol_icon)
        p.addWidget(self.volume)
        self.lyrics_btn = QPushButton("Lyrics")
        self.lyrics_btn.setCheckable(True)
        self.lyrics_btn.setToolTip("Big cover and lyrics")
        self.lyrics_btn.clicked.connect(lambda on: self.show_now_view(on))
        p.addWidget(self.sleep_label)
        p.addWidget(self.lyrics_btn)
        self.eq_btn = QPushButton("EQ")
        self.eq_btn.setToolTip("Equalizer")
        self.eq_btn.setCheckable(True)
        self.eq_btn.setChecked(eq_settings.get("enabled", False))
        self.eq_btn.clicked.connect(self.open_equalizer)
        p.addWidget(self.eq_btn)
        p.addWidget(mini_btn)
        self._show_repeat()

        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(lambda d: self.seek.setRange(0, d))
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.mediaStatusChanged.connect(
            lambda s: self._song_ended() if s == QMediaPlayer.EndOfMedia else None)

    # ----- library -----

    def unsent(self) -> list[str]:
        return [p for p in self.state.get("unsent", []) if Path(p).exists()]

    def reload(self):
        names = [pl["name"] for pl in self.settings["playlists"]]
        self.songs = library.scan(self.settings["music_dir"], names)
        unsent = set(self.unsent())
        keep = self.playlist_list.currentRow()
        self.playlist_list.blockSignals(True)
        self.playlist_list.clear()
        for name in names:
            new = sum(1 for s in self.songs[name] if str(s.path) in unsent)
            label = f"{name}  ·  {len(self.songs[name])}" + (f"  ·  {new} new" if new else "")
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, name)
            self.playlist_list.addItem(item)
        self.playlist_list.blockSignals(False)
        self.by_path = {str(s.path): s for songs in self.songs.values() for s in songs}
        library.write_playlist_files(self.settings["music_dir"], self.songs)
        self._fill_shelf()
        if names:
            self.playlist_list.setCurrentRow(keep if 0 <= keep < len(names) else 0)
            self.show_playlist(self.playlist_list.currentRow())
        n = len(unsent)
        self.send_btn.setText(f"Send to iPhone ({n})" if n else "Send to iPhone")

    def _make_item(self, song: library.Song, size: int, one_line: bool, unsent: set) -> QStandardItem:
        mark = "● " if str(song.path) in unsent else ""
        if one_line:
            text = f"{mark}{song.title}    ·    {song.artist}" + (f"    ·    {song.album}" if song.album else "")
        else:
            text = f"{mark}{song.title}\n{song.artist}"
        item = QStandardItem(QIcon(cover_pixmap(song, size)), text)
        item.setData(str(song.path), PATH_ROLE)
        item.setData(f"{song.title} {song.artist} {song.album}", SEARCH_ROLE)
        item.setToolTip(f"{song.title}\n{song.artist}\n{song.album}")
        item.setEditable(False)
        return item

    def _fill_shelf(self):
        everything = sorted(self.by_path.values(), key=lambda s: s.path.stat().st_mtime, reverse=True)
        self.shelf_songs = everything[:14]
        self.shelf_model.clear()
        unsent = set(self.unsent())
        for song in self.shelf_songs:
            self.shelf_model.appendRow(self._make_item(song, SHELF_COVER, False, unsent))
        show = bool(self.shelf_songs) and self.settings.get("show_shelf", True)
        self.shelf.setVisible(show)
        self.shelf_label.setVisible(show)

    def show_playlist(self, row: int):
        self.model.clear()
        if row < 0:
            return
        name = self.playlist_list.item(row).data(Qt.UserRole)
        self.grid_label.setText(name.upper())
        unsent = set(self.unsent())
        list_mode = self.settings.get("view", "grid") == "list"
        for song in self.songs.get(name, []):
            self.model.appendRow(self._make_item(song, 40 if list_mode else COVER, list_mode, unsent))

    # ----- grid / list -----

    def _apply_view_mode(self):
        list_mode = self.settings.get("view", "grid") == "list"
        if list_mode:
            self.grid.setViewMode(QListView.ListMode)
            self.grid.setIconSize(QSize(40, 40))
            self.grid.setGridSize(QSize())
            self.grid.setSpacing(2)
            self.grid.setWordWrap(False)
        else:
            self.grid.setViewMode(QListView.IconMode)
            self.grid.setIconSize(QSize(COVER, COVER))
            self.grid.setGridSize(QSize(COVER + 30, COVER + 62))
            self.grid.setSpacing(4)
            self.grid.setWordWrap(True)
        self.grid.setMovement(QListView.Static)
        self.grid.setDragEnabled(True)
        self.grid.setDragDropMode(QAbstractItemView.DragOnly)
        self.view_btn.setText("Grid" if list_mode else "List")

    def toggle_view(self):
        self.settings["view"] = "grid" if self.settings.get("view", "grid") == "list" else "list"
        config.save_settings(self.settings)
        self._apply_view_mode()
        self.show_playlist(self.playlist_list.currentRow())

    # ----- right-click menu on songs -----

    def _selected_songs(self, view) -> list[library.Song]:
        paths = []
        for idx in view.selectionModel().selectedIndexes():
            p = idx.data(PATH_ROLE)
            if p and p not in paths:
                paths.append(p)
        return [self.by_path[p] for p in paths if p in self.by_path]

    def song_menu(self, view, pos):
        idx = view.indexAt(pos)
        if not idx.isValid():
            return
        if not view.selectionModel().isSelected(idx):
            view.clearSelection()
            view.selectionModel().select(idx, view.selectionModel().SelectionFlag.Select)
        songs = self._selected_songs(view)
        if not songs:
            return
        one = len(songs) == 1
        menu = QMenu(self)
        play = menu.addAction("Play")
        play_next = menu.addAction("Play next")
        menu.addSeparator()
        edit = menu.addAction("Edit info…") if one else None
        folder = menu.addAction("Show in folder")
        send_menu = menu.addMenu("Send to phone" if one else f"Send {len(songs)} songs to phone")
        send = send_menu.addAction("Over Wi-Fi (VLC)")
        send_usb = send_menu.addAction("With USB cable")
        send_kde = send_menu.addAction("With KDE Connect")
        send_android = send_menu.addAction("Android: USB cable")
        menu.addSeparator()
        delete = menu.addAction("Delete…" if one else f"Delete {len(songs)} songs…")
        chosen = menu.exec(view.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen == play:
            queue = self.shelf_songs if view is self.shelf else self._visible_grid_songs()
            self.play_from(queue, str(songs[0].path))
        elif chosen == play_next:
            self.up_next = songs + self.up_next
            if self.now_song is None:
                self.step(1)
            self.statusBar().showMessage(f"Playing next: {songs[0].title}" + ("" if one else f" and {len(songs) - 1} more"), 5000)
        elif chosen == edit:
            self.edit_song(songs[0])
        elif chosen == folder:
            self.show_in_folder(songs[0])
        elif chosen == send:
            self.send_to_iphone([str(s.path) for s in songs])
        elif chosen == send_usb:
            self.send_usb([str(s.path) for s in songs])
        elif chosen == send_kde:
            self.send_kdeconnect([str(s.path) for s in songs])
        elif chosen == send_android:
            self.send_android_usb([str(s.path) for s in songs])
        elif chosen == delete:
            self.delete_songs(songs)

    def edit_song(self, song):
        if EditSongDialog(song, self.settings["cover_radius"], self).exec() == QDialog.Accepted:
            self.reload()
            if self.now_song and self.now_song.path == song.path:
                self._show_now_playing(self.by_path.get(str(song.path), song))

    def show_in_folder(self, song):
        uri = song.path.as_uri()
        ok = subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                             "--object-path", "/org/freedesktop/FileManager1",
                             "--method", "org.freedesktop.FileManager1.ShowItems", f"['{uri}']", ""],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        if not ok:
            subprocess.Popen(["xdg-open", str(song.path.parent)])

    def delete_songs(self, songs):
        names = songs[0].title if len(songs) == 1 else f"these {len(songs)} songs"
        answer = QMessageBox.question(
            self, "Delete", f"Move {names} to the Trash?\nYou can get them back from the Trash in Dolphin.")
        if answer != QMessageBox.Yes:
            return
        self._trash(songs)

    def _trash(self, songs):
        gone = []
        for s in songs:
            if self.now_song and s.path == self.now_song.path:
                self.player.stop()
                self.player.setSource(QUrl())
            result = QFile.moveToTrash(str(s.path))
            if (result[0] if isinstance(result, tuple) else result):
                gone.append(str(s.path))
        state = config.load_state()
        state["unsent"] = [p for p in state.get("unsent", []) if p not in set(gone)]
        config.save_state(state)
        self.state = state
        self.player.forget_next(set(gone))
        # keep our place in the queue; if the current song itself went, stay on the one before it
        if 0 <= self.current < len(self.queue) and str(self.queue[self.current].path) in set(gone):
            self._current_deleted = True
        self.current -= sum(1 for s in self.queue[:self.current + 1] if str(s.path) in set(gone))
        self.queue = [s for s in self.queue if str(s.path) not in set(gone)]
        self.up_next = [s for s in self.up_next if str(s.path) not in set(gone)]
        self.reload()
        self.statusBar().showMessage(f"Moved {len(gone)} song{'s' if len(gone) != 1 else ''} to the Trash", 6000)

    def add_playlist(self):
        dlg = AddPlaylistDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        name, url = dlg.name.text().strip(), dlg.url.text().strip()
        if not sync.safe_name(name) or not sync.is_youtube_link(url) or "list=" not in url:
            QMessageBox.warning(self, "Add playlist",
                                "Enter a name (no slashes, not starting with a dot) and a YouTube playlist link.")
            return
        if any(pl["name"] == name for pl in self.settings["playlists"]):
            QMessageBox.warning(self, "Add playlist", "That name's already taken. Try another.")
            return
        self.settings["playlists"].append({"name": name, "url": url})
        config.save_settings(self.settings)
        self.reload()
        self.playlist_list.setCurrentRow(len(self.settings["playlists"]) - 1)
        self.sync_now()

    def add_song(self):
        names = [pl["name"] for pl in self.settings["playlists"]]
        current = self.playlist_list.currentItem().data(Qt.UserRole) if self.playlist_list.currentItem() else None
        dlg = AddSongDialog(names, current, self)
        if dlg.exec() != QDialog.Accepted:
            return
        url, where = dlg.chosen_url(), dlg.where.currentText()
        if not sync.is_youtube_link(url):
            QMessageBox.warning(self, "Add song", "Paste a YouTube or YouTube Music song link.")
            return
        if where not in names:  # first single: add a "Singles" folder to the sidebar (no playlist to sync)
            self.settings["playlists"].append({"name": where, "url": ""})
            config.save_settings(self.settings)
            names.append(where)
        if not net.online(max_age=0):
            QMessageBox.information(self, "Add song", "You're offline. Your downloaded songs still play; this needs internet.")
            return
        self._run(lambda log: sync.add_song(url, where, self.settings, log),
                  lambda new: self._song_added(new, where))

    def _song_added(self, new, folder: str):
        self.state = config.load_state()
        self.reload()
        names = [pl["name"] for pl in self.settings["playlists"]]
        if folder in names:
            self.playlist_list.setCurrentRow(names.index(folder))
        if new:
            song = library.read_song(new[0], folder)
            notify(self.tray, "Song added", f"{song.title} by {song.artist}, in {folder}")
            self.statusBar().showMessage(f"Added {song.title}", 8000)

    def playlist_menu(self, pos):
        item = self.playlist_list.itemAt(pos)
        if not item:
            return
        name = item.data(Qt.UserRole)
        menu = QMenu(self)
        remove = menu.addAction("Stop syncing this playlist (keeps the songs)")
        if menu.exec(self.playlist_list.mapToGlobal(pos)) == remove:
            self.settings["playlists"] = [pl for pl in self.settings["playlists"] if pl["name"] != name]
            config.save_settings(self.settings)
            self.reload()

    # ----- player -----

    def _visible_grid_songs(self) -> list[library.Song]:
        paths = [self.proxy.index(r, 0).data(PATH_ROLE) for r in range(self.proxy.rowCount())]
        return [self.by_path[p] for p in paths if p in self.by_path]

    def play_index(self, proxy_index):
        self.play_from(self._visible_grid_songs(), proxy_index.data(PATH_ROLE))

    def play_from(self, songs: list[library.Song], path: str):
        if not songs:
            return
        self.queue = list(songs)
        self.current = next((i for i, s in enumerate(self.queue) if str(s.path) == path), 0)
        self._play(self.queue[self.current])

    def _play(self, song: library.Song):
        self._current_deleted = False
        self.player.setSource(QUrl.fromLocalFile(str(song.path)))
        self.player.play()
        self._show_now_playing(song)

    def _show_now_playing(self, song: library.Song):
        self.now_song = song
        self.now_cover.setPixmap(cover_pixmap(song, 44))
        self.now_title.setText(f"<b>{html_escape(song.title)}</b><br>{html_escape(song.artist)}")
        self.mini.update_song(song, cover_pixmap(song, 60))
        self.mpris.song_changed(song)
        self._listened, self._play_counted = 0.0, False
        if self.stack.currentWidget() is self.now_view:
            self._load_now_view()

    def is_playing(self) -> bool:
        return self.player.playbackState() == QMediaPlayer.PlayingState

    def mpris_status(self) -> str:
        if self.is_playing():
            return "Playing"
        return "Paused" if self.now_song else "Stopped"

    def toggle_play(self):
        if self.is_playing():
            self.player.pause()
        elif self.player.source().isEmpty():
            idx = self.grid.currentIndex() if self.grid.currentIndex().isValid() else self.proxy.index(0, 0)
            if idx.isValid():
                self.play_index(idx)
        else:
            self.player.play()

    def step(self, delta: int):
        if delta > 0 and self.up_next:
            self._play(self.up_next.pop(0))
            return
        if not self.queue:
            if self.proxy.rowCount():
                self.play_index(self.proxy.index(0, 0))
            return
        if delta < 0 and self.player.position() > 3000:
            self.player.setPosition(0)  # like most players: first press goes back to the start
            return
        if self.shuffle_btn.isChecked() and len(self.queue) > 1:
            choices = [i for i in range(len(self.queue)) if i != self.current]
            self.current = random.choice(choices)
        elif delta < 0 and self._current_deleted:
            self.current %= len(self.queue)  # already on the song before the deleted one
        else:
            self.current = (self.current + delta) % len(self.queue)
        self._play(self.queue[self.current])

    def _song_ended(self):
        if self.sleep_end_of_song:
            self._sleep_now()
            return
        mode = self.settings.get("repeat", "off")
        if mode == "one" and self.now_song:
            self.player.setPosition(0)
            self.player.play()
        elif mode == "off" and not self.up_next and not self.shuffle_btn.isChecked() \
                and self.current == len(self.queue) - 1:
            self.player.stop()  # end of the list: stop instead of starting over
        else:
            self.step(1)

    def _shuffle_changed(self, on: bool):
        self.settings["shuffle"] = on
        config.save_settings(self.settings)

    def _cycle_repeat(self):
        order = ["off", "all", "one"]
        self.settings["repeat"] = order[(order.index(self.settings.get("repeat", "off")) + 1) % 3]
        config.save_settings(self.settings)
        self._show_repeat()

    def _show_repeat(self):
        mode = self.settings.get("repeat", "off")
        name = "media-playlist-repeat-song" if mode == "one" else "media-playlist-repeat"
        self.repeat_btn.setIcon(themed_icon_name(name))
        self.repeat_btn.setToolTip({"off": "Repeat: off", "all": "Repeat: all", "one": "Repeat: this song"}[mode])
        self.repeat_btn.setDown(mode != "off")
        self.repeat_btn.setStyleSheet("" if mode == "off" else "QToolButton { background: rgba(255,255,255,0.16); border-radius: 8px; }")

    def open_equalizer(self):
        eq_settings = self.settings.get("eq", {})
        self.eq_btn.setChecked(eq_settings.get("enabled", False))
        if self.eq_window is None:
            self.eq_window = EqualizerWindow(eq_settings.get("enabled", False), eq_settings.get("preset", "Flat"),
                                             eq_settings.get("gains", [0] * 10), self)
            self.eq_window.changed.connect(self._eq_changed)
        self.eq_window.show()
        self.eq_window.raise_()
        self.eq_window.activateWindow()

    def _eq_changed(self, on: bool, gains: list, preset: str):
        self.player.set_eq(on, gains)
        self.settings["eq"] = {"enabled": on, "gains": gains, "preset": preset}
        config.save_settings(self.settings)
        self.eq_btn.setChecked(on)
        self.eq_btn.setToolTip(f"Equalizer: {preset}" if on else "Equalizer: off")

    # ----- big cover and lyrics -----

    def eventFilter(self, obj, event):
        if obj in (self.now_cover, self.now_title) and event.type() == event.Type.MouseButtonRelease and self.now_song:
            self.show_now_view(self.stack.currentWidget() is not self.now_view)
            return True
        return super().eventFilter(obj, event)

    def show_now_view(self, on: bool):
        if on and not self.now_song:
            self.lyrics_btn.setChecked(False)
            self.statusBar().showMessage("Play a song first", 3000)
            return
        self.stack.setCurrentWidget(self.now_view if on else self.body)
        self.lyrics_btn.setChecked(on)
        if on:
            self._load_now_view()

    def _load_now_view(self):
        song = self.now_song
        self.now_view.set_song(song, song.cover_bytes())
        if self._lyrics_for == str(song.path):
            return
        self._lyrics_for = str(song.path)
        self.now_view.lyrics.set_message("Looking for lyrics…")
        duration = self.player.duration()
        def job(log):
            data = lyrics.find(song, duration)  # lyrics seen before come from the cache, even offline
            if data is None and not net.online():
                return {"offline": True}
            return data
        worker = Worker(job)
        worker.finished_with.connect(lambda data, p=str(song.path): self._lyrics_found(p, data))
        worker.finished.connect(lambda w=worker: self._lyrics_workers.remove(w) if w in self._lyrics_workers else None)
        self._lyrics_workers.append(worker)
        worker.start()

    def _lyrics_found(self, path: str, data):
        if path != self._lyrics_for:
            return  # the song changed while looking
        if not data:
            self.now_view.lyrics.set_message("No lyrics found for this song")
        elif data.get("offline"):
            self.now_view.lyrics.set_message("You're offline. Lyrics will show when you're back online.")
        elif data.get("instrumental"):
            self.now_view.lyrics.set_message("♪  Instrumental  ♪")
        else:
            self.now_view.lyrics.set_lyrics(data)
            self.now_view.lyrics.set_position(self.player.position())

    # ----- leveling, crossfade, sleep timer -----

    def save_lyrics_offline(self):
        if not net.online(max_age=0):
            self.statusBar().showMessage("You're offline. Try this again when you're back online.", 6000)
            return
        songs = list(self.by_path.values())
        self._run(lambda log: lyrics.save_all(songs, log),
                  lambda n: self.statusBar().showMessage(f"Lyrics saved for offline ({n} new). They now show without internet.", 8000))

    def _check_internet(self):
        """Look in the background (never freezes the window) and show the Offline badge if needed."""
        if self._net_worker and self._net_worker.isRunning():
            return
        self._net_worker = Worker(lambda log: net.online(max_age=0))
        self._net_worker.finished_with.connect(self._internet_checked)
        self._net_worker.start()

    def _internet_checked(self, is_online):
        was_offline = self.offline_badge.isVisible()
        self.offline_badge.setVisible(not is_online)
        self.sync_btn.setToolTip("" if is_online else "Needs internet")
        if was_offline and is_online:
            self.statusBar().showMessage("Back online", 4000)

    def _scan_loudness(self):
        """Measure, in the background, the loudness of songs that haven't been measured yet."""
        paths = [s.path for s in self.by_path.values()]
        threading.Thread(target=loudness.scan_missing, args=(paths,), daemon=True).start()

    def _set_leveling(self, on: bool):
        self.settings["leveling"] = on
        config.save_settings(self.settings)
        self.player.set_leveling(on)
        self.statusBar().showMessage("Volume leveling is on" if on else "Volume leveling is off", 4000)

    def _set_crossfade(self, secs: int):
        self.settings["crossfade"] = secs
        config.save_settings(self.settings)
        self.player.crossfade_s = secs
        self.statusBar().showMessage(f"Crossfade: {secs} seconds" if secs else "Crossfade is off", 4000)

    def _queue_crossfade(self):
        """A song is about to end: pick the next one now so the two can blend."""
        if self.sleep_end_of_song or self.settings.get("repeat", "off") == "one":
            return
        if self.up_next:
            self.player.queue_next(str(self.up_next[0].path), ("up", self.up_next[0]))
            return
        if not self.queue:
            return
        if self.shuffle_btn.isChecked() and len(self.queue) > 1:
            idx = random.choice([i for i in range(len(self.queue)) if i != self.current])
        elif self.current < len(self.queue) - 1 or self.settings.get("repeat", "off") == "all":
            idx = (self.current + 1) % len(self.queue)
        else:
            return  # end of the list
        self.player.queue_next(str(self.queue[idx].path), ("queue", self.queue[idx]))

    def _crossfaded(self, tag):
        kind, song = tag
        if kind == "up":
            if self.up_next and self.up_next[0] is song:
                self.up_next.pop(0)
        else:
            self.current = next((i for i, s in enumerate(self.queue) if s.path == song.path), self.current)
        self._show_now_playing(song)

    def set_sleep(self, minutes: int):
        self.sleep_end_of_song = minutes == -1
        self.sleep_deadline = time.monotonic() + minutes * 60 if minutes > 0 else None
        if minutes == 0:
            self.sleep_label.setText("")
            self.statusBar().showMessage("Sleep timer off", 3000)
        elif minutes == -1:
            self.sleep_label.setText("☾ end of song")
            self.statusBar().showMessage("Music stops when this song ends", 4000)
        else:
            self.statusBar().showMessage(f"Music stops in {minutes} minutes", 4000)
        self._update_sleep_label()

    def _update_sleep_label(self):
        if self.sleep_deadline is not None:
            left = max(0, self.sleep_deadline - time.monotonic())
            self.sleep_label.setText(f"☾ {int(left // 60) + 1} min" if left >= 60 else f"☾ {int(left)} s")

    def _sleep_now(self):
        self.player.pause()
        self.player.setVolume(self.volume.value() / 100)
        self.sleep_deadline, self.sleep_end_of_song = None, False
        self.sleep_label.setText("")
        for act in self.sleep_group.actions():
            act.setChecked(act.text() == "Off")
        self.statusBar().showMessage("Sleep timer: music stopped. Good night!", 8000)

    def _every_second(self):
        # sleep timer: fade out over the last 10 seconds, then pause
        if self.sleep_deadline is not None:
            left = self.sleep_deadline - time.monotonic()
            self._update_sleep_label()
            if left <= 0:
                self._sleep_now()
            elif left <= 10 and self.is_playing():
                self.player.setVolume(self.volume.value() / 100 * left / 10)
        # stats: listening time, and a play counts after 30 seconds (or half of a short song)
        if self.is_playing() and self.now_song:
            self._listened += 1
            self.stats.listen(self.now_song.path, 1)
            need = min(30, self.player.duration() / 2000) if self.player.duration() else 30
            if not self._play_counted and self._listened >= need:
                self._play_counted = True
                self.stats.count_play(self.now_song.path)
            if int(self._listened) % 20 == 0:
                self.stats.save()

    # ----- stats and duplicates -----

    def show_stats(self):
        self.stats.save()
        StatsWindow(self.stats, self.by_path, cover_pixmap, theme.look(self.settings), self).exec()

    def find_dupes(self):
        groups = dupes.find(self.songs)
        dlg = dupes.DupesDialog(groups, theme.look(self.settings), self)
        if dlg.exec() == QDialog.Accepted and dlg.to_trash:
            self._trash(dlg.to_trash)

    def show_mini(self):
        if not self.mini.isVisible():
            screen = self.screen().availableGeometry()
            self.mini.move(screen.right() - self.mini.width() - 24, screen.bottom() - self.mini.height() - 24)
        self.mini.show()
        self.mini.raise_()

    def _on_position(self, pos):
        if not self.seek.isSliderDown():
            self.seek.setValue(pos)
        self.time_label.setText(f"{fmt_time(pos)} / {fmt_time(self.player.duration())}")
        if self.stack.currentWidget() is self.now_view:
            self.now_view.lyrics.set_position(pos)

    def _on_state(self, state):
        playing = state == QMediaPlayer.PlayingState
        self.play_btn.setIcon(themed_icon(QStyle.SP_MediaPause if playing else QStyle.SP_MediaPlay))
        self.mini.update_state(playing)
        self.mpris.state_changed()

    # ----- background jobs -----

    def _busy(self, busy: bool):
        self.sync_btn.setEnabled(not busy)
        self.send_btn.setEnabled(not busy)
        self.send_more.setEnabled(not busy)

    def _run(self, job, on_done):
        if self.worker and self.worker.isRunning():
            self._waiting.append((job, on_done))
            self.statusBar().showMessage("Dropbeat is busy. This will start by itself when the current job is done.", 6000)
            return
        self._busy(True)
        self.worker = Worker(job)
        self.worker.log.connect(lambda msg: self.statusBar().showMessage(msg))
        self.worker.finished_with.connect(on_done)
        self.worker.finished.connect(lambda w=self.worker: self._job_finished(w))
        self.worker.start()

    def _job_finished(self, worker):
        if worker is not self.worker:
            return  # another job has already started
        self._busy(False)
        if self._waiting:
            worker.wait()  # let the old thread end completely before it's replaced
            self._run(*self._waiting.pop(0))

    def sync_now(self):
        if any(on_done == self._sync_done for _, on_done in self._waiting):
            return  # a sync is already waiting its turn
        if not net.online(max_age=0):
            self.statusBar().showMessage("You're offline. Your downloaded songs still play; this needs internet.", 8000)
            return
        self._run(lambda log: sync.sync_all(self.settings, log), self._sync_done)

    def _sync_done(self, results):
        self.state = config.load_state()
        self.reload()
        total = sum(len(v) for v in results.values())
        if total:
            parts = [f"{len(v)} in {k}" for k, v in results.items() if v]
            notify(self.tray, f"{total} new song{'s' if total != 1 else ''}", ", ".join(parts))
            self.statusBar().showMessage(f"{total} new songs downloaded", 8000)
        else:
            self.statusBar().showMessage("No new songs", 5000)

    def _files_to_send(self, chosen: list[str] | None) -> list[str]:
        if chosen:
            return chosen
        files = self.unsent()
        selected = [str(s.path) for s in self._selected_songs(self.grid)]
        if selected and (len(selected) > 1 or not files):
            files = selected
        if not files:
            QMessageBox.information(self, "Send to phone",
                                    "Everything's already sent. Select songs to send them again.")
        return files

    def _with_playlist_files(self, files: list[str]) -> list[str]:
        """Add each playlist's .m3u8 so the phone shows the songs as a playlist."""
        extra = []
        for name in dict.fromkeys(self.by_path[f].playlist for f in files if f in self.by_path):
            pf = library.playlist_file(self.settings["music_dir"], name)
            if pf.exists():
                extra.append(str(pf))
        return files + extra

    def _set_quality(self, key: str):
        self.settings["quality"] = key
        config.save_settings(self.settings)
        self.statusBar().showMessage("New downloads will use this quality. Songs you already have stay the same.", 6000)

    def send_android_usb(self, chosen: list[str] | None = None):
        files = self._files_to_send(chosen)
        if not files:
            return
        pairs = [(f, self.by_path[f].playlist if f in self.by_path else "Dropbeat") for f in files]
        for name in dict.fromkeys(p for _, p in pairs):
            pf = library.playlist_file(self.settings["music_dir"], name)
            if pf.exists():
                pairs.append((str(pf), name))

        def job(log):
            try:
                return android.send_usb(pairs, log), [], None
            except android.AndroidError as e:
                return [], files, str(e)

        self._run(job, lambda r: self._send_done(r, "Android USB"))

    def open_android_vlc(self):
        address, ok = QInputDialog.getText(
            self, "VLC for Android",
            "On your Android phone, open VLC → More → Remote access and turn it on.\n"
            "Type the address it shows. Your browser opens it: enter the code from the phone,\n"
            "then drag songs from Dropbeat onto that page.",
            text=self.settings.get("android_vlc_address", ""))
        if ok and address.strip():
            self.settings["android_vlc_address"] = address.strip()
            config.save_settings(self.settings)
            android.open_vlc_remote(address.strip())

    def show_syncthing(self):
        box = QMessageBox(self)
        box.setWindowTitle("Syncthing (Android, automatic)")
        box.setTextFormat(Qt.RichText)
        box.setText(android.SYNCTHING_STEPS.format(music_dir=html_escape(self.settings["music_dir"])))
        box.exec()

    def send_usb(self, chosen: list[str] | None = None):
        files = self._files_to_send(chosen)
        if not files:
            return
        files = self._with_playlist_files(files)

        def job(log):
            try:
                return usb.send(files, log), [], None
            except usb.UsbError as e:
                return [], files, str(e)

        self._run(job, lambda r: self._send_done(r, "USB cable"))

    def send_kdeconnect(self, chosen: list[str] | None = None):
        if not kdeconnect.installed():
            QMessageBox.warning(self, "KDE Connect", "KDE Connect isn't installed.")
            return
        devices = kdeconnect.reachable_devices()
        if not devices:
            QMessageBox.information(
                self, "KDE Connect",
                "Your phone isn't connected right now.\nOpen the KDE Connect app on your phone "
                "and make sure it's on the same Wi-Fi, then try again.")
            return
        dev_id, name = devices[0]
        if len(devices) > 1:
            names = [n for _, n in devices]
            picked, ok = QInputDialog.getItem(self, "KDE Connect", "Send to which phone?", names, 0, False)
            if not ok:
                return
            dev_id, name = devices[names.index(picked)]
        files = self._files_to_send(chosen)
        if not files:
            return
        files = self._with_playlist_files(files)
        self._run(lambda log: (kdeconnect.send(dev_id, files, log), [], None),
                  lambda r: self._send_done(r, f"KDE Connect ({name})"))

    def show_qr(self):
        unsent = [self.by_path[p] for p in self.unsent() if p in self.by_path]
        groups = [("New", unsent)] + [(name, songs) for name, songs in self.songs.items()]
        QrDialog(groups, self).exec()

    def _auto_send_changed(self, on: bool):
        self.settings["auto_send"] = on
        config.save_settings(self.settings)
        if on and not self.settings.get("iphone_address"):
            QMessageBox.information(
                self, "Auto-send",
                "Send to iPhone over Wi-Fi once by hand first, so Dropbeat learns your phone's address.\n"
                "After that, new songs go over by themselves whenever VLC sharing is on.")
        self.statusBar().showMessage("Auto-send is on" if on else "Auto-send is off", 4000)

    def _auto_send_tick(self):
        address = self.settings.get("iphone_address", "")
        if not self.settings.get("auto_send") or not address or not self.unsent():
            return
        if self.worker and self.worker.isRunning():
            return
        if getattr(self, "_probe", None) and self._probe.isRunning():
            return
        # check quietly in the background whether VLC sharing is on; only then start sending
        self._probe = Worker(lambda log: iphone.is_reachable(address))
        self._probe.finished_with.connect(lambda ok: ok and self._auto_send_now(address))
        self._probe.start()

    def _auto_send_now(self, address: str):
        files = self.unsent()
        if not files or (self.worker and self.worker.isRunning()):
            return

        def job(log):
            sent, failed = [], []
            for i, f in enumerate(files, 1):
                log(f"Auto-sending {i} of {len(files)}: {Path(f).stem}")
                try:
                    iphone.upload(address, Path(f))
                    sent.append(f)
                except OSError:
                    failed.append(f)
            return sent, failed, None

        self._run(job, lambda r: self._send_done(r, "Auto-send"))

    def send_to_iphone(self, chosen: list[str] | None = None):
        files = self._files_to_send(chosen)
        if not files:
            return
        files = self._with_playlist_files(files)
        address = self.settings.get("iphone_address", "")
        if not address or not iphone.is_reachable(address):
            address, ok = QInputDialog.getText(
                self, "Send to iPhone",
                "On your iPhone, open VLC → Network → turn on Sharing via WiFi,\n"
                "keep the phone unlocked, and type the address it shows:",
                text=address or "192.168.1.")
            if not ok or not address.strip():
                return
            if not iphone.is_reachable(address):
                QMessageBox.warning(self, "Send to iPhone",
                                    "Can't reach VLC at that address. Check that VLC is open with "
                                    "Sharing via WiFi on, and that both are on the same Wi-Fi.")
                return
            self.settings["iphone_address"] = address.strip()
            config.save_settings(self.settings)

        def job(log):
            sent, failed = [], []
            for i, f in enumerate(files, 1):
                log(f"Sending {i} of {len(files)}: {Path(f).stem}")
                try:
                    iphone.upload(self.settings["iphone_address"], Path(f))
                    sent.append(f)
                except OSError as e:
                    failed.append(f)
                    log(f"Couldn't send {Path(f).name}: {e}")
            return sent, failed, None

        self._run(job, lambda r: self._send_done(r, "Wi-Fi"))

    def _send_done(self, result, how: str = ""):
        sent, failed, error = result
        sent = [f for f in sent if f.endswith(".mp3")]
        failed = [f for f in failed if f.endswith(".mp3")]
        if error:
            QMessageBox.warning(self, "Send to phone", error)
            self.statusBar().showMessage(error, 10000)
            return
        state = config.load_state()
        state["unsent"] = [p for p in state.get("unsent", []) if p not in set(sent)]
        config.save_state(state)
        self.state = state
        self.reload()
        msg = f"Sent {len(sent)} song{'s' if len(sent) != 1 else ''} to your phone" + (f" ({how})" if how else "")
        if failed:
            msg += f", {len(failed)} failed (is VLC still open?)"
        notify(self.tray, "Send to iPhone", msg)
        self.statusBar().showMessage(msg, 10000)


def apply_theme(app: QApplication):
    """Dark look to match the desktop, unless the system says it's in light mode."""
    app.setStyle("Fusion")
    if app.styleHints().colorScheme() == Qt.ColorScheme.Light:
        return
    pal = QPalette()
    base, window, text, accent = QColor("#1e1e1e"), QColor("#262626"), QColor("#ececec"), QColor("#7aa2f7")
    for role, color in {
        QPalette.Window: window, QPalette.WindowText: text, QPalette.Base: base,
        QPalette.AlternateBase: window, QPalette.Text: text, QPalette.Button: QColor("#333333"),
        QPalette.ButtonText: text, QPalette.Highlight: accent, QPalette.HighlightedText: QColor("#111111"),
        QPalette.ToolTipBase: window, QPalette.ToolTipText: text, QPalette.PlaceholderText: QColor("#8a8a8a"),
        QPalette.Link: accent,
    }.items():
        pal.setColor(role, color)
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#777777"))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor("#777777"))
    app.setPalette(pal)


def main():
    import os
    blur = theme.look(config.load_settings())["blur"]
    if blur and "QT_QPA_PLATFORM" not in os.environ and shutil.which("xprop"):
        # KDE's blur-behind can be requested from an X11 window, so run through XWayland when blur is on.
        os.environ["QT_QPA_PLATFORM"] = "xcb"
    app = QApplication(sys.argv)
    app.setApplicationName("Dropbeat")
    app.setDesktopFileName("dropbeat")
    if not QIcon.themeName():
        QIcon.setThemeName("breeze-dark")
    apply_theme(app)
    if not shutil.which("ffmpeg"):
        QMessageBox.warning(None, "Dropbeat", "Dropbeat needs ffmpeg to play and download songs.\n"
                            "Install it with your package manager (for example: sudo apt install ffmpeg).")
    win = MainWindow()
    if blur:
        win.winId()  # create the native window so the blur can be requested before it appears
        theme.request_blur(win, True)
    win.show()
    sys.exit(app.exec())
