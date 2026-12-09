"""Standalone Minigalaxy discovery watcher for OVLS.

Keeps the managed standalone Minigalaxy GOG registry entries in sync
while Vortex runs:

    ovls refresh-minigalaxy-discovery --watch --prefix <prefix>

Reuses the generic watcher loop from ``heroic_watcher`` (single-instance
lock, bounded log, Vortex process detection) with the standalone
Minigalaxy refresh function and a separate log/lock namespace.
Standalone Minigalaxy is Steam-environment only: the refresh itself is
gated by prefix kind, so a watcher started for a non-Steam prefix
stays skipped. It only rewrites OVLS-owned standalone Minigalaxy
registry sections in the Steam Vortex prefix; it never modifies
Minigalaxy, Vortex, games or user settings.
"""

import extension_installer
import heroic_watcher

WATCH_INTERVAL_SECONDS = heroic_watcher.WATCH_INTERVAL_SECONDS


def log_path(prefix):
    return heroic_watcher.log_path(prefix, name="minigalaxy")


def lock_path(prefix):
    return heroic_watcher.lock_path(prefix, name="minigalaxy")


def refresh(prefix):
    """Refresh standalone Minigalaxy managed entries once; returns status dict."""
    try:
        return extension_installer.refresh_minigalaxy_managed_games(str(prefix))
    except (OSError, ValueError, RuntimeError) as exc:
        return {"status": "error", "reason": str(exc)}


def watch(
    prefix,
    interval=WATCH_INTERVAL_SECONDS,
    max_iterations=None,
    max_missing_checks=heroic_watcher.MISSING_VORTEX_CHECKS_DEFAULT,
    startup_grace_missing_checks=heroic_watcher.STARTUP_GRACE_MISSING_CHECKS,
):
    """Watch ``prefix``, refreshing standalone Minigalaxy until Vortex exits."""
    return heroic_watcher.watch(
        prefix,
        interval=interval,
        max_iterations=max_iterations,
        max_missing_checks=max_missing_checks,
        startup_grace_missing_checks=startup_grace_missing_checks,
        refresh_func=lambda p: refresh(p),
        name="minigalaxy",
    )


def status(prefix):
    """Return the standalone Minigalaxy watcher state for ``prefix``."""
    return heroic_watcher.status(prefix, name="minigalaxy")
