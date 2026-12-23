"""Downloads new songs from YouTube playlists and finishes them:
title/artist/album, a rounded square cover, and the playlist name as the genre."""
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from mutagen.id3 import APIC, ID3, TCON
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath

from . import config

COVER_SIZE = 720


def _find_ytdlp() -> list[str]:
    """Prefer the copy Parabolic keeps updated, then one on PATH, then the one installed with Dropbeat."""
    parabolic = Path.home() / ".var/app/org.nickvision.tubeconverter/data/yt-dlp"
    if parabolic.exists():
        return [str(parabolic)]
    if shutil.which("yt-dlp"):
        return ["yt-dlp"]
    return [sys.executable, "-m", "yt_dlp"]


def _find_deno() -> str | None:
    """YouTube needs a JavaScript runtime (deno) to unlock downloads."""
    parabolic = Path("/var/lib/flatpak/app/org.nickvision.tubeconverter/current/active/files/bin/deno")
    if parabolic.exists():
        return str(parabolic)
    return shutil.which("deno")


def video_id(path: Path) -> str | None:
    stem = path.stem
    if stem.endswith("]") and "[" in stem:
        vid = stem[stem.rfind("[") + 1:-1]
        if len(vid) == 11:
            return vid
    return None


def rounded_cover(image_data: bytes, radius: int) -> bytes:
    """Center-crop to a square, scale to 720px and round the corners. Returns PNG bytes."""
    img = QImage.fromData(image_data)
    side = min(img.width(), img.height())
    img = img.copy((img.width() - side) // 2, (img.height() - side) // 2, side, side)
    img = img.scaled(COVER_SIZE, COVER_SIZE, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    out = QImage(COVER_SIZE, COVER_SIZE, QImage.Format_ARGB32)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, COVER_SIZE, COVER_SIZE), radius, radius)
    painter.setClipPath(clip)
    painter.drawImage(0, 0, img)
    painter.end()
    buf = QByteArray()
    qbuf = QBuffer(buf)
    qbuf.open(QIODevice.WriteOnly)
    out.save(qbuf, "PNG")
    return bytes(buf)


def fetch_cover(vid: str) -> bytes | None:
    for name in ("maxresdefault", "hqdefault"):
        try:
            with urllib.request.urlopen(f"https://i.ytimg.com/vi/{vid}/{name}.jpg", timeout=20) as r:
                return r.read()
        except OSError:
            continue
    return None


def finish_song(path: Path, playlist: str, radius: int, log=print) -> None:
    """Add the rounded cover and set the genre to the playlist name."""
    tags = ID3(path)
    vid = video_id(path)
    raw = fetch_cover(vid) if vid else None
    if raw:
        tags.delall("APIC")
        tags.add(APIC(encoding=3, mime="image/png", type=3, desc="Cover (front)", data=rounded_cover(raw, radius)))
    else:
        log(f"no cover found: {path.name}")
    tags.setall("TCON", [TCON(encoding=3, text=[playlist])])
    tags.save(path, v2_version=3)


ALLOWED_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}


def is_youtube_link(url: str) -> bool:
    """Only real YouTube / YouTube Music web links are accepted (nothing that could be read as a command option)."""
    from urllib.parse import urlparse
    try:
        u = urlparse(url.strip())
    except ValueError:
        return False
    return u.scheme in ("http", "https") and (u.hostname or "").lower() in ALLOWED_HOSTS and not any(
        c in url for c in "\r\n\t ")


def safe_name(name: str) -> bool:
    """A playlist name becomes a folder name, so it can't reach outside the music folder."""
    n = name.strip()
    return bool(n) and n not in (".", "..") and not n.startswith(".") and "/" not in n and "\\" not in n \
        and "\0" not in n and "%" not in n and len(n) <= 100


# "best" keeps YouTube's best sound; the others make smaller files for phones with little storage
QUALITY = {"best": "0", "small": "128K", "smallest": "96K"}


