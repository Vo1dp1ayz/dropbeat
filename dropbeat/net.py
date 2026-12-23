"""Is the internet reachable? A quick check (no data is sent, it only tries to open a connection)."""
import socket
import time

_last = (0.0, True)


def online(max_age: float = 20.0) -> bool:
    """True if YouTube can be reached. Remembers the answer for a few seconds so it's cheap to ask often."""
    global _last
    checked, answer = _last
    if time.monotonic() - checked < max_age:
        return answer
    answer = False
    for host in ("www.youtube.com", "lrclib.net"):
        try:
            with socket.create_connection((host, 443), timeout=2):
                answer = True
                break
        except OSError:
            continue
    _last = (time.monotonic(), answer)
    return answer


def forget():
    """Check again next time instead of using the remembered answer."""
    global _last
    _last = (0.0, True)
