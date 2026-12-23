"""Ways to get songs onto an Android phone.
USB uses KDE's built-in phone support (MTP): set the phone to "File transfer" when you plug it in."""
import shutil
import subprocess
import urllib.parse
import webbrowser
from pathlib import Path


class AndroidError(Exception):
    """A problem explained in plain words, ready to show to the user."""


def _kio(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["kioclient", "--noninteractive", "--platform", "offscreen", *args],
                          capture_output=True, text=True, timeout=120)


def _ls(url: str) -> list[str]:
    r = _kio("ls", url)
    return [line.strip().rstrip("/") for line in r.stdout.splitlines() if line.strip() and line.strip() != "."]


def _url(*parts: str) -> str:
    return "mtp:/" + "/".join(urllib.parse.quote(p) for p in parts)


def find_phone() -> tuple[str, str]:
    """(phone name, storage name) of the first Android phone plugged in."""
    if not shutil.which("kioclient"):
        raise AndroidError("KDE's file tools (kioclient) aren't installed.")
    phones = [p for p in _ls("mtp:/") if "iphone" not in p.lower() and "apple" not in p.lower()]
    if not phones:
        raise AndroidError("No Android phone found. Plug it in, unlock it, and pick \"File transfer\" "
                           "in the USB notification on the phone.")
    storages = _ls(_url(phones[0]))
    if not storages:
        raise AndroidError("The phone is plugged in but locked or not in \"File transfer\" mode. "
                           "Unlock it and pick \"File transfer\" in the USB notification.")
    return phones[0], storages[0]


def send_usb(files: list[tuple[str, str]], log=print) -> list[str]:
    """files: [(path, playlist name)]. Copies into Music/<playlist>/ on the phone. Returns paths sent."""
    phone, storage = find_phone()
    log(f"Copying to {phone}…")
    _kio("mkdir", _url(phone, storage, "Music"))
    made, sent = set(), []
    for i, (path, playlist) in enumerate(files, 1):
        if playlist not in made:
            _kio("mkdir", _url(phone, storage, "Music", playlist))
            made.add(playlist)
        log(f"Copying {i} of {len(files)} over USB: {Path(path).stem}")
        r = subprocess.run(["kioclient", "--noninteractive", "--platform", "offscreen", "--overwrite", "copy",
                            Path(path).as_uri(), _url(phone, storage, "Music", playlist, Path(path).name)],
                           capture_output=True, text=True, timeout=600)
        if r.returncode == 0:
            sent.append(path)
        else:
            log(f"Couldn't copy {Path(path).name}: {r.stderr.strip()[:120]}")
    return sent


def open_vlc_remote(address: str) -> None:
    """VLC for Android's "Remote access" page asks for a code shown on the phone, so open it in the
    browser; songs can then be dragged from Dropbeat straight onto that page."""
    if not address.startswith(("http://", "https://")):
        address = "http://" + address
    webbrowser.open(address)


SYNCTHING_STEPS = """<b>Syncthing</b> keeps your Music folder and a folder on your phone the same,
by itself, over Wi-Fi. New songs Dropbeat downloads show up on the phone on their own.<br><br>
1. Install <b>Syncthing</b> on this computer (free, in Discover) and open it.<br>
2. On the phone, install a Syncthing app from the Play Store or F-Droid (free).<br>
3. In Syncthing on the computer, click <b>Add Folder</b> and pick your Music folder:<br>
&nbsp;&nbsp;&nbsp;<tt>{music_dir}</tt><br>
4. Click <b>Add Remote Device</b> and scan the QR code shown in the phone app.<br>
5. Share the Music folder with the phone, and accept it on the phone.<br><br>
That's it. Songs keep their covers, and the playlist files make them show up as playlists."""
