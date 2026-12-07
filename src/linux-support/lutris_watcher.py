"""Lutris discovery watcher for OVLS.

Keeps the managed Lutris discovery snapshot in sync while Vortex runs:

    ovls refresh-lutris-discovery --watch --prefix <prefix>

Reuses the generic watcher loop from ``heroic_watcher`` (single-instance lock,
bounded log, Vortex process detection) with a Lutris refresh function and a
separate log/lock namespace. It only rewrites the OVLS-managed
``lutris-discovery.json`` inside the installed Extension; it never modifies
Lutris, Vortex, games or user settings.
"""

import extension_installer
import heroic_watcher

WATCH_INTERVAL_SECONDS = heroic_watcher.WATCH_INTERVAL_SECONDS


def log_path(prefix):
    return heroic_watcher.log_path(prefix, name="lutris")


def lock_path(prefix):
    return heroic_watcher.lock_path(prefix, name="lutris")


def refresh(prefix, install_dir=None):
    """Refresh the managed Lutris snapshot once; returns the status dict."""
    try:
        return extension_installer.refresh_lutris_snapshot(str(prefix), install_dir=install_dir)
    except (OSError, ValueError, RuntimeError) as exc:
        return {"status": "error", "reason": str(exc)}


def watch(
    prefix,
    interval=WATCH_INTERVAL_SECONDS,
    max_iterations=None,
    max_missing_checks=heroic_watcher.MISSING_VORTEX_CHECKS_DEFAULT,
    startup_grace_missing_checks=heroic_watcher.STARTUP_GRACE_MISSING_CHECKS,
    install_dir=None,
):
    """Watch ``prefix``, refreshing the Lutris snapshot until Vortex exits."""
    return heroic_watcher.watch(
        prefix,
        interval=interval,
        max_iterations=max_iterations,
        max_missing_checks=max_missing_checks,
        startup_grace_missing_checks=startup_grace_missing_checks,
        refresh_func=lambda p: refresh(p, install_dir=install_dir),
        name="lutris",
    )


def status(prefix):
    """Return the Lutris watcher state for ``prefix``."""
    return heroic_watcher.status(prefix, name="lutris")
