"""Sends songs to VLC on an iPhone through VLC's "Sharing via WiFi" page."""
import http.client
import urllib.request
import uuid
from pathlib import Path


def normalize(address: str) -> str:
    address = address.strip().rstrip("/")
    if not address.startswith(("http://", "https://")):
        address = "http://" + address
    return address


def is_reachable(address: str) -> bool:
    """True when VLC's sharing page answers (VLC open, sharing on, phone unlocked)."""
    try:
        with urllib.request.urlopen(normalize(address) + "/", timeout=4) as r:
            return r.status == 200
    except (OSError, ValueError, http.client.HTTPException):  # no answer, or a mistyped address
        return False


def upload(address: str, path: Path) -> None:
    """Upload one file the same way VLC's web page does. Raises OSError on failure."""
    boundary = uuid.uuid4().hex
    # a file name can't contain quotes or line breaks inside the header (that could break or change the request)
    safe = "".join(c for c in path.name if c not in '"\\\r\n') or "song.mp3"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="files[]"; filename="{safe}"\r\n'
        f"Content-Type: {'audio/x-mpegurl' if path.suffix == '.m3u8' else 'audio/mpeg'}\r\n\r\n"
    ).encode()
    body = head + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        normalize(address) + "/upload.json", data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            if r.status >= 300:
                raise OSError(f"VLC answered {r.status}")
    except http.client.HTTPException as e:
        raise OSError(f"VLC gave a strange answer ({type(e).__name__})") from e
