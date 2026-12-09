"""Bottles process detection for OVLS.

OVLS artwork sync edits the Bottles-managed ``library.yml`` (the visible
name and thumbnail of the Vortex entry only). Bottles keeps the library
in memory and rewrites the whole file on save, so it must be closed while
that file is changed - same principle as the Lutris/Heroic waits.

The detection matches the Bottles GUI client (native launcher script or
Flatpak sandbox), not games or ``bottles-cli`` runs that merely live
under the Bottles data directory.
"""

import subprocess
import time
from pathlib import Path

BOTTLES_WAIT_SECONDS = 300
BOTTLES_POLL_SECONDS = 2

# Processes that belong to OVLS itself or to tests must never count.
_EXCLUDED = (
    "ovls",
    "refresh-bottles-discovery",
    "bottles_watcher",
    "bottles_discovery",
    "bottles_artwork",
    "bottles_wait",
    "test_bottles",
    "/linux-support/bottles",
)


def _bottles_running():
    """Check if the Bottles GUI client appears running.

    Returns True/False when state is known, None when it cannot be determined.
    """
    try:
        proc = subprocess.run(
            ["ps", "-eo", "args="],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    for line in (proc.stdout or "").splitlines():
        raw = line.strip()
        if not raw:
            continue
        low = raw.lower()
        if "bottles" not in low:
            continue
        if any(token in low for token in _EXCLUDED):
            continue
        # A bottles-cli run (game launch) is not the GUI client: it does
        # not hold the library in memory the way the frontend does.
        if "bottles-cli" in low:
            continue
        tokens = raw.split()
        if not tokens:
            continue
        # Only the GUI frontend itself counts. The Flatpak sandbox
        # wrapper (bwrap ... -- bottles) and wine/game processes under
        # the Bottles data dir outlive the closed window, so they must
        # not read as "Bottles is open" once the frontend has exited.
        if "bottles/frontend/main.py" in low or "bottles.frontend.main" in low:
            return True
        if Path(tokens[0]).name.lower() == "bottles":
            return True
        if any(token.endswith("/bottles") for token in tokens):
            return True
    return False


def bottles_running():
    """True when Bottles is running (also when that cannot be determined).

    Unknown state is treated conservatively as running, so callers wait or
    refuse to edit Bottles files behind a possibly open client.
    """
    running = _bottles_running()
    return True if running is None else running


def wait_until_closed(timeout=BOTTLES_WAIT_SECONDS):
    """Wait for Bottles to close; same polling principle as Steam/Heroic/Lutris.

    ``timeout=None`` waits without a limit. Returns True when Bottles is
    closed and False on timeout. Raises RuntimeError when the state cannot
    be determined safely (the caller must not modify Bottles files then).
    """
    running = _bottles_running()
    if running is None:
        raise RuntimeError("bottles_state_unknown")
    if not running:
        return True
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        running = _bottles_running()
        if running is None:
            raise RuntimeError("bottles_state_unknown")
        if not running:
            return True
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(BOTTLES_POLL_SECONDS, remaining))
        else:
            time.sleep(BOTTLES_POLL_SECONDS)
