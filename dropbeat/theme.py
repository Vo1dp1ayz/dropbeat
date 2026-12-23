"""Looks: ready-made themes, see-through window, optional photo background."""
import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

# Each theme: background tint, accent color, text color, and how see-through the window is (0-100).
THEMES = {
    "Glass":    {"tint": "#1e1e20", "accent": "#e8e8e8", "text": "#f2f2f2", "opacity": 82},  # same as Dolphin
    "Midnight": {"tint": "#0b1020", "accent": "#7aa2f7", "text": "#e6e9f5", "opacity": 80},
    "Ember":    {"tint": "#1a0f0c", "accent": "#ff8a5c", "text": "#f6e9e4", "opacity": 82},
    "Mint":     {"tint": "#0c1714", "accent": "#5dcaa5", "text": "#e4f3ee", "opacity": 82},
    "Rose":     {"tint": "#1a0f15", "accent": "#ed93b1", "text": "#f7e8ee", "opacity": 82},
    "Void":     {"tint": "#000000", "accent": "#ffffff", "text": "#ffffff", "opacity": 100},
}

DEFAULT_LOOK = {"theme": "Glass", "opacity": None, "background_image": "", "image_dim": 55, "blur": False}


def look(settings: dict) -> dict:
    merged = {**DEFAULT_LOOK, **settings.get("look", {})}
    theme = THEMES.get(merged["theme"], THEMES["Glass"])
    if merged["opacity"] is None:
        merged["opacity"] = theme["opacity"]
    return {**theme, **merged}


def stylesheet(lk: dict) -> str:
    text, accent = QColor(lk["text"]), QColor(lk["accent"])
    t = text.name()
    muted = f"rgba({text.red()},{text.green()},{text.blue()},0.55)"
    faint = f"rgba({text.red()},{text.green()},{text.blue()},0.08)"
    hover = f"rgba({text.red()},{text.green()},{text.blue()},0.14)"
    acc = accent.name()
    on_acc = "#111111" if accent.lightness() > 140 else "#ffffff"
    return f"""
    * {{ color: {t}; font-size: 13px; }}
    QMainWindow, QWidget#root, QStatusBar {{ background: transparent; }}
    QLabel#title {{ font-size: 18px; font-weight: 600; letter-spacing: 0.5px; }}
    QLabel#muted, QLabel#section, QLabel#eqFreq, QLabel#eqHint {{ color: {muted}; }}
    QLabel#eqFreq {{ font-size: 11px; }}
    QLabel#offlineBadge {{ background: rgba(255,170,60,0.18); color: #ffb35c; border-radius: 9px; padding: 2px 9px; font-size: 11px; font-weight: 600; }}
QLabel#npTitle {{ font-size: 24px; font-weight: 700; }}
    QLabel#npArtist {{ font-size: 15px; color: {muted}; }}
    QLabel#statBig {{ font-size: 22px; font-weight: 700; }}
    QLabel#eqHint {{ font-size: 11px; }}
    QLabel#eqValue {{ font-size: 11px; font-weight: 600; }}
    QDialog#eqWindow {{ background: transparent; }}
    QCheckBox {{ spacing: 6px; }}
    QCheckBox::indicator {{ width: 30px; height: 16px; border-radius: 8px; background: {hover}; }}
    QCheckBox::indicator:checked {{ background: {acc}; }}
    QComboBox {{ background: {faint}; border: none; border-radius: 15px; padding: 5px 12px; }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QLabel#section {{ font-size: 11px; letter-spacing: 1px; padding: 6px 10px 2px; }}
    QListView, QListWidget {{ background: transparent; border: none; outline: none; }}
    QListWidget::item {{ padding: 8px 10px; border-radius: 8px; color: {muted}; }}
    QListWidget::item:hover {{ background: {faint}; }}
    QListWidget::item:selected {{ background: {hover}; color: {t}; }}
    QListView::item {{ border-radius: 12px; padding: 6px; color: {t}; }}
    QListView::item:hover {{ background: {faint}; }}
    QListView::item:selected {{ background: {hover}; color: {t}; }}
    QLineEdit {{ background: {faint}; border: none; border-radius: 15px; padding: 6px 12px; }}
    QLineEdit:focus {{ background: {hover}; }}
    QPushButton {{ background: {faint}; border: none; border-radius: 15px; padding: 6px 16px; }}
    QPushButton:hover {{ background: {hover}; }}
    QPushButton:disabled {{ color: {muted}; }}
    QPushButton#primary, QPushButton#splitMain, QPushButton#splitArrow {{ background: {acc}; color: {on_acc}; font-weight: 600; }}
    QPushButton#primary:disabled, QPushButton#splitMain:disabled, QPushButton#splitArrow:disabled {{ background: {hover}; color: {muted}; }}
    QPushButton#splitMain {{ border-top-right-radius: 0; border-bottom-right-radius: 0; padding-right: 12px; }}
    QPushButton#splitArrow {{ border-top-left-radius: 0; border-bottom-left-radius: 0; padding: 6px 10px 6px 8px;
                              border-left: 1px solid rgba(0, 0, 0, 0.18); }}
    QPushButton::menu-indicator {{ image: none; width: 0; }}
    QPushButton#ghost {{ background: transparent; color: {muted}; text-align: left; padding: 8px 10px; }}
    QPushButton#ghost:hover {{ color: {t}; background: {faint}; }}
    QToolButton {{ background: transparent; border: none; border-radius: 16px; padding: 4px; }}
    QToolButton:hover {{ background: {faint}; }}
    QSlider::groove:horizontal {{ height: 4px; background: {hover}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {acc}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; background: {t}; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; }}
    QScrollBar::handle:vertical {{ background: {hover}; border-radius: 4px; min-height: 30px; }}
    QSlider::groove:vertical {{ width: 4px; background: {faint}; border-radius: 2px; }}
    QSlider::sub-page:vertical {{ background: {faint}; border-radius: 2px; }}
    QSlider::add-page:vertical {{ background: {faint}; border-radius: 2px; }}
    QSlider::handle:vertical {{ background: {acc}; height: 14px; width: 14px; margin: 0 -5px; border-radius: 7px; }}
    QPushButton:checked {{ background: {acc}; color: {on_acc}; }}
    QScrollBar:horizontal {{ background: transparent; height: 6px; }}
    QScrollBar::handle:horizontal {{ background: {hover}; border-radius: 3px; min-width: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ background: none; height: 0; width: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
    QStatusBar {{ color: {muted}; }}
    QMenu, QDialog, QMessageBox, QInputDialog {{ background: {QColor(lk['tint']).lighter(140).name()}; }}
    QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {hover}; }}
    QComboBox {{ background: {faint}; border: none; border-radius: 15px; padding: 6px 12px; }}
    QComboBox QAbstractItemView {{ background: {QColor(lk['tint']).lighter(140).name()}; selection-background-color: {hover}; }}
    """


