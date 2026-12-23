"""Volume leveling: measures how loud each song sounds (the LUFS standard that Spotify and YouTube use)
and works out how much to turn it up or down so every song plays at about the same loudness.
Results are saved, so each song is only measured once."""
import json
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np
from scipy.signal import sosfilt

from . import config

CACHE = config.CONFIG_DIR / "loudness.json"
TARGET_LUFS = -11.0   # a little under most rap/pop masters, so loud songs come down and quiet ones come up
MAX_BOOST = 4.0       # never turn a quiet song up by more than this (the limiter catches the peaks)
MAX_CUT = -12.0
_lock = threading.Lock()


def _biquad(b, a):
    return np.array([b[0] / a[0], b[1] / a[0], b[2] / a[0], 1.0, a[1] / a[0], a[2] / a[0]])


def _k_weighting(fs: int) -> np.ndarray:
    """The 'how our ears hear loudness' filter from the ITU-R BS.1770 standard."""
    # high shelf: +4 dB above about 1.5 kHz
    g, q, fc = 4.0, 1 / np.sqrt(2), 1500.0
    A = 10 ** (g / 40)
    w0 = 2 * np.pi * fc / fs
    alpha = np.sin(w0) / (2 * q)
    c, sa = np.cos(w0), 2 * np.sqrt(A) * alpha
    shelf = _biquad([A * ((A + 1) + (A - 1) * c + sa), -2 * A * ((A - 1) + (A + 1) * c), A * ((A + 1) + (A - 1) * c - sa)],
                    [(A + 1) - (A - 1) * c + sa, 2 * ((A - 1) - (A + 1) * c), (A + 1) - (A - 1) * c - sa])
    # high pass at 38 Hz
    q, fc = 0.5, 38.0
    w0 = 2 * np.pi * fc / fs
    alpha = np.sin(w0) / (2 * q)
    c = np.cos(w0)
    hp = _biquad([(1 + c) / 2, -(1 + c), (1 + c) / 2], [1 + alpha, -2 * c, 1 - alpha])
    return np.array([shelf, hp])


def measure(frames: np.ndarray, fs: int) -> float | None:
    """Integrated loudness in LUFS of stereo float audio (with the standard's silence gating)."""
    if len(frames) < fs:
        return None
    y = sosfilt(_k_weighting(fs), frames, axis=0)
    block, hop = int(0.4 * fs), int(0.1 * fs)
    sq = np.concatenate([np.zeros((1, y.shape[1])), np.cumsum(y.astype(np.float64) ** 2, axis=0)])
    starts = np.arange(0, len(y) - block + 1, hop)
    z = (sq[starts + block] - sq[starts]) / block          # mean square per block, per channel
    lk = -0.691 + 10 * np.log10(z.sum(axis=1) + 1e-12)
    keep = lk > -70
    if not keep.any():
        return None
    rel = -0.691 + 10 * np.log10(z[keep].sum(axis=1).mean()) - 10
    keep &= lk > rel
    if not keep.any():
        return None
    return float(-0.691 + 10 * np.log10(z[keep].sum(axis=1).mean()))


def gain_db(lufs: float | None) -> float:
    if lufs is None:
        return 0.0
    return max(MAX_CUT, min(MAX_BOOST, TARGET_LUFS - lufs))


def _load() -> dict:
    try:
        return json.loads(CACHE.read_text())
    except (OSError, ValueError):
        return {}


def cached(path: Path) -> float | None:
    """The saved loudness of a song, or None if it hasn't been measured (or the file changed)."""
    entry = _load().get(str(path))
    try:
        if entry and abs(entry[0] - path.stat().st_mtime) < 1:
            return entry[1]
    except OSError:
        pass
    return None


def remember(path: Path, lufs: float) -> None:
    with _lock:
        data = _load()
        try:
            data[str(path)] = [path.stat().st_mtime, round(lufs, 2)]
        except OSError:
            return
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(data))


def measure_file(path: Path) -> float | None:
    """Decode a song with ffmpeg (at a lower sample rate, which is plenty for loudness) and measure it."""
    fs = 22050
    raw = subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-v", "error", "-i", str(path),
                          "-f", "f32le", "-ac", "2", "-ar", str(fs), "-"],
                         capture_output=True, stdin=subprocess.DEVNULL).stdout
    frames = np.frombuffer(raw[: len(raw) - len(raw) % 8], np.float32).reshape(-1, 2)
    lufs = measure(frames, fs)
    if lufs is not None:
        remember(path, lufs)
    return lufs


def scan_missing(paths: list[Path], stop: threading.Event | None = None) -> int:
    """Measure every song that hasn't been measured yet (run in the background). Returns how many."""
    done = 0
    for p in paths:
        if stop is not None and stop.is_set():
            break
        if cached(p) is None:
            measure_file(p)
            done += 1
    return done
