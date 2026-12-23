"""The equalizer: 10 bands, presets named by genre, and the sound processing.

Each band is a gentle "peaking" filter (one octave wide). To keep boosted presets from distorting,
the whole sound is turned down by just enough to make room for the boost, and a soft limiter
catches the rare loud peak that would still clip."""
import numpy as np
from scipy.signal import sosfilt, sosfreqz

BANDS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
BAND_LABELS = ["31", "62", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"]
MAX_GAIN = 12.0
Q = 1.1  # band width: about one octave, smooth and musical

# name, hint (shown in grey), gains in dB for BANDS
PRESETS = [
    ("Flat", "Off", [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]),
    ("Rap", "Bass", [5, 4.5, 3, 0.5, -1, -0.5, 0.5, 1.5, 1.5, 1]),
    ("Hip-Hop", "Punchy bass", [4, 4, 2.5, 1, -0.5, -0.5, 1, 1.5, 1.5, 1.5]),
    ("Trap", "Deep 808s", [6, 5, 2, -0.5, -1.5, -1, 0, 1.5, 2, 2]),
    ("Drill", "Sub bass", [5.5, 4.5, 1.5, -1, -1.5, -0.5, 0.5, 2, 2, 1.5]),
    ("R&B", "Smooth bass", [3, 3, 2, 1, 0, 0, 0.5, 1, 1.5, 1.5]),
    ("Pop", "Bright", [1.5, 1.5, 1, 0, -0.5, 0, 1, 2, 2, 2]),
    ("EDM", "Club bass", [5, 4, 1.5, 0, -1, 0, 0.5, 1.5, 2.5, 2.5]),
    ("Rock", "Guitars", [3, 2.5, 1, -0.5, -1, 0, 1.5, 2, 2.5, 2]),
    ("Acoustic", "Warm", [1, 1.5, 2, 1.5, 0.5, 0, 0.5, 1, 1, 0.5]),
    ("Vocal", "Clear voices", [-1, -1, -0.5, 0, 1, 2, 2.5, 2, 1, 0]),
    ("Lo-fi", "Chill", [2, 2, 1.5, 1, 0, -0.5, -1, -1.5, -2, -2.5]),
    ("Late night", "Low volume", [4, 3, 1.5, 0, -1, -1, 0, 1, 1.5, 1.5]),
]
PRESET_NAMES = [p[0] for p in PRESETS]


def preset_gains(name: str) -> list[float]:
    for n, _, gains in PRESETS:
        if n == name:
            return list(gains)
    return [0.0] * len(BANDS)


def _peaking(f0: float, gain_db: float, fs: int) -> np.ndarray:
    """One band (a standard 'peaking EQ' biquad), as one second-order section."""
    a = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * f0 / fs
    alpha = np.sin(w0) / (2 * Q)
    b0, b1, b2 = 1 + alpha * a, -2 * np.cos(w0), 1 - alpha * a
    a0, a1, a2 = 1 + alpha / a, -2 * np.cos(w0), 1 - alpha / a
    return np.array([b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0])


def design(gains: list[float], fs: int) -> np.ndarray:
    return np.array([_peaking(f, g, fs) for f, g in zip(BANDS, gains)])


def response_peak_db(gains: list[float], fs: int = 44100) -> float:
    """Highest boost the whole curve reaches (bands overlap, so it can be more than one slider)."""
    w, h = sosfreqz(design(gains, fs), worN=4096, fs=fs)
    audible = (w >= 20) & (w <= 20000)
    return float(20 * np.log10(np.abs(h[audible]).max()))


def headroom_db(gains: list[float], fs: int = 44100) -> float:
    """How much to turn the sound down first: by the full height of the boost. Most songs are already mastered
    right up to full volume, so this is what keeps a boost clean. Tested on real songs: squeezing out more
    loudness with the limiter made the bass pump and gained almost nothing."""
    return -1.0 * max(0.0, response_peak_db(gains, fs))


class Limiter:
    """A look-ahead peak limiter: it sees a loud peak coming (10 ms early) and smoothly turns the volume down
    just enough, holds it briefly so it doesn't "pump" on bass hits, then eases back up. Unlike clipping,
    it adds no distortion."""

    def __init__(self, fs: int, threshold_db: float = -1.0, lookahead_ms: float = 10.0, hold_ms: float = 40.0):
        self.thr = 10 ** (threshold_db / 20)
        self.L = int(fs * lookahead_ms / 1000)
        self.H = int(fs * hold_ms / 1000)
        self.reset()

    def reset(self):
        self.tail = np.zeros((self.H + 2 * self.L, 2), np.float32)
        self.reduction_db = 0.0  # deepest turn-down in the last chunk (for tests)

    def process(self, x: np.ndarray) -> np.ndarray:
        L, H, n = self.L, self.H, len(x)
        T = len(self.tail)
        xb = np.concatenate([self.tail, x])
        need = np.minimum(1.0, self.thr / np.maximum(np.abs(xb).max(axis=1), 1e-9))
        # gm[j] = lowest gain needed from H samples before j to L samples after it (look-ahead + hold)
        gm = np.lib.stride_tricks.sliding_window_view(need, H + L).min(axis=1)  # gm[k] covers need[k : k+H+L]
        # each output sample i uses the average of the L windows that all contain i, so it is never louder
        # than allowed, and the gain changes smoothly over 10 ms
        c = np.concatenate([[0.0], np.cumsum(gm, dtype=np.float64)])
        out = np.arange(T - L, T - L + n)          # output samples (the sound is delayed by L)
        k_hi = out - H + 1                          # window starting at i-H ... ends at i+L-1
        gs = (c[k_hi] - c[k_hi - L]) / L
        self.reduction_db = float(-20 * np.log10(max(gs.min(), 1e-9)))
        self.tail = xb[-T:]
        return (xb[out] * gs[:, None]).astype(np.float32)


def soft_limit(x: np.ndarray, threshold: float = 0.98) -> np.ndarray:
    """Last-resort safety net after the limiter (should almost never do anything)."""
    return np.clip(x, -threshold, threshold)


class Equalizer:
    """Processes stereo float audio in chunks, keeping filter state between chunks (no clicks)."""

    def __init__(self, fs: int = 44100):
        self.fs = fs
        self.enabled = False
        self.set_gains([0.0] * len(BANDS))

    def set_gains(self, gains: list[float]):
        gains = (list(gains) + [0.0] * len(BANDS))[:len(BANDS)]  # always exactly 10, even from a damaged settings file
        self.gains = [max(-MAX_GAIN, min(MAX_GAIN, float(g))) for g in gains]
        self.sos = design(self.gains, self.fs)
        self.pre = 10 ** (headroom_db(self.gains, self.fs) / 20)
        if not hasattr(self, "zi"):
            self.reset()

    def reset(self):
        self.zi = np.zeros((len(BANDS), 2, 2))  # sections x state x channels

    def process(self, frames: np.ndarray) -> np.ndarray:
        """frames: shape (n, 2), float32. The player's limiter runs after this and catches any peaks."""
        if not self.enabled or not any(self.gains):
            return frames
        y, self.zi = sosfilt(self.sos, frames * self.pre, axis=0, zi=self.zi)
        return y.astype(np.float32)
