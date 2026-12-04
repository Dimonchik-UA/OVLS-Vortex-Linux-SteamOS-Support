"""Heroic GamesConfig hooks and refresher script for OVLS.

Extracted from heroic_shortcuts.py for single responsibility.
Handles beforeLaunchScriptPath integration and the refresher script lifecycle.
"""

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import desktop

REFRESHER_SCRIPT_NAME = "refresh-heroic-discovery.sh"
FLATPAK_HEROIC_APP_ID = "com.heroicgameslauncher.hgl"


def _get_gamesconfig_path(config_dir, app_name):
    """Return path to GamesConfig/<app_name>.json for a given config_dir and app_name."""
    if config_dir is None:
        return None
    config_dir = Path(config_dir).expanduser()
    gamesconfig_dir = config_dir / "GamesConfig"
    path = gamesconfig_dir / f"{app_name}.json"
    return path


def _read_game_config_data(config_dir, app_name):
    """Read GamesConfig/<app_name>.json and return dict."""
    config_dir = Path(config_dir).expanduser()
    path = config_dir / "GamesConfig" / f"{app_name}.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    return None


def _get_before_launch_script_path(config_dir, app_name):
    """Get current beforeLaunchScriptPath from GamesConfig."""
    path = _get_gamesconfig_path(config_dir, app_name)
    if not path or not path.is_file():
        return None
    try:
        data = _read_game_config_data(config_dir, app_name)
        if data and app_name in data:
            return data.get(app_name, {}).get("beforeLaunchScriptPath", "")
    except Exception:
        return None
    return None


def _set_before_launch_script_path(config_dir, app_name, script_path):
    """Set beforeLaunchScriptPath in GamesConfig for a game."""
    config_dir = Path(config_dir).expanduser()
    path = _get_gamesconfig_path(config_dir, app_name)
    if not path or not path.is_file():
        return False

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        game_name = app_name
        if game_name not in data:
            data[game_name] = {}
        if script_path is None or str(script_path).strip() == "":
            data[game_name].pop("beforeLaunchScriptPath", None)
        else:
            data[game_name]["beforeLaunchScriptPath"] = str(Path(script_path).expanduser())
        payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
        try:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        return True
    except Exception:
        return False


def is_flatpak_config(config_dir):
    """Return True when ``config_dir`` belongs to the Heroic Flatpak build.

    Native installs (``~/.config/heroic``) and explicit test directories are
    treated as native. Flatpak configs live under the app-private
    ``~/.var/app/com.heroicgameslauncher.hgl`` tree on the host.
    """
    if config_dir is None:
        return False
    try:
        text = str(Path(config_dir).expanduser().resolve(strict=False))
    except (OSError, RuntimeError):
        text = str(config_dir)
    lowered = text.lower()
    return (
        "com.heroicgameslauncher.hgl" in lowered
        or "/.var/app/" in lowered
    )


def flatpak_filesystem_spec(config_dir):
    """Return the Flatpak filesystem spec for OVLS, or None for native Heroic.

    Only the OVLS data directory (which contains the managed refresher
    script) is exposed, and only read-only. The rest of the user's home and
    the Vortex prefix stay untouched.
    """
    if not is_flatpak_config(config_dir):
        return None
    data_dir = desktop.data_home() / "ovls"
    try:
        data_dir = data_dir.expanduser().resolve(strict=False)
    except (OSError, RuntimeError):
        pass
    return f"{data_dir}:ro"


