"""Shows a QR code. Scanning it opens a small download page for your songs on any phone on the same Wi-Fi.
The page only runs while the QR window is open, and its address has a random secret in it."""
import html
import secrets
import shutil
import socket
import threading
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import qrcode
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

PAGE_STYLE = """
body{margin:0;background:#1e1e20;color:#f2f2f2;font:16px -apple-system,system-ui,sans-serif}
h1{font-size:22px;margin:24px 20px 4px} h2{font-size:12px;letter-spacing:.12em;color:#8a8a8e;margin:22px 20px 6px}
p{color:#8a8a8e;margin:0 20px 10px;font-size:14px}
a.song{display:flex;gap:12px;align-items:center;padding:10px 20px;color:inherit;text-decoration:none;border-bottom:1px solid #2c2c30}
a.song b{display:block;font-weight:600} a.song span{color:#8a8a8e;font-size:14px}
.dl{margin-left:auto;color:#8a8a8e;font-size:22px}
a.all{display:inline-block;margin:0 20px 6px;padding:8px 16px;border-radius:18px;background:#e8e8e8;color:#111;
text-decoration:none;font-weight:600;font-size:14px}
"""


def lan_address() -> str:
    """This computer's address on the home network (no data is sent anywhere)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class SongServer:
    def __init__(self, groups: list[tuple[str, list]]):
        """groups: [(heading, [Song, ...]), ...]"""
        self.token = secrets.token_urlsafe(16)  # 128 bits: can't be guessed
        self.files: list[Path] = []
        self.groups = []
        for heading, songs in groups:
            items = []
            for song in songs:
                self.files.append(song.path)
                items.append((len(self.files) - 1, song))
            if items:
                self.groups.append((heading, items))
        server = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "Dropbeat"
            sys_version = ""

            def log_message(self, *args):
                pass

            def end_headers(self):
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                super().end_headers()

            def do_GET(self):
                parts = self.path.split("?", 1)[0].strip("/").split("/")
                if not parts or not secrets.compare_digest(parts[0].encode(), server.token.encode()) or len(parts) > 3:
                    self.send_error(404)
                    return
                if len(parts) == 1:
                    body = server.page().encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parts[1] == "zip" and len(parts) == 3:
                    server.send_zip(self, parts[2])
                    return
                try:
                    path = server.files[int(parts[1])]
                except (ValueError, IndexError):
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(path.stat().st_size))
                quoted = urllib.parse.quote(path.name)
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quoted}")
                self.end_headers()
                try:
                    with open(path, "rb") as f:
                        shutil.copyfileobj(f, self.wfile)  # stream it, don't load whole songs into memory
                except (BrokenPipeError, ConnectionResetError):
                    pass

        # only on the home network address (not every network the computer is on, like a VPN)
        self.httpd = ThreadingHTTPServer((lan_address(), 0), Handler)
        self.url = f"http://{lan_address()}:{self.httpd.server_address[1]}/{self.token}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def send_zip(self, handler, group: str):
        """Stream one playlist as a zip (songs plus its playlist file) without loading it all into memory."""
        try:
            heading, items = self.groups[int(group)]
        except (ValueError, IndexError):
            handler.send_error(404)
            return
        handler.send_response(200)
        handler.send_header("Content-Type", "application/zip")
        quoted = urllib.parse.quote(f"{heading}.zip")
        handler.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quoted}")
        handler.end_headers()
        try:
            with zipfile.ZipFile(handler.wfile, "w", zipfile.ZIP_STORED) as zf:  # mp3s don't shrink, so no compressing
                lines = ["#EXTM3U", f"#PLAYLIST:{heading}"]
                for _, song in items:
                    zf.write(song.path, f"{heading}/{song.path.name}")
                    lines += [f"#EXTINF:-1,{song.artist} - {song.title}", song.path.name]
                zf.writestr(f"{heading}/{heading}.m3u8", "\n".join(lines) + "\n")
        except (BrokenPipeError, ConnectionResetError):
            pass  # the phone stopped the download

    def page(self) -> str:
        out = [f"<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
               f"<title>Dropbeat</title><style>{PAGE_STYLE}</style><h1>dropbeat</h1>"
               "<p>Tap a song to download it. On iPhone, open it from the Files app with VLC.</p>"]
        for g, (heading, items) in enumerate(self.groups):
            out.append(f"<h2>{html.escape(heading.upper())}</h2>")
            out.append(f"<a class=all href='/{self.token}/zip/{g}'>Download all {len(items)} (zip)</a>")
            for i, song in items:
                out.append(f"<a class=song href='/{self.token}/{i}'><div><b>{html.escape(song.title)}</b>"
                           f"<span>{html.escape(song.artist)}</span></div><div class=dl>↓</div></a>")
        return "".join(out)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def qr_pixmap(text: str, size: int = 280) -> QPixmap:
    qr = qrcode.QRCode(border=2)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    pm = QPixmap(size, size)
    pm.fill(Qt.white)
    p = QPainter(pm)
    cell = size / n
    for y, row in enumerate(matrix):
        for x, on in enumerate(row):
            if on:
                p.fillRect(QRectF(x * cell, y * cell, cell + 0.5, cell + 0.5), QColor("black"))
    p.end()
    return pm


class QrDialog(QDialog):
    def __init__(self, groups, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Get songs on any phone")
        self.server = SongServer(groups)
        code = QLabel()
        code.setPixmap(qr_pixmap(self.server.url))
        code.setAlignment(Qt.AlignCenter)
        title = QLabel("Scan with your phone's camera")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignCenter)
        hint = QLabel("Your phone needs to be on the same Wi-Fi.\n"
                      "The page stops working when you close this window.")
        hint.setObjectName("muted")
        hint.setAlignment(Qt.AlignCenter)
        link = QLabel(self.server.url)
        link.setObjectName("muted")
        link.setAlignment(Qt.AlignCenter)
        link.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)
        for w in (title, code, hint, link):
            layout.addWidget(w)

    def done(self, result):
        self.server.stop()
        super().done(result)
