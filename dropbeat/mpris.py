"""Media keys and KDE's media controls (MPRIS): lets the keyboard's play/pause/next keys and the
media widget by the clock control Dropbeat, and shows the current song there."""
from pathlib import Path

from PySide6.QtCore import ClassInfo, Property, QMetaType, QObject, Slot
from PySide6.QtDBus import (QDBusAbstractAdaptor, QDBusArgument, QDBusConnection, QDBusMessage,
                            QDBusObjectPath)
from PySide6.QtWidgets import QApplication

OBJECT_PATH = "/org/mpris/MediaPlayer2"
ART_FILE = Path.home() / ".cache" / "dropbeat" / "now-playing.png"


@ClassInfo({"D-Bus Interface": "org.mpris.MediaPlayer2"})
class RootAdaptor(QDBusAbstractAdaptor):
    def __init__(self, parent, window):
        super().__init__(parent)
        self.window = window

    @Slot()
    def Raise(self):
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    @Slot()
    def Quit(self):
        QApplication.quit()

    CanQuit = Property(bool, lambda self: True)
    CanRaise = Property(bool, lambda self: True)
    HasTrackList = Property(bool, lambda self: False)
    Identity = Property(str, lambda self: "Dropbeat")
    DesktopEntry = Property(str, lambda self: "dropbeat")


@ClassInfo({"D-Bus Interface": "org.mpris.MediaPlayer2.Player"})
class PlayerAdaptor(QDBusAbstractAdaptor):
    def __init__(self, parent, window):
        super().__init__(parent)
        self.window = window

    @Slot()
    def PlayPause(self):
        self.window.toggle_play()

    @Slot()
    def Play(self):
        if not self.window.is_playing():
            self.window.toggle_play()

    @Slot()
    def Pause(self):
        self.window.player.pause()

    @Slot()
    def Stop(self):
        self.window.player.stop()

    @Slot()
    def Next(self):
        self.window.step(1)

    @Slot()
    def Previous(self):
        self.window.step(-1)

    def _status(self):
        return self.window.mpris_status()

    def _metadata(self):
        return self.window.mpris.metadata()

    PlaybackStatus = Property(str, _status)
    Metadata = Property("QVariantMap", _metadata)
    CanGoNext = Property(bool, lambda self: True)
    CanGoPrevious = Property(bool, lambda self: True)
    CanPlay = Property(bool, lambda self: True)
    CanPause = Property(bool, lambda self: True)
    CanSeek = Property(bool, lambda self: False)
    CanControl = Property(bool, lambda self: True)


class Mpris:
    def __init__(self, window):
        self.window = window
        self.song = None
        self.track_no = 0
        self.root = QObject()
        RootAdaptor(self.root, window)
        PlayerAdaptor(self.root, window)
        bus = QDBusConnection.sessionBus()
        self.ok = bus.registerObject(OBJECT_PATH, self.root, QDBusConnection.ExportAdaptors) and \
            bus.registerService("org.mpris.MediaPlayer2.dropbeat")

    def metadata(self) -> dict:
        if not self.song:
            return {"mpris:trackid": QDBusObjectPath("/org/mpris/MediaPlayer2/TrackList/NoTrack")}
        meta = {
            "mpris:trackid": QDBusObjectPath(f"/org/dropbeat/track/{self.track_no}"),
            "xesam:title": self.song.title,
            "xesam:artist": [self.song.artist] if self.song.artist else [],
            "xesam:album": self.song.album,
            "xesam:url": self.song.path.as_uri(),
        }
        if ART_FILE.exists():
            meta["mpris:artUrl"] = ART_FILE.as_uri() + f"?{self.track_no}"
        return meta

    def song_changed(self, song):
        self.song = song
        self.track_no += 1
        cover = song.cover_bytes()
        ART_FILE.parent.mkdir(parents=True, exist_ok=True)
        if cover:
            ART_FILE.write_bytes(cover)
        elif ART_FILE.exists():
            ART_FILE.unlink()
        self._changed({"Metadata": self.metadata(), "PlaybackStatus": self.window.mpris_status()})

    def state_changed(self):
        self._changed({"PlaybackStatus": self.window.mpris_status()})

    def _changed(self, props: dict):
        if not self.ok:
            return
        msg = QDBusMessage.createSignal(OBJECT_PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged")
        invalidated = QDBusArgument()
        invalidated.beginArray(QMetaType.QString.value)  # an empty list of strings ("as")
        invalidated.endArray()
        msg.setArguments(["org.mpris.MediaPlayer2.Player", props, invalidated])
        QDBusConnection.sessionBus().send(msg)
