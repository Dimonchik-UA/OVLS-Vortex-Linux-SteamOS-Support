"""Lutris pre-launch hook and refresher script for OVLS.

Lutris runs ``system.prelaunch_command`` before a game starts. For the Lutris
game that contains the official Vortex, OVLS sets that field to a managed
script which starts the existing Lutris discovery watcher (it refreshes
``lutris-discovery.json`` immediately and while Vortex runs).

Only the ``prelaunch_command`` field of that one game's YAML is managed. Its
original value is kept in an OVLS baseline and restored on uninstall only when
the user did not change the field in the meantime. Global Lutris settings and
other games are never touched, and the Lutris sources are never modified.
"""

import json
import os
import re
import shlex
import tempfile
from pathlib import Path

import desktop
import lutris

SCRIPT_NAME = "refresh-lutris-discovery.sh"
BASELINE_NAME = "lutris-prelaunch-baseline.json"

# Plain YAML scalars may contain these characters. Colons are quoted because
# "a: b" would otherwise be read as a mapping.
_SAFE_SCALAR_RE = re.compile(r"^[A-Za-z0-9_./~+@=-]+$")


def _ovls_dir():
    return desktop.data_home() / "ovls"


def prelaunch_script_path():
    """Stable OVLS-managed path of the pre-launch script."""
    return _ovls_dir() / "bin" / SCRIPT_NAME


def baseline_path():
    """OVLS baseline of the original ``prelaunch_command`` values."""
    return _ovls_dir() / "backups" / BASELINE_NAME


def _write_atomic(path, data, mode=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    finally:
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass


def _load_baseline():
    target = baseline_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "entries": {}}
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return None
    return data


