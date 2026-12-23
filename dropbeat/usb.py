"""Sends songs straight into VLC on an iPhone plugged in with a USB cable (no Wi-Fi needed)."""
import asyncio
import inspect
from pathlib import Path

VLC_APP = "org.videolan.vlc-ios"


class UsbError(Exception):
    """A problem explained in plain words, ready to show to the user."""


async def _maybe(result):
    return await result if inspect.isawaitable(result) else result


async def _send(files: list[str], log) -> list[str]:
    try:
        from pymobiledevice3 import usbmux
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.house_arrest import HouseArrestService
    except ImportError:
        raise UsbError("USB support isn't installed. Run: .venv/bin/pip install -r requirements-iphone-usb.txt")

    try:
        devices = [d for d in await usbmux.list_devices() if getattr(d, "is_usb", True)]
    except Exception:
        devices = []
    if not devices:
        raise UsbError("No iPhone found. Plug it in with a cable and unlock it.")

    log("Connecting to your iPhone… (if it asks, tap Trust on the phone)")
    try:
        lockdown = await create_using_usbmux(serial=devices[0].serial, autopair=True, pair_timeout=60)
    except Exception as e:
        raise UsbError("Your iPhone didn't let Dropbeat in. Unlock it, tap Trust if it asks, "
                       f"then try again. ({type(e).__name__})")

    try:
        vlc = await HouseArrestService.create(lockdown, VLC_APP, documents_only=True)
    except Exception:
        raise UsbError("Couldn't open VLC on your iPhone. Is VLC installed?")

    sent = []
    try:
        for i, f in enumerate(files, 1):
            path = Path(f)
            log(f"Copying {i} of {len(files)} over USB: {path.stem}")
            try:
                await _maybe(vlc.set_file_contents(f"/Documents/{path.name}", path.read_bytes()))
            except Exception as e:  # cable pulled or phone locked: keep what got there
                log(f"Stopped at {path.name}: {type(e).__name__}. Plug in and unlock the phone, then send again.")
                break
            sent.append(f)
    finally:
        for closer in ("aclose", "close"):
            if hasattr(vlc, closer):
                try:
                    await _maybe(getattr(vlc, closer)())
                except Exception:
                    pass
                break
    return sent


def send(files: list[str], log=print) -> list[str]:
    """Copy files into VLC's folder on the phone. Returns the files sent. Raises UsbError."""
    return asyncio.run(_send(files, log))
