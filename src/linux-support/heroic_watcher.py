"""Heroic discovery watcher for OVLS (stage 11.1).

The watcher keeps the managed Heroic discovery snapshot in sync while Vortex
runs. It is a plain single-run process:

    ovls refresh-heroic-discovery --watch --prefix <prefix>

It blocks until the Vortex process for the given prefix exits (or until the
user interrupts it), refreshing the snapshot periodically and whenever the
Heroic configuration changes on disk.

Design constraints (stage 11):

  * The watcher never modifies the Vortex prefix, games, mods or user
    settings — it only rewrites the OVLS-managed snapshot file.
  * All diagnostics go to a bounded log file under
    ``$XDG_STATE_HOME/ovls/refresh-heroic-discovery-<hash>.log``.
  * Every failure is non-fatal: the watcher keeps running and retries.
  * A single-instance lock prevents two watchers for the same prefix.
"""

import errno
import hashlib
import os
import signal
import time
from datetime import datetime, timezone
from pathlib import Path

import desktop
import extension_installer

WATCH_INTERVAL_SECONDS = 60
LOG_MAX_BYTES = 512 * 1024
LOG_KEEP_BYTES = 128 * 1024
MISSING_VORTEX_CHECKS_DEFAULT = 3
STARTUP_GRACE_MISSING_CHECKS = 10

_STOP = False


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _prefix_digest(prefix):
    """Return a stable hash for the given prefix path.

    Normalizes the path to avoid different hashes for the same prefix
    expressed in different forms (e.g., "~/Games/Vortex" vs "/home/user/Games/Vortex").
    """
    normalized = str(Path(prefix).expanduser().resolve())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


def log_path(prefix, name="heroic"):
    """Return the bounded log path for the given prefix."""
    digest = _prefix_digest(prefix)
    return desktop.state_home() / "ovls" / f"refresh-{name}-discovery-{digest}.log"


def lock_path(prefix, name="heroic"):
    """Return the single-instance lock path for the given prefix."""
    digest = _prefix_digest(prefix)
    return desktop.state_home() / "ovls" / f"refresh-{name}-discovery-{digest}.lock"


def _rotate_if_needed(path, max_bytes=LOG_MAX_BYTES, keep_bytes=LOG_KEEP_BYTES):
    """Trim the log in place when it grows past ``max_bytes``."""
    try:
        if not path.is_file() or path.stat().st_size <= max_bytes:
            return
        with path.open("rb") as handle:
            handle.seek(-keep_bytes, os.SEEK_END)
            tail = handle.read()
    except OSError:
        return
    try:
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_bytes(tail)
        os.replace(tmp, path)
    except OSError:
        pass


