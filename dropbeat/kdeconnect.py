"""Sends songs to a phone paired with KDE Connect (iPhone or Android)."""
import shutil
import subprocess


def installed() -> bool:
    return shutil.which("kdeconnect-cli") is not None


def reachable_devices() -> list[tuple[str, str]]:
    """Paired phones that are on the same Wi-Fi right now, as (id, name)."""
    if not installed():
        return []
    out = subprocess.run(["kdeconnect-cli", "-a", "--id-name-only"], capture_output=True, text=True).stdout
    devices = []
    for line in out.splitlines():
        if " " in line.strip():
            dev_id, name = line.strip().split(" ", 1)
            devices.append((dev_id, name))
    return devices


def send(device_id: str, files: list[str], log=print) -> list[str]:
    sent = []
    for i, f in enumerate(files, 1):
        log(f"Sending {i} of {len(files)} with KDE Connect")
        r = subprocess.run(["kdeconnect-cli", "-d", device_id, "--share", f], capture_output=True, text=True)
        if r.returncode == 0:
            sent.append(f)
        else:
            log(f"KDE Connect couldn't send {f}: {r.stderr.strip()}")
    return sent
