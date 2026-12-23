"""Run Dropbeat.  `python -m dropbeat` opens the app; `--sync` checks for new songs without a window."""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def headless_sync() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # covers are drawn with Qt, no window needed
    from PySide6.QtGui import QGuiApplication

    from . import config, net, sync

    app = QGuiApplication(sys.argv)  # noqa: F841 (needed for image drawing)
    settings = config.load_settings()
    if not net.online(max_age=0):
        with open(config.LOG_FILE, "a") as log_file:
            print("No internet, skipped today's sync. Your songs are untouched.", file=log_file)
        return
    with open(config.LOG_FILE, "a") as log_file:
        def log(msg):
            print(msg, file=log_file, flush=True)
        results = sync.sync_all(settings, log)
    total = sum(len(v) for v in results.values())
    if total and shutil.which("notify-send"):
        parts = ", ".join(f"{len(v)} in {k}" for k, v in results.items() if v)
        subprocess.run(["notify-send", "-a", "Dropbeat", "-i", str(Path(__file__).with_name("icon.png")),
                        f"{total} new song{'s' if total != 1 else ''}", f"{parts}. Open Dropbeat to send them to your iPhone."])


def main() -> None:
    parser = argparse.ArgumentParser(prog="dropbeat")
    parser.add_argument("--sync", action="store_true", help="download new songs without opening the window")
    args = parser.parse_args()
    if args.sync:
        headless_sync()
    else:
        from .app import main as run_app
        run_app()


if __name__ == "__main__":
    main()
