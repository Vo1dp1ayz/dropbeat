"""Lyrics: uses lyrics saved inside the song file if there are any, otherwise looks the song up on LRCLIB
(lrclib.net, a free lyrics site; only the song's title, artist, album and length are sent).
Found lyrics are saved, so each song is only looked up once."""
import hashlib
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

from mutagen.id3 import ID3

CACHE_DIR = Path.home() / ".cache" / "dropbeat" / "lyrics"
API = "https://lrclib.net/api"
HEADERS = {"User-Agent": "Dropbeat (desktop music player)"}
_LRC = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")


def clean_title(title: str) -> str:
    """'Story Of My Life (feat. Trippie Redd) [Official Video]' -> 'Story Of My Life'"""
    t = re.sub(r"\s*[\(\[][^)\]]*(feat|ft\.|with |official|video|audio|lyric|visuali[sz]er|prod\.?)[^)\]]*[\)\]]", "",
               title, flags=re.I)
    t = re.sub(r"\s+(feat\.?|ft\.?)\s.*$", "", t, flags=re.I)
    return t.strip() or title


def main_artist(artist: str) -> str:
    return re.split(r",|&| x | feat\.?| ft\.?", artist, flags=re.I)[0].strip()


def parse_lrc(text: str) -> list[tuple[int, str]]:
    lines = []
    for raw in text.splitlines():
        stamps = _LRC.findall(raw)
        words = _LRC.sub("", raw).strip()
        for m, s in stamps:
            lines.append((int((int(m) * 60 + float(s)) * 1000), words))
    lines.sort()
    return lines


def _cache_file(path: Path) -> Path:
    key = re.search(r"\[([\w-]{11})\]\.mp3$", path.name)
    name = key.group(1) if key else hashlib.sha1(str(path).encode()).hexdigest()[:16]
    return CACHE_DIR / f"{name}.json"


def _from_tags(path: Path) -> dict | None:
    try:
        tags = ID3(path)
    except Exception:
        return None
    for frame in tags.getall("SYLT"):
        lines = [(int(ms), text.strip()) for text, ms in frame.text]
        if lines:
            return {"synced": lines, "plain": "\n".join(t for _, t in lines)}
    for frame in tags.getall("USLT"):
        text = str(frame.text).strip()
        if text:
            synced = parse_lrc(text)
            return {"synced": synced, "plain": "\n".join(t for _, t in synced)} if synced else {"synced": [], "plain": text}
    return None


def _get(url: str):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def _pick(result: dict) -> dict | None:
    if result.get("instrumental"):
        return {"synced": [], "plain": "", "instrumental": True}
    synced = parse_lrc(result.get("syncedLyrics") or "")
    plain = (result.get("plainLyrics") or "").strip()
    if synced or plain:
        return {"synced": synced, "plain": plain or "\n".join(t for _, t in synced)}
    return None


class LookupFailed(Exception):
    pass


def _lookup(title: str, artist: str, album: str, seconds: int) -> dict | None:
    t, a = clean_title(title), main_artist(artist)
    query = {"track_name": t, "artist_name": a, "duration": seconds}
    if album:
        query["album_name"] = album
    try:
        found = _pick(_get(f"{API}/get?{urllib.parse.urlencode(query)}"))
        if found:
            return found
    except Exception:
        pass
    try:
        results = _get(f"{API}/search?{urllib.parse.urlencode({'track_name': t, 'artist_name': a})}")
    except Exception:
        raise LookupFailed  # no internet or the site is down: try again next time
    # closest length first, and only ones within 10 seconds (so we don't show another version's words)
    results = [r for r in results if abs((r.get("duration") or 0) - seconds) <= 10]
    results.sort(key=lambda r: (not r.get("syncedLyrics"), abs((r.get("duration") or 0) - seconds)))
    for r in results:
        found = _pick(r)
        if found:
            return found
    return None


def find(song, duration_ms: int) -> dict | None:
    """{'synced': [(ms, line), ...], 'plain': '...'} or None if no lyrics were found."""
    try:
        return _find(song, duration_ms)
    except LookupFailed:
        return None  # not saved, so it's looked up again later


def _find(song, duration_ms: int) -> dict | None:
    """Like find, but raises LookupFailed when the lyrics site can't be reached."""
    cache = _cache_file(song.path)
    if cache.exists():
        try:
            data = json.loads(cache.read_text())
            data["synced"] = [tuple(x) for x in data.get("synced", [])]
            return data if (data.get("synced") or data.get("plain") or data.get("instrumental")) else None
        except ValueError:
            pass
    data = _from_tags(song.path) or _lookup(song.title, song.artist, song.album, round(duration_ms / 1000))
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data or {"synced": [], "plain": ""}))  # remember "not found" too
    except OSError:
        pass
    return data


def save_all(songs, log) -> int:
    """Look up lyrics for every song not saved yet, so they show offline later. Returns how many were saved."""
    import time
    from mutagen import File as AudioFile
    todo = [s for s in songs if not _cache_file(s.path).exists()]
    saved = 0
    for i, song in enumerate(todo, 1):
        log(f"Saving lyrics for offline: {i} of {len(todo)}")
        try:
            length_ms = int(AudioFile(song.path).info.length * 1000)
        except Exception:
            length_ms = 0
        try:
            if _find(song, length_ms):  # None means this song has no lyrics: carry on with the next one
                saved += 1
        except LookupFailed:
            log("Lost the internet connection. Lyrics saved so far are kept.")
            break
        time.sleep(0.3)  # be gentle with the free lyrics site
    return saved