def desktop_wallpaper() -> str | None:
    """The image Plasma is showing on the desktop, if any."""
    cfg = Path.home() / ".config/plasma-org.kde.plasma.desktop-appletsrc"
    if not cfg.exists():
        return None
    for line in cfg.read_text(errors="ignore").splitlines():
        if line.startswith("Image="):
            path = line.split("=", 1)[1].removeprefix("file://")
            if Path(path).is_file():
                return path
    return None


def blurred(pixmap: QPixmap, size, strength: int = 40) -> QPixmap:
    """Frosted-glass blur: shrink a lot, then scale back up smoothly (twice, for softness)."""
    full = pixmap.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    small = full
    for _ in range(2):
        small = small.scaled(max(1, full.width() // strength), max(1, full.height() // strength),
                             Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        small = small.scaled(full.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return small


class Backdrop(QWidget):
    """Paints the window's background: a photo, or frosted glass made from the desktop wallpaper,
    then the theme tint at the chosen see-through level."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("root")
        self.lk = None
        self.photo: QPixmap | None = None
        self.glass: QPixmap | None = None  # blurred wallpaper, the size of the screen

    def set_look(self, lk: dict):
        self.lk = lk
        path = lk.get("background_image")
        self.photo = QPixmap(path) if path else None
        if self.photo is not None and self.photo.isNull():
            self.photo = None
        self.glass = None
        if not self.photo and lk.get("blur"):
            wall = desktop_wallpaper()
            screen = self.screen() or QGuiApplication.primaryScreen()
            if wall and screen:
                self.glass = blurred(QPixmap(wall), screen.geometry().size())
        self.update()

    def paintEvent(self, event):
        if not self.lk:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = self.rect()
        if self.glass and not self.photo:
            # show the piece of blurred wallpaper that sits behind the window
            screen = self.screen().geometry()
            top_left = self.mapToGlobal(QPoint(0, 0)) - screen.topLeft()
            p.drawPixmap(0, 0, self.glass, top_left.x(), top_left.y(), r.width(), r.height())
        if self.photo:
            scaled = self.photo.scaled(r.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            x, y = (scaled.width() - r.width()) // 2, (scaled.height() - r.height()) // 2
            p.drawPixmap(0, 0, scaled, x, y, r.width(), r.height())
            tint = QColor(self.lk["tint"])
            tint.setAlphaF(self.lk["image_dim"] / 100)
        else:
            tint = QColor(self.lk["tint"])
            tint.setAlphaF(self.lk["opacity"] / 100)
        p.fillRect(QRectF(r), tint)
        p.end()


def request_blur(window, enabled: bool) -> None:
    """Ask KDE to blur what's behind the see-through window (works when running through X11/XWayland)."""
    if not shutil.which("xprop"):
        return
    wid = str(int(window.winId()))
    if enabled:
        # one rectangle (x, y, width, height) bigger than any screen = blur the whole window
        subprocess.run(["xprop", "-id", wid, "-f", "_KDE_NET_WM_BLUR_BEHIND_REGION", "32c",
                        "-set", "_KDE_NET_WM_BLUR_BEHIND_REGION", "0,0,20000,20000"], stderr=subprocess.DEVNULL)
    else:
        subprocess.run(["xprop", "-id", wid, "-remove", "_KDE_NET_WM_BLUR_BEHIND_REGION"], stderr=subprocess.DEVNULL)
