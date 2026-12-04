"""Heroic process detection for OVLS.

Extracted from heroic_shortcuts.py for single responsibility.
"""

import re
import subprocess
import time

HEROIC_WAIT_SECONDS = 300
HEROIC_POLL_SECONDS = 2


def _heroic_running():
    """Check if Heroic launcher process appears running.

    Returns True/False when state is known, None when state cannot be determined.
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
        low = raw.lower()
        if "heroic" not in low:
            continue
        # Ignore our own code/tests and project paths.
        if any(token in low for token in (
            "heroic_shortcuts.py", "heroic_discovery.py", "heroic.py",
            "test_heroic", "ovls-heroic", "/linux-support/heroic",
        )):
            continue
        # Flatpak/native Heroic app indicators.
        if "com.heroicgameslauncher.hgl" in low:
            return True
        if "heroicgameslauncher" in low:
            return True
        # Common executable names: heroic, heroic-bin, AppRun in heroic app.
        if re.search(r"(^|[\s/])(heroic|heroic-bin)(\s|$)", raw, re.IGNORECASE):
            # Avoid matching legendary/nile helpers or unrelated "heroic" words.
            if "legendary" in low or "nile" in low or "gogdl" in low:
                continue
            return True
    return False


def heroic_running():
    running = _heroic_running()
    return True if running is None else running


def wait_until_closed(timeout=HEROIC_WAIT_SECONDS):
    """Wait for Heroic to close; same polling principle as Steam wait.

    timeout=None means wait without time limit. Raises RuntimeError when Heroic
    state cannot be determined safely.
    """
    running = _heroic_running()
    if running is None:
        raise RuntimeError("heroic_state_unknown")
    if not running:
        return True
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        running = _heroic_running()
        if running is None:
            raise RuntimeError("heroic_state_unknown")
        if not running:
            return True
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(HEROIC_POLL_SECONDS, remaining))
        else:
            time.sleep(HEROIC_POLL_SECONDS)