def log(prefix, message, name="heroic"):
    """Append one line to the watcher log; never raises."""
    path = log_path(prefix, name=name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _rotate_if_needed(path)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{_now_iso()} {message}\n")
    except OSError:
        pass


def _read_pid(path):
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    try:
        return int(text.split()[0])
    except (ValueError, IndexError):
        return None


def _pid_alive(pid):
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError as exc:
        return exc.errno == errno.EPERM
    return True


def _proc_start_time(pid):
    """Return Linux ``/proc/<pid>/stat`` starttime, or None if unavailable."""
    try:
        stat = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8", errors="replace")
        end_comm = stat.rfind(")")
        if end_comm < 0:
            return None
        fields = stat[end_comm + 1:].strip().split()
        start_time = int(fields[19])
    except (OSError, ValueError, IndexError, TypeError):
        return None
    return start_time if start_time >= 0 else None


def acquire_lock(prefix, name="heroic"):
    """Acquire the single-instance lock for ``prefix``.

    Returns the lock path on success, or None when another live watcher owns
    it. Uses atomic O_EXCL creation; stale locks (dead PID) are reclaimed.
    """
    path = lock_path(prefix, name=name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    for _ in range(5):
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            existing = _read_pid(path)
            if existing is not None and _pid_alive(existing):
                return None
            try:
                cur = _read_pid(path)
                if cur == existing:
                    path.unlink()
            except OSError:
                pass
            continue
        except OSError:
            return None
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                pid = os.getpid()
                start_time = _proc_start_time(pid)
                if start_time is None:
                    handle.write(f"{pid}\n")
                else:
                    handle.write(f"{pid} {start_time}\n")
        except OSError:
            try:
                path.unlink()
            except OSError:
                pass
            return None
        return path
    return None


def release_lock(path):
    """Release a lock file previously returned by :func:`acquire_lock`."""
    if not path:
        return False
    try:
        if path.is_file():
            pid = _read_pid(path)
            if pid is not None and pid != os.getpid():
                return False
            path.unlink()
        return True
    except OSError:
        return False


def vortex_running(prefix):
    """Return True when a Vortex process for ``prefix`` appears to be alive.

    Uses the same prefix-aware detection the CLI relies on; any detection
    error is reported as "not running" so the watcher stays conservative.
    """
    try:
        import ovls

        return bool(ovls._vortex_running_in_prefix(prefix))
    except Exception:
        return False


def refresh(prefix, home=None):
    """Refresh the managed snapshot once; returns the snapshot status dict."""
    try:
        return extension_installer.refresh_heroic_snapshot(str(prefix), home=home)
    except (OSError, ValueError, RuntimeError) as exc:
        return {"status": "error", "reason": str(exc)}


def _install_signal_handlers():
    def _handler(signum, _frame):
        global _STOP
        _STOP = True

    for name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _handler)
        except (OSError, ValueError):
            pass


def watch(
    prefix,
    interval=WATCH_INTERVAL_SECONDS,
    home=None,
    max_iterations=None,
    max_missing_checks=MISSING_VORTEX_CHECKS_DEFAULT,
    startup_grace_missing_checks=STARTUP_GRACE_MISSING_CHECKS,
    refresh_func=None,
    name="heroic",
):
    """Watch ``prefix`` until Vortex exits or the process is interrupted.

    Refreshes the managed snapshot every ``interval`` seconds. ``refresh_func``
    replaces the default Heroic snapshot refresh (used by the Lutris watcher);
    ``name`` selects the log/lock namespace. Defaults keep the Heroic behavior
    unchanged. The watcher exits after ``max_missing_checks`` consecutive
    checks where the target Vortex process is not running once it has been
    seen running. Before the first seen Vortex process,
    ``startup_grace_missing_checks`` allows hook launches to start the watcher
    before Vortex appears. ``max_iterations`` is an absolute cap for tests and
    controlled runs.

    Returns a summary dict. Never raises for expected runtime errors.
    """
    global _STOP
    _STOP = False
    _install_signal_handlers()

    def _log(message):
        log(prefix, message, name=name)

    def _refresh_once():
        if refresh_func is not None:
            return refresh_func(prefix)
        return refresh(prefix, home=home)

    lock = acquire_lock(prefix, name=name)
    if lock is None:
        existing = _read_pid(lock_path(prefix, name=name))
        if existing is not None and _pid_alive(existing):
            status = "already_running"
            msg = "already running (lock held)"
        else:
            status = "lock_error"
            msg = "lock acquisition failed"
        state = {
            "status": status,
            "prefix": str(prefix),
            "lock": str(lock_path(prefix, name=name)),
            "log": str(log_path(prefix, name=name)),
        }
        try:
            _log(msg)
        except Exception:
            pass
        return state

    _log(f"watcher started pid={os.getpid()}")
    iterations = 0
    written = 0
    unchanged = 0
    errors = 0
    missing_checks = 0
    seen_running = False
    try:
        while not _STOP:
            try:
                status = _refresh_once()
            except Exception as exc:  # pragma: no cover - defensive
                status = {"status": "error", "reason": str(exc)}
            state = status.get("status")
            if state == "written":
                written += 1
                _log("snapshot written")
            elif state == "unchanged":
                unchanged += 1
            elif state in ("not_installed", "unresolved", "skipped"):
                _log(f"snapshot skipped: {state}")
            else:
                errors += 1
                _log(f"snapshot error: {status.get('reason', state)}")

            iterations += 1
            if vortex_running(prefix):
                seen_running = True
                missing_checks = 0
            else:
                missing_checks += 1
                threshold = max(1, int(max_missing_checks))
                if not seen_running:
                    threshold = max(threshold, max(1, int(startup_grace_missing_checks)))
                _log(f"target vortex not running ({missing_checks}/{threshold})")
                if missing_checks >= threshold:
                    _log("vortex missing threshold reached; watcher exiting")
                    break

            if max_iterations is not None and iterations >= max_iterations:
                _log("iteration cap reached; watcher exiting")
                break

            deadline = time.monotonic() + max(1, int(interval))
            while not _STOP and time.monotonic() < deadline:
                time.sleep(0.25)
    finally:
        release_lock(lock)
        _log(f"watcher stopped iterations={iterations}")

    return {
        "status": "stopped",
        "prefix": str(prefix),
        "iterations": iterations,
        "written": written,
        "unchanged": unchanged,
        "errors": errors,
        "missing_checks": missing_checks,
        "log": str(log_path(prefix, name=name)),
    }


def status(prefix, name="heroic"):
    """Return the watcher state for ``prefix`` without touching anything."""
    path = lock_path(prefix, name=name)
    pid = _read_pid(path)
    return {
        "status": "running" if pid is not None and _pid_alive(pid) else "stopped",
        "prefix": str(prefix),
        "pid": pid,
        "log": str(log_path(prefix, name=name)),
    }
