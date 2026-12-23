"""Settings and file locations for Dropbeat."""
import json
import shutil
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "dropbeat"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
STATE_FILE = CONFIG_DIR / "state.json"
LOG_FILE = CONFIG_DIR / "sync.log"
OLD_DIR = Path.home() / ".config" / "music-sync"  # the earlier shell-script version

DEFAULTS = {
    "music_dir": str(Path.home() / "Music"),
    "iphone_address": "",
    "cover_radius": 58,  # corner roundness in pixels, on a 720px cover
    "playlists": [],     # [{"name": "...", "url": "..."}]
}


def archive_file(playlist_name: str) -> Path:
    """yt-dlp's list of songs already downloaded for this playlist."""
    return CONFIG_DIR / f"archive-{playlist_name}.txt"


def _migrate_from_music_sync(settings: dict) -> None:
    """Bring over playlists and download history from the old music-sync script."""
    old = OLD_DIR / "playlists.txt"
    if not old.exists():
        return
    for line in old.read_text().splitlines():
        if line.strip().startswith("#") or "|" not in line:
            continue
        name, url = (part.strip() for part in line.split("|", 1))
        if name and url:
            settings["playlists"].append({"name": name, "url": url})
            src = OLD_DIR / f"archive-{name}.txt"
            if src.exists():
                shutil.copy(src, archive_file(name))


def _read_json(path: Path):
    """A settings file that got damaged (a crash mid-save, a bad hand edit) is set aside, not a crash."""
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        if path.exists():
            path.replace(path.with_suffix(path.suffix + ".broken"))
        return None


def _write_json(path: Path, data) -> None:
    """Save to a temporary file first, then swap it in, so a crash can never leave half a file."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(path)


def load_settings() -> dict:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    saved = _read_json(SETTINGS_FILE) if SETTINGS_FILE.exists() else None
    if saved is not None:
        settings = {**DEFAULTS, **saved}
    else:
        settings = json.loads(json.dumps(DEFAULTS))
        _migrate_from_music_sync(settings)
        save_settings(settings)
    return settings


def save_settings(settings: dict) -> None:
    _write_json(SETTINGS_FILE, settings)


def load_state() -> dict:
    """Which songs still need sending to the iPhone. Created on first run."""
    return (_read_json(STATE_FILE) if STATE_FILE.exists() else None) or {}


def save_state(state: dict) -> None:
    _write_json(STATE_FILE, state)