def sync_playlist(name: str, url: str, settings: dict, log=print, single: bool = False) -> list[Path]:
    """Download songs not downloaded before. Returns the new files.
    With single=True, the link is one song (any playlist part of the link is ignored)."""
    if not is_youtube_link(url) or not safe_name(name):
        log(f"Skipped {name}: that isn't a YouTube link or a usable name.")
        return []
    folder = Path(settings["music_dir"]) / name
    folder.mkdir(parents=True, exist_ok=True)
    started = time.time() - 1
    cmd = _find_ytdlp() + [
        "--ignore-config", "--no-playlist" if single else "--yes-playlist",
        "--ignore-errors", "--no-progress", "--newline",
        "-x", "--audio-format", "mp3", "--audio-quality", QUALITY.get(settings.get("quality"), "0"),
        "--embed-metadata",
        "--download-archive", str(config.archive_file(name)),
        "-o", str(folder / "%(title)s [%(id)s].%(ext)s"),
    ]
    deno = _find_deno()
    if deno:
        cmd += ["--js-runtimes", f"deno:{deno}"]
    cmd += ["--", url]  # "--" means: everything after this is a link, never an option
    log(f"Checking {name}…")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONUNBUFFERED": "1"})
    for line in proc.stdout:
        line = line.rstrip()
        if "[ExtractAudio] Destination:" in line:
            log(f"Downloaded: {Path(line.split('Destination:', 1)[1].strip()).stem}")
        elif line.startswith("ERROR"):
            log(line)
    proc.wait()
    new = [p for p in folder.glob("*.mp3") if p.stat().st_mtime >= started]
    for p in new:
        try:
            finish_song(p, name, settings["cover_radius"], log)
        except Exception as e:  # keep going with the other songs
            log(f"couldn't finish {p.name}: {e}")
    return new


def remember_unsent(files: list[Path]) -> None:
    state = config.load_state()
    state["unsent"] = sorted(set(state.get("unsent", [])) | {str(p) for p in files})
    config.save_state(state)


def add_song(url: str, folder_name: str, settings: dict, log=print) -> list[Path]:
    """Download one song into a folder (a playlist's or "Singles")."""
    log("Getting the song…")
    new = sync_playlist(folder_name, url, settings, log, single=True)
    remember_unsent(new)
    if not new:
        log("Nothing new: that song is already downloaded, or the link didn't work.")
    return new


def sync_all(settings: dict, log=print) -> dict[str, list[Path]]:
    """Sync every playlist and remember new songs as not yet sent to the iPhone."""
    results = {}
    for pl in settings["playlists"]:
        if pl.get("url"):  # folders like "Singles" have no playlist link to check
            results[pl["name"]] = sync_playlist(pl["name"], pl["url"], settings, log)
    remember_unsent([p for files in results.values() for p in files])
    from . import loudness
    for files in results.values():
        for p in files:
            try:
                loudness.measure_file(p)  # ready for volume leveling
            except Exception:
                pass
    from . import library
    names = [pl["name"] for pl in settings["playlists"]]
    library.write_playlist_files(settings["music_dir"], library.scan(settings["music_dir"], names))
    return results


def search(query: str, limit: int = 10) -> list[dict]:
    """Search YouTube by name. Returns [{id, title, channel, duration, url}] (nothing is downloaded)."""
    import json
    query = " ".join(query.split())[:200]  # one line, not too long
    if not query:
        return []
    cmd = _find_ytdlp() + ["--ignore-config", "--flat-playlist", "-J", "--no-warnings"]
    deno = _find_deno()
    if deno:
        cmd += ["--js-runtimes", f"deno:{deno}"]
    cmd += ["--", f"ytsearch{limit}:{query}"]  # the whole query is one search, never an option
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        entries = (json.loads(r.stdout or "null") or {}).get("entries") or []
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return []
    results = []
    for e in entries:
        vid = e.get("id") or ""
        if len(vid) == 11 and all(c.isalnum() or c in "-_" for c in vid):
            results.append({"id": vid, "title": e.get("title") or "", "duration": e.get("duration") or 0,
                            "channel": e.get("channel") or e.get("uploader") or "",
                            "url": f"https://www.youtube.com/watch?v={vid}"})
    return results
