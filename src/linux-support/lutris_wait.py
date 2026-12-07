"""Lutris process detection for OVLS.

OVLS edits Lutris-managed entry fields (prelaunch command, executable,
banner flag). Like Steam and Heroic, Lutris must be closed while those files
are changed, so this module detects the Lutris client and waits for it.

The detection matches the Lutris client (native launcher or Flatpak app), not
game processes that merely live under the Lutris data directory (for example
``runtime/umu/umu-run``).
"""

import subprocess
import time
from pathlib import Path

LUTRIS_WAIT_SECONDS = 300
LUTRIS_POLL_SECONDS = 2

# Processes that belong to OVLS itself or to tests must never count.
_EXCLUDED = (
    "ovls",
    "refresh-lutris-discovery",
    "lutris_watcher",
    "lutris_discovery",
    "lutris_hooks",
    "lutris_shortcuts",
    "lutris_wait",
    "test_lutris",
    "/linux-support/lutris",
)


def _lutris_running():
    """Check if the Lutris client appears running.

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
    for line in (proc.stdout or "").splitlines():
        raw = line.strip()
        if not raw:
            continue
        low = raw.lower()
        if "lutris" not in low:
            continue
        if any(token in low for token in _EXCLUDED):
            continue
        tokens = raw.split()
        names = {Path(token).name.lower() for token in tokens}
        # Native client: the lutris launcher script/binary as an argument.
        # A data path like ".../lutris/runtime/umu/umu-run" has the basename
        # "umu-run", not "lutris", so it never counts.
        if "lutris" in names:
            return True
        # Flatpak client: the sandbox wrapper carries the app id.
        if "net.lutris.lutris" in low and names & {"bwrap", "flatpak", "flatpak-spawn"}:
            return True
    return False


def lutris_running():
    """True when Lutris is running (also when that cannot be determined).

    Unknown state is treated conservatively as running, so callers wait or
    warn instead of editing Lutris files behind a possibly open client.
    """
    running = _lutris_running()
    return True if running is None else running


def wait_until_closed(timeout=LUTRIS_WAIT_SECONDS):
    """Wait for Lutris to close; same polling principle as Steam/Heroic.

    ``timeout=None`` waits without a limit. Returns True when Lutris is closed
    and False on timeout. Raises RuntimeError when the state cannot be
    determined safely (the caller must not modify Lutris files then).
    """
    running = _lutris_running()
    if running is None:
        raise RuntimeError("lutris_state_unknown")
    if not running:
        return True
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        running = _lutris_running()
        if running is None:
            raise RuntimeError("lutris_state_unknown")
        if not running:
            return True
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(LUTRIS_POLL_SECONDS, remaining))
        else:
            time.sleep(LUTRIS_POLL_SECONDS)