def _save_baseline(baseline):
    payload = (json.dumps(baseline, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _write_atomic(baseline_path(), payload, mode=0o600)


def write_prelaunch_script():
    """Write the managed pre-launch script (idempotent, executable)."""
    try:
        import package as _package

        ovls_py = str(_package.installed_entry_point())
    except Exception:
        ovls_py = str(Path(__file__).resolve().with_name("ovls.py"))

    ovls_py_q = shlex.quote(ovls_py)
    body = f"""#!/bin/sh
# Managed by OVLS - do not edit.
# Lutris system.prelaunch_command for the Vortex game: starts the Lutris
# discovery watcher (immediate refresh, then periodic while Vortex runs).
PREFIX="${{1:-}}"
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
run_bg() {{
  if command -v nohup >/dev/null 2>&1; then
    nohup "$@" </dev/null >>"$LOG" 2>&1 &
  else
    "$@" </dev/null >>"$LOG" 2>&1 &
  fi
}}
# Inside the Lutris Flatpak sandbox prefer running the watcher on the host
# (the Flatpak grants org.freedesktop.Flatpak). Fall back to the sandbox.
if [ -f /.flatpak-info ] && command -v flatpak-spawn >/dev/null 2>&1; then
  run_bg flatpak-spawn --host "$PY" "$OVLS_PY" refresh-lutris-discovery --prefix "$PREFIX" --watch
else
  run_bg "$PY" "$OVLS_PY" refresh-lutris-discovery --prefix "$PREFIX" --watch
fi
exit 0
"""
    try:
        _write_atomic(prelaunch_script_path(), body.encode("utf-8"), mode=0o755)
        return True
    except OSError:
        return False


def remove_prelaunch_script():
    """Remove the managed script unless the user replaced it."""
    target = prelaunch_script_path()
    try:
        if not target.exists():
            return True
        head = target.read_text(encoding="utf-8", errors="replace")[:64]
        if "Managed by OVLS" not in head:
            return True
        target.unlink()
        return True
    except OSError:
        return False


def _yaml_scalar(value):
    text = str(value)
    if _SAFE_SCALAR_RE.match(text):
        return text
    return "'" + text.replace("'", "''") + "'"


def set_prelaunch_command(config_path, value):
    """Set or remove ``system.prelaunch_command``, preserving all other lines.

    ``value=None`` removes the key. Returns True when the file was changed.
    """
    return lutris.set_yaml_field(config_path, "system", "prelaunch_command", value)


def _resolved(value):
    try:
        return str(Path(value).expanduser().resolve())
    except (OSError, RuntimeError):
        return str(Path(value).expanduser())


def _config_path(game):
    configpath = game.get("configpath")
    config_dir = game.get("config_dir")
    if not configpath or not config_dir:
        return None
    return lutris.game_config_path(config_dir, configpath)


def _vortex_games(install_dir=None):
    """Installed Lutris games whose prefix contains Vortex (per installation)."""
    games = []
    for game in lutris.list_lutris_games(install_dir, dedupe=False):
        prefix = game.get("prefix")
        if not isinstance(prefix, str) or not prefix.strip():
            continue
        try:
            wine_prefix = lutris._vortex_wine_prefix(prefix)
        except OSError:
            continue
        if wine_prefix is None:
            continue
        item = dict(game)
        item["wine_prefix"] = str(wine_prefix)
        games.append(item)
    return games


def _game_matches(game, target):
    if target is None:
        return True
    return target in (
        _resolved(game.get("prefix")),
        _resolved(game.get("wine_prefix")),
    )


def _managed_value(wine_prefix):
    return "%s %s" % (
        shlex.quote(str(prelaunch_script_path())),
        shlex.quote(str(wine_prefix)),
    )


def install(prefix=None, install_dir=None):
    """Install the managed pre-launch hook for the Lutris games of ``prefix``.

    Never touches other games or global settings. Returns a status dict.
    """
    target = _resolved(prefix) if prefix else None
    games = [game for game in _vortex_games(install_dir) if _game_matches(game, target)]
    if not games:
        return {"status": "not_applicable", "reason": "no_lutris_vortex_game", "games": []}
    if not write_prelaunch_script():
        return {"status": "attention_required", "reason": "script_write_failed", "games": []}

    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "games": []}

    results = []
    for game in games:
        config_path = _config_path(game)
        if config_path is None or not config_path.is_file():
            results.append({"config": str(config_path), "status": "skipped", "reason": "config_missing"})
            continue
        key = str(config_path)
        entry = baseline["entries"].get(key)
        if entry is None:
            current = lutris._read_game_config(config_path).get("prelaunch_command")
            entry = {
                "config_path": key,
                "prefix": game.get("prefix"),
                "wine_prefix": game.get("wine_prefix"),
                "title": game.get("title"),
                "source": game.get("source"),
                "original": {"present": bool(current), "value": current},
                "managed_value": None,
            }
        managed = _managed_value(game.get("wine_prefix"))
        current = lutris._read_game_config(config_path).get("prelaunch_command")
        if entry.get("managed_value") and current not in (None, "") and current != entry["managed_value"]:
            # The user changed the field after OVLS set it: never overwrite.
            baseline["entries"][key] = entry
            results.append({"config": key, "status": "skipped", "reason": "user_modified"})
            continue
        # Persist the baseline before editing: a later baseline failure must
        # not leave a Lutris change that cannot be restored.
        entry["managed_value"] = managed
        baseline["entries"][key] = entry
        try:
            _save_baseline(baseline)
        except OSError as exc:
            return {
                "status": "attention_required",
                "reason": f"baseline_write_failed:{exc}",
                "games": results,
            }
        if set_prelaunch_command(config_path, managed):
            status = "installed"
        else:
            current_after = lutris._read_game_config(config_path).get("prelaunch_command")
            status = "unchanged" if current_after == managed else "failed"
        results.append({"config": key, "status": status, "title": game.get("title")})

    try:
        _save_baseline(baseline)
    except OSError as exc:
        return {"status": "attention_required", "reason": f"baseline_write_failed:{exc}", "games": results}
    return {"status": "ok", "script": str(prelaunch_script_path()), "games": results}


def status(prefix=None, install_dir=None):
    """Report the pre-launch hook state for ``prefix`` (read-only)."""
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "entries": []}
    target = _resolved(prefix) if prefix else None
    entries = []
    for key, entry in sorted(baseline["entries"].items()):
        if target is not None and target not in (
            _resolved(entry.get("prefix")),
            _resolved(entry.get("wine_prefix")),
        ):
            continue
        config_path = Path(key)
        current = lutris._read_game_config(config_path).get("prelaunch_command") if config_path.is_file() else None
        managed = entry.get("managed_value")
        if managed and current == managed:
            state = "ok"
        elif not current:
            state = "missing"
        else:
            state = "user_modified"
        entries.append({"config": key, "status": state, "title": entry.get("title")})
    if not entries:
        return {"status": "not_applicable", "reason": "no_hook", "entries": []}
    ok = all(entry["status"] == "ok" for entry in entries)
    return {"status": "ok" if ok else "attention_required", "entries": entries}


def restore(prefix=None, install_dir=None):
    """Restore the original ``prelaunch_command`` for ``prefix``.

    A field changed by the user after OVLS set it is left untouched. The
    managed script is removed only when every baseline entry was restored.
    """
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "restored": [], "skipped": []}
    target = _resolved(prefix) if prefix else None
    restored = []
    skipped = []
    for key in sorted(baseline["entries"]):
        entry = baseline["entries"][key]
        if target is not None and target not in (
            _resolved(entry.get("prefix")),
            _resolved(entry.get("wine_prefix")),
        ):
            continue
        config_path = Path(key)
        current = lutris._read_game_config(config_path).get("prelaunch_command") if config_path.is_file() else None
        managed = entry.get("managed_value")
        if managed and config_path.is_file() and current != managed:
            # Keep the entry: it holds the original value for the user.
            skipped.append({"config": key, "reason": "user_modified"})
            continue
        original = entry.get("original") or {}
        value = original.get("value") if original.get("present") else None
        if config_path.is_file():
            set_prelaunch_command(config_path, value)
        restored.append({"config": key, "value": value})
        del baseline["entries"][key]

    if baseline["entries"]:
        try:
            _save_baseline(baseline)
        except OSError:
            pass
    else:
        try:
            baseline_path().unlink()
        except OSError:
            pass
        if not skipped:
            remove_prelaunch_script()
    return {"status": "ok", "restored": restored, "skipped": skipped}
