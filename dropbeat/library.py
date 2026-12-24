"""Reads the songs in each playlist folder: title, artist, album and cover."""
from dataclasses import dataclass
from pathlib import Path

from mutagen import MutagenError
from mutagen.id3 import ID3


@dataclass
class Song:
    path: Path
    playlist: str
    title: str
    artist: str
    album: str

    def cover_bytes(self) -> bytes | None:
        try:
            tags = ID3(self.path)
        except (MutagenError, OSError):  # no tags, or damaged ones
            return None
        pics = tags.getall("APIC")
        return pics[0].data if pics else None


def read_song(path: Path, playlist: str) -> Song:
    title, artist, album = path.stem, "", ""
    try:
        tags = ID3(path)
        title = str(tags.get("TIT2", title))
        artist = str(tags.get("TPE1", ""))
        album = str(tags.get("TALB", ""))
    except (MutagenError, OSError):  # no tags, or damaged ones: show the file name instead
        pass
    return Song(path, playlist, title, artist, album)


def scan(music_dir: str, playlist_names: list[str]) -> dict[str, list[Song]]:
    """Songs per playlist, newest first."""
    result = {}
    for name in playlist_names:
        folder = Path(music_dir) / name
        files = sorted(folder.glob("*.mp3"), key=lambda p: p.stat().st_mtime, reverse=True) if folder.is_dir() else []
        result[name] = [read_song(f, name) for f in files]
    return result


def playlist_file(music_dir: str, name: str) -> Path:
    """The playlist file kept next to the songs, so phone music apps show the playlist."""
    return Path(music_dir) / name / f"{name}.m3u8"


def write_playlist_files(music_dir: str, songs_by_playlist: dict[str, list[Song]]) -> None:
    """Write one .m3u8 per playlist (only when it changed). Songs are listed by file name,
    so the playlist still works after the songs and the file are copied to a phone together."""
    for name, songs in songs_by_playlist.items():
        target = playlist_file(music_dir, name)
        if not target.parent.is_dir():
            continue
        lines = ["#EXTM3U", f"#PLAYLIST:{name}"]
        for s in songs:
            label = f"{s.artist} - {s.title}" if s.artist else s.title
            lines += [f"#EXTINF:-1,{label}", s.path.name]
        text = "\n".join(lines) + "\n"
        try:
            if not target.exists() or target.read_text(encoding="utf-8") != text:
                target.write_text(text, encoding="utf-8")
        except OSError:
            pass