def ensure_flatpak_filesystem_access(config_dir, runner=None):
    """Make the OVLS data directory reachable by Flatpak Heroic.

    Native Heroic returns ``(True, None)`` without running anything. For the
    Flatpak build a narrow user override is applied:

        flatpak override --user --filesystem=<data_home>/ovls:ro \\
            com.heroicgameslauncher.hgl

    Returns ``(ok, reason)`` and never raises. ``runner`` is an optional
    callable receiving the argument list and returning an exit code (tests).
    """
    spec = flatpak_filesystem_spec(config_dir)
    if spec is None:
        return True, None
    flatpak = shutil.which("flatpak")
    if not flatpak:
        return False, "flatpak_unavailable"
    command = [
        flatpak, "override", "--user",
        f"--filesystem={spec}",
        FLATPAK_HEROIC_APP_ID,
    ]
    if runner is not None:
        try:
            return (True, None) if runner(command) == 0 else (False, "flatpak_override_failed")
        except Exception:
            return False, "flatpak_override_failed"
    try:
        proc = subprocess.run(
            command, check=False, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False, "flatpak_override_failed"
    if proc.returncode != 0:
        return False, "flatpak_override_failed"
    return True, None


def remove_flatpak_filesystem_access(config_dir, runner=None):
    """Remove the narrow OVLS filesystem override from Flatpak Heroic.

    Mirrors :func:`ensure_flatpak_filesystem_access`. Native Heroic and a
    missing ``flatpak`` binary return True (nothing to remove).
    """
    spec = flatpak_filesystem_spec(config_dir)
    if spec is None:
        return True
    flatpak = shutil.which("flatpak")
    if not flatpak:
        return True
    path = spec.rsplit(":", 1)[0]
    command = [
        flatpak, "override", "--user",
        f"--nofilesystem={path}",
        FLATPAK_HEROIC_APP_ID,
    ]
    if runner is not None:
        try:
            return runner(command) == 0
        except Exception:
            return False
    try:
        proc = subprocess.run(
            command, check=False, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def refresher_script_path():
    """Return the stable, managed path for the refresher script."""
    return desktop.data_home() / "ovls" / "bin" / REFRESHER_SCRIPT_NAME


def _ensure_ovls_bin():
    """Create OVLS-managed bin directory if missing."""
    target = desktop.data_home() / "ovls" / "bin"
    target.mkdir(parents=True, exist_ok=True)
    return target


def write_refresher_script(prefix=None):
    """Write the stable refresher script (idempotent, executable).

    Heroic blocks on ``beforeLaunchScriptPath`` exit code, so the script must
    be short, never block Heroic launch, and always exit 0. It performs a
    best-effort one-shot snapshot refresh, then starts the background watcher
    (single-instance, exits when Vortex closes) so Heroic-launched Vortex gets
    periodic snapshot updates.

    ``prefix`` is embedded when provided; otherwise the script falls back to
    ``OVLS_REFRESHER_PREFIX`` or the OVLS config prefix.
    """
    target = refresher_script_path()
    try:
        import package as _package

        ovls_py = str(_package.installed_entry_point())
    except Exception:
        ovls_py = str(Path(__file__).resolve().with_name("ovls.py"))

    prefix_value = ""
    if prefix:
        try:
            prefix_value = str(Path(prefix).expanduser())
        except Exception:
            prefix_value = str(prefix)

    prefix_q = shlex.quote(prefix_value)
    ovls_py_q = shlex.quote(ovls_py)

    body = f"""#!/usr/bin/env bash
# Managed by OVLS — do not edit.
# Triggered by Heroic's GamesConfig beforeLaunchScriptPath.
set -eu
PREFIX="${{OVLS_REFRESHER_PREFIX:-{prefix_q}}}"
if [ -z "$PREFIX" ]; then
  CONFIG="${{XDG_CONFIG_HOME:-$HOME/.config}}/ovls/config.json"
  if [ -f "$CONFIG" ]; then
    PREFIX="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("prefix",""))' "$CONFIG" 2>/dev/null || true)"
  fi
fi
[ -n "$PREFIX" ] || exit 0
PY="${{OVLS_PYTHON:-python3}}"
OVLS_PY={ovls_py_q}
if [ ! -f "$OVLS_PY" ]; then
  OVLS_PY="$(dirname "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")")/src/linux-support/ovls.py"
fi
[ -f "$OVLS_PY" ] || exit 0
LOGDIR="${{XDG_STATE_HOME:-$HOME/.local/state}}/ovls"
mkdir -p "$LOGDIR" 2>/dev/null || true
LOG="$LOGDIR/watcher-launch.log"
if [ -f "$LOG" ]; then
  SIZE="$(wc -c < "$LOG" 2>/dev/null || echo 0)"
  if [ "$SIZE" -gt 524288 ]; then
    tail -c 131072 "$LOG" > "$LOG.tmp" 2>/dev/null && mv "$LOG.tmp" "$LOG" || true
  fi
fi
# Watcher performs an immediate refresh on start; start it in background so
# Heroic launch is never blocked by snapshot refresh.
if command -v nohup >/dev/null 2>&1; then
  nohup "$PY" "$OVLS_PY" refresh-heroic-discovery --prefix "$PREFIX" --watch </dev/null >>"$LOG" 2>&1 &
else
  "$PY" "$OVLS_PY" refresh-heroic-discovery --prefix "$PREFIX" --watch </dev/null >>"$LOG" 2>&1 &
fi
exit 0
"""
    try:
        _ensure_ovls_bin()
        tmp = target.with_name(f".{target.name}.tmp")
        tmp.write_text(body, encoding="utf-8")
        os.chmod(tmp, 0o755)
        os.replace(tmp, target)
        return True
    except OSError:
        return False


def remove_refresher_script():
    """Remove the stable refresher script if OVLS owns it.

    Safe to call multiple times: returns True when the file is absent or was
    removed; False only on hard filesystem errors.
    """
    target = refresher_script_path()
    try:
        if not target.exists():
            return True
        # Verify the script content still starts with our marker; if not,
        # the user replaced it — leave alone.
        head = target.read_text(encoding="utf-8")[:64]
        if "Managed by OVLS" not in head:
            return True
        target.unlink()
        return True
    except OSError:
        return False
