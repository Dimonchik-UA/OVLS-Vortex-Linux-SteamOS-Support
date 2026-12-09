"""Manage the existing Heroic sideload entry for Vortex (post-release 0.7.x).

Scope: Heroic only. When a user added the Vortex installer (Vortex-Setup.exe)
as a Heroic sideload entry, OVLS updates that same entry to launch the
installed Vortex.exe from the corresponding Heroic prefix and applies OVLS
artwork. No new entry is created, no second shortcut is added, and Steam
integration is not touched.

Safety model follows steam_shortcuts.py principles:
- only the unique matching sideload entry is touched;
- only managed fields are changed (install.executable + confirmed art fields);
- unknown JSON fields and other entries are preserved byte-structurally where
  possible by parsing/writing the same JSON object;
- no write when Heroic is running, JSON is invalid, match is ambiguous, or the
  installed Vortex.exe is missing;
- atomic write with roundtrip verification;
- immutable baseline for restore on uninstall;
- restore does not overwrite user changes made after OVLS integration.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import desktop
import heroic
import heroic_artwork
import heroic_hooks
import heroic_wait

# Re-export for backward compatibility
HEROIC_WAIT_SECONDS = heroic_wait.HEROIC_WAIT_SECONDS
HEROIC_POLL_SECONDS = heroic_wait.HEROIC_POLL_SECONDS
heroic_running = heroic_wait.heroic_running
wait_until_closed = heroic_wait.wait_until_closed
refresher_script_path = heroic_hooks.refresher_script_path
write_refresher_script = heroic_hooks.write_refresher_script
remove_refresher_script = heroic_hooks.remove_refresher_script
# Internal aliases so remaining call sites in this module keep working after
# the GamesConfig helpers moved to heroic_hooks.
_get_gamesconfig_path = heroic_hooks._get_gamesconfig_path
_read_game_config_data = heroic_hooks._read_game_config_data
_get_before_launch_script_path = heroic_hooks._get_before_launch_script_path
_set_before_launch_script_path = heroic_hooks._set_before_launch_script_path
_ensure_ovls_bin = heroic_hooks._ensure_ovls_bin
# Artwork aliases (re-export + internal call sites).
ARTWORK_FIELDS = heroic_artwork.ARTWORK_FIELDS
_artwork_source_dir = heroic_artwork._artwork_source_dir
_artwork_sources = heroic_artwork._artwork_sources
_file_url = heroic_artwork._file_url
_heroic_art_dir = heroic_artwork._heroic_art_dir
_install_artwork = heroic_artwork._install_artwork
_desired_art_urls = heroic_artwork._desired_art_urls

APP_DIR = "ovls"
BASELINE_NAME = "heroic-shortcut-baseline.json"
SHORTCUT_TITLE = "Vortex (OVLS)"

VORTEX_EXE_REL = Path("pfx") / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
SETUP_BASENAME_RE = re.compile(r"^vortex.*setup.*\.exe$", re.IGNORECASE)
VORTEX_BASENAME_RE = re.compile(r"^vortex\.exe$", re.IGNORECASE)


def _backup_dir():
    return desktop.data_home() / APP_DIR / "backups"


def baseline_path():
    return _backup_dir() / BASELINE_NAME


def _encode(data):
    return base64.b64encode(data).decode("ascii") if data is not None else None


def _decode(value):
    if value is None:
        return None
    return base64.b64decode(value.encode("ascii"))


def _read_json(path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return payload


def _write_atomic(path, data, prefix=".ovls-heroic-shortcut-"):
    try:
        mode = path.stat().st_mode & 0o777
    except FileNotFoundError:
        mode = 0o644
    fd, temporary = tempfile.mkstemp(prefix=prefix, dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def cleanup_orphaned_temps():
    """Remove OVLS atomic-write leftovers next to Heroic library files."""
    removed = []
    directories = []
    try:
        library_paths = _sideload_library_paths()
    except Exception:
        library_paths = []
    for lib_path in library_paths:
        directories.append(Path(lib_path).parent)
        directories.append(Path(lib_path).parent.parent / "GamesConfig")
    for directory in dict.fromkeys(directories):
        if not directory.is_dir():
            continue
        for path in directory.glob(".ovls-heroic-shortcut-*"):
            if path.is_file() and not path.is_symlink():
                try:
                    path.unlink()
                    removed.append(str(path))
                except OSError:
                    pass
    return removed


def _write_json(path, payload):
    data = (json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(path, data)


def _heroic_running():
    """Delegate to heroic_wait for backward compatibility."""
    return heroic_wait._heroic_running()


def _heroic_config_dirs(config_dir=None):
    """Return list of Heroic config directories (native and/or flatpak)."""
    if config_dir is not None:
        p = Path(config_dir).expanduser()
        return [p] if p.is_dir() else []

    # Delegate discovery to heroic.find_all_heroic_configs (native + flatpak).
    dirs = []
    seen = set()
    try:
        candidates = [cfg.get("path") if isinstance(cfg, dict) else cfg
                      for cfg in (heroic.find_all_heroic_configs() or [])]
    except Exception:
        candidates = []
    for p in candidates:
        if not p:
            continue
        p = Path(p)
        try:
            rp = p.expanduser().resolve()
        except OSError:
            rp = p.expanduser()
        if rp in seen:
            continue
        if (p / "config.json").is_file() or (p / "sideload_apps" / "library.json").is_file():
            dirs.append(p)
            seen.add(rp)
    return dirs


def _sideload_library_paths(config_dir=None):
    paths = []
    for cfg in _heroic_config_dirs(config_dir):
        p = cfg / "sideload_apps" / "library.json"
        if p.is_file() and not p.is_symlink():
            paths.append(p)
    return paths


def _load_library(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return None, f"parse_failed:{exc}"
    if not isinstance(data, dict):
        return None, "parse_failed:not_object"
    games = data.get("games")
    if not isinstance(games, list):
        return None, "parse_failed:games_not_list"
    return data, None


def _game_executable(game):
    install = game.get("install")
    if isinstance(install, dict):
        exe = install.get("executable")
        if isinstance(exe, str) and exe.strip():
            return exe.strip()
    return None


def _is_vortex_setup_executable(exe_path):
    if not isinstance(exe_path, str) or not exe_path.strip():
        return False
    name = Path(exe_path.replace("\\", "/")).name
    return bool(SETUP_BASENAME_RE.match(name))


def _is_vortex_executable(exe_path):
    if not isinstance(exe_path, str) or not exe_path.strip():
        return False
    name = Path(exe_path.replace("\\", "/")).name
    return bool(VORTEX_BASENAME_RE.match(name))


def _installed_vortex_exe_for_game(config_dir, app_name):
    wine_prefix, _ = heroic._read_game_config(config_dir, app_name)
    if not wine_prefix:
        return None, None
    prefix = Path(wine_prefix).expanduser()
    exe = prefix / VORTEX_EXE_REL
    if exe.is_file() and not exe.is_symlink():
        return str(exe), str(prefix)
    # Allow regular file even if symlink check is too strict? keep simple: any existing file
    if exe.exists():
        try:
            if exe.is_file():
                return str(exe), str(prefix)
        except OSError:
            return None, str(prefix)
    return None, str(prefix)


# Artwork helpers live in heroic_artwork; names are re-exported below.


def _candidate_for_game(config_dir, library_path, game, index):
    if not isinstance(game, dict):
        return None
    app_name = game.get("app_name")
    if not isinstance(app_name, str) or not app_name.strip():
        return None
    exe = _game_executable(game)
    installed_exe, wine_prefix = _installed_vortex_exe_for_game(config_dir, app_name)
    if not installed_exe:
        return None

    kind = None
    if _is_vortex_setup_executable(exe):
        kind = "setup"
    elif _is_vortex_executable(exe):
        # Case B: only accept Vortex.exe that belongs to this app's Heroic prefix.
        try:
            exe_r = str(Path(exe).expanduser().resolve())
            inst_r = str(Path(installed_exe).expanduser().resolve())
        except OSError:
            exe_r = str(Path(exe).expanduser())
            inst_r = str(Path(installed_exe).expanduser())
        if exe_r == inst_r:
            kind = "installed_exe"

    if kind is None:
        return None

    return {
        "config_dir": str(config_dir),
        "library_path": str(library_path),
        "index": index,
        "app_name": app_name,
        "title": game.get("title"),
        "installer_exe": exe,
        "installed_exe": installed_exe,
        "wine_prefix": wine_prefix,
        "kind": kind,
    }


def _find_candidates(config_dir=None):
    candidates = []
    errors = []
    for lib_path in _sideload_library_paths(config_dir):
        data, err = _load_library(lib_path)
        if err:
            errors.append({"path": str(lib_path), "reason": err})
            continue
        cfg_dir = lib_path.parent.parent  # <config>/sideload_apps/library.json
        for idx, game in enumerate(data.get("games", [])):
            cand = _candidate_for_game(cfg_dir, lib_path, game, idx)
            if cand:
                candidates.append(cand)
    return candidates, errors


def _baseline_key(config_dir, app_name, library_path):
    return f"{Path(config_dir).expanduser().resolve()}::{app_name}::{Path(library_path).expanduser().resolve()}"


def _load_baseline():
    target = baseline_path()
    if not target.exists():
        return None, None
    data = _read_json(target)
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return None, "invalid_baseline"
    return data, None


def _save_baseline(baseline):
    _write_json(baseline_path(), baseline)


# GamesConfig helpers and refresher script live in heroic_hooks; the names are
# re-exported at the top of this module for backward compatibility.


def refresher_hook_active_for_prefix(prefix):
    """Return True when any GamesConfig entry for ``prefix`` points at the
    OVLS-managed refresher script.

    Used by the launcher to decide whether to start the watcher.
    """
    script = str(refresher_script_path())
    if not script:
        return False
    try:
        candidates, _errors = _find_candidates()
    except Exception:
        return False
    for cand in candidates:
        if not _match_prefix(cand, prefix):
            continue
        current = _get_before_launch_script_path(cand.get("config_dir"), cand.get("app_name"))
        if current and current.strip() == script:
            return True
    return False


def _capture_before_launch_baseline(config_dir, library_path, app_name, game):
    """Capture baseline value of beforeLaunchScriptPath for restore.

    Stores the original (pre-OVLS) GamesConfig field under the existing
    baseline entry; saves baseline to disk. If the GamesConfig field was
    absent (no value before OVLS), the baseline records
    ``present=False`` so restore can delete the field again.
    """
    baseline, err = _load_baseline()
    if err:
        return None, err
    if baseline is None:
        baseline = {"version": 1, "entries": {}}
    key = _baseline_key(config_dir, app_name, library_path)
    if key not in baseline["entries"]:
        # The standard baseline entry is owned by _capture_baseline; create
        # a minimal placeholder so we can record GamesConfig info now.
        baseline["entries"][key] = {
            "config_dir": str(Path(config_dir).expanduser().resolve()),
            "library_path": str(Path(library_path).expanduser().resolve()),
            "app_name": app_name,
            "fields": {},
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    entry = baseline["entries"][key]
    fields = entry.setdefault("fields", {})
    if "beforeLaunchScriptPath" in fields:
        return entry, None
    current = _get_before_launch_script_path(config_dir, app_name)
    if current and current.strip():
        fields["beforeLaunchScriptPath"] = {
            "present": True,
            "value": _encode(current.encode("utf-8")),
        }
    else:
        fields["beforeLaunchScriptPath"] = {"present": False, "value": None}
    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
    try:
        _save_baseline(baseline)
    except OSError as exc:
        return None, f"baseline_write_failed:{exc}"
    return entry, None


def _restore_managed_hook(cand):
    """Remove an OVLS-owned hook, restoring the pre-OVLS value if known.

    Used when Flatpak access cannot be granted: leaving our path in
    ``beforeLaunchScriptPath`` would abort every Heroic launch with ENOENT.
    """
    script = str(refresher_script_path())
    current = _get_before_launch_script_path(cand["config_dir"], cand["app_name"])
    if not current or current.strip() != script:
        return False
    value = ""
    try:
        baseline, err = _load_baseline()
    except Exception:
        baseline, err = None, "baseline_error"
    if not err and isinstance(baseline, dict):
        entry = (baseline.get("entries") or {}).get(
            _baseline_key(cand["config_dir"], cand["app_name"], cand["library_path"])
        )
        if isinstance(entry, dict):
            field = (entry.get("fields") or {}).get("beforeLaunchScriptPath")
            if isinstance(field, dict) and field.get("present") and field.get("value"):
                try:
                    value = _decode(field["value"]).decode("utf-8")
                except Exception:
                    value = ""
    _set_before_launch_script_path(cand["config_dir"], cand["app_name"], value)
    return True


def _install_refresher_hook(cand, *, set_hook=True, capture_baseline=False, prefix=None):
    """Ensure Flatpak access, refresher script and (optionally) the hook.

    Returns ``(status, reason)`` with status ``ok``, ``skipped`` or
    ``failed``. When Flatpak access cannot be granted, an OVLS-owned hook is
    removed so Heroic never tries to execute an unreachable script.
    """
    ok, reason = heroic_hooks.ensure_flatpak_filesystem_access(cand.get("config_dir"))
    if not ok:
        _restore_managed_hook(cand)
        return "skipped", reason
    if not write_refresher_script(prefix=prefix or cand.get("wine_prefix")):
        return "failed", "refresher_script_write_failed"
    if not set_hook:
        return "ok", None
    if capture_baseline:
        _entry, berr = _capture_before_launch_baseline(
            cand["config_dir"], cand["library_path"], cand["app_name"], None
        )
        if berr:
            return "failed", berr
    if not _set_before_launch_script_path(
        cand["config_dir"], cand["app_name"], str(refresher_script_path())
    ):
        return "failed", "before_launch_script_write_failed"
    return "ok", None


def _managed_fields():
    return ["install.executable", "title", *ARTWORK_FIELDS.keys()]


def _is_gamesconfig_field(field):
    return field == "beforeLaunchScriptPath"


def _field_present(game, field, *, config_dir=None, app_name=None):
    if field == "install.executable":
        install = game.get("install")
        return isinstance(install, dict) and "executable" in install
    if _is_gamesconfig_field(field):
        if not config_dir or not app_name:
            return False
        v = _get_before_launch_script_path(config_dir, app_name)
        return bool(v and v.strip())
    return field in game


def _field_value(game, field, *, config_dir=None, app_name=None):
    if field == "install.executable":
        install = game.get("install")
        if isinstance(install, dict):
            return install.get("executable")
        return None
    if _is_gamesconfig_field(field):
        if not config_dir or not app_name:
            return None
        v = _get_before_launch_script_path(config_dir, app_name)
        return v
    return game.get(field)


def _set_field(game, field, value, *, config_dir=None, app_name=None):
    if field == "install.executable":
        install = game.get("install")
        if not isinstance(install, dict):
            install = {}
            game["install"] = install
        install["executable"] = value
        return
    if _is_gamesconfig_field(field):
        if config_dir and app_name:
            _set_before_launch_script_path(config_dir, app_name, value or "")
        return
    game[field] = value


def _del_field(game, field, *, config_dir=None, app_name=None):
    if field == "install.executable":
        install = game.get("install")
        if isinstance(install, dict) and "executable" in install:
            del install["executable"]
        return
    if _is_gamesconfig_field(field):
        # Remove field by writing empty and then stripping from GamesConfig.
        if config_dir and app_name:
            _set_before_launch_script_path(config_dir, app_name, "")
            try:
                path = _get_gamesconfig_path(config_dir, app_name)
                if path and path.is_file():
                    data = json.loads(path.read_text(encoding="utf-8"))
                    section = data.get(app_name, {})
                    if isinstance(section, dict) and "beforeLaunchScriptPath" in section:
                        del section["beforeLaunchScriptPath"]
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
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        return
    if field in game:
        del game[field]


def _capture_baseline(config_dir, library_path, app_name, game):
    baseline, err = _load_baseline()
    if err:
        return None, err
    if baseline is None:
        baseline = {"version": 1, "entries": {}}
    key = _baseline_key(config_dir, app_name, library_path)
    if key in baseline["entries"]:
        entry = baseline["entries"][key]
        if not isinstance(entry, dict):
            entry = {}
            baseline["entries"][key] = entry
        fields = entry.setdefault("fields", {})
        if not isinstance(fields, dict):
            fields = {}
            entry["fields"] = fields
        changed = False
        for field in _managed_fields():
            if field in fields:
                continue
            present = _field_present(
                game, field, config_dir=config_dir, app_name=app_name
            )
            value = _field_value(
                game, field, config_dir=config_dir, app_name=app_name
            )
            fields[field] = {
                "present": bool(present),
                "value": _encode(str(value).encode("utf-8")) if present and value is not None else None,
            }
            changed = True
        if changed:
            entry["updated_at"] = datetime.now(timezone.utc).isoformat()
            try:
                _save_baseline(baseline)
            except OSError as exc:
                return None, f"baseline_write_failed:{exc}"
        return entry, None
    fields = {}
    for field in _managed_fields():
        present = _field_present(
            game, field, config_dir=config_dir, app_name=app_name
        )
        value = _field_value(
            game, field, config_dir=config_dir, app_name=app_name
        )
        fields[field] = {
            "present": bool(present),
            "value": _encode(str(value).encode("utf-8")) if present and value is not None else None,
        }
    entry = {
        "config_dir": str(Path(config_dir).expanduser().resolve()),
        "library_path": str(Path(library_path).expanduser().resolve()),
        "app_name": app_name,
        "fields": fields,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    baseline["entries"][key] = entry
    try:
        _save_baseline(baseline)
    except OSError as exc:
        return None, f"baseline_write_failed:{exc}"
    return entry, None


def _backup_file(path, stamp):
    src = Path(path)
    target_dir = _backup_dir() / (stamp or datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")) / "heroic"
    target_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", src.name)
    target = target_dir / f"{safe}.bak"
    shutil.copy2(src, target)
    return str(target)


def _match_prefix(candidate, prefix):
    if not prefix:
        return True
    try:
        want = Path(prefix).expanduser().resolve()
    except OSError:
        want = Path(prefix).expanduser()
    cand_prefix = candidate.get("wine_prefix")
    if not cand_prefix:
        return False
    try:
        got = Path(cand_prefix).expanduser().resolve()
    except OSError:
        got = Path(cand_prefix).expanduser()
    return got == want


def _result_base():
    return {
        "status": "skipped",
        "reason": None,
        "app_name": None,
        "library_path": None,
        "config_dir": None,
        "changed": False,
        "backup": None,
        "baseline": None,
        "artwork": {},
        "hook": None,
    }


def integrate(prefix=None, stamp=None, dry_run=False, wait=True, timeout=HEROIC_WAIT_SECONDS, config_dir=None):
    """Replace Vortex-Setup.exe with installed Vortex.exe in the existing Heroic
    sideload entry and apply OVLS artwork. Never raises on expected errors.
    """
    result = _result_base()
    running = _heroic_running()
    if running is None:
        result["status"] = "attention_required"
        result["reason"] = "heroic_state_unknown"
        return result
    if running:
        if not wait or dry_run:
            result["reason"] = "heroic_running"
            return result
        try:
            closed = wait_until_closed(timeout=timeout)
        except RuntimeError as exc:
            result["status"] = "attention_required"
            result["reason"] = str(exc) or "heroic_state_unknown"
            return result
        if not closed:
            result["status"] = "attention_required"
            result["reason"] = "heroic_running_timeout"
            return result

    candidates, errors = _find_candidates(config_dir=config_dir)
    if prefix:
        candidates = [c for c in candidates if _match_prefix(c, prefix)]

    if errors and not candidates:
        # Only report parse failure if it is relevant; avoid noise.
        result["status"] = "attention_required"
        result["reason"] = errors[0]["reason"]
        result["library_path"] = errors[0]["path"]
        return result

    if not candidates:
        # Idempotent: if a baseline entry for this prefix is already in desired state, report ok.
        baseline, berr = _load_baseline()
        if not berr and isinstance(baseline, dict):
            for bentry in (baseline.get("entries") or {}).values():
                desired_art = _desired_art_urls(bentry.get("config_dir"), install=False)
                lib_path = Path(bentry.get("library_path", ""))
                app_name = bentry.get("app_name")
                cfg_dir = Path(bentry.get("config_dir", lib_path.parent.parent))
                if not lib_path.is_file() or not isinstance(app_name, str):
                    continue
                inst_exe, wine_prefix = _installed_vortex_exe_for_game(cfg_dir, app_name)
                if prefix and wine_prefix:
                    try:
                        want = Path(prefix).expanduser().resolve()
                        got = Path(wine_prefix).expanduser().resolve()
                    except OSError:
                        want = Path(prefix).expanduser(); got = Path(wine_prefix).expanduser()
                    if want != got:
                        continue
                data2, lerr = _load_library(lib_path)
                if lerr:
                    continue
                for g in data2.get("games", []):
                    if not isinstance(g, dict) or g.get("app_name") != app_name:
                        continue
                    exe = _game_executable(g)
                    try:
                        same = bool(inst_exe) and Path(exe).expanduser().resolve() == Path(inst_exe).expanduser().resolve()
                    except Exception:
                        same = bool(inst_exe) and exe == inst_exe
                    ok = same
                    if g.get("title") != SHORTCUT_TITLE:
                        ok = False
                    for f, v in desired_art.items():
                        if g.get(f) != v:
                            ok = False
                    if ok:
                        result["status"] = "ok"
                        result["reason"] = "already_integrated"
                        result["app_name"] = app_name
                        result["library_path"] = str(lib_path)
                        result["config_dir"] = str(cfg_dir)
                        return result
        result["reason"] = "vortex_setup_not_found"
        return result
    if len(candidates) > 1:
        result["status"] = "attention_required"
        result["reason"] = "ambiguous"
        result["candidates"] = [
            {"app_name": c.get("app_name"), "library_path": c.get("library_path")}
            for c in candidates
        ]
        return result

    cand = candidates[0]
    result["app_name"] = cand["app_name"]
    result["library_path"] = cand["library_path"]
    result["config_dir"] = cand["config_dir"]

    # Fail-safe for an already-installed OVLS hook: verify that Flatpak Heroic
    # can still reach the script. If not, remove our hook so launches do not
    # abort with ENOENT (auto-refresh is lost, launch is preserved).
    _current_hook = _get_before_launch_script_path(cand["config_dir"], cand["app_name"])
    if (not dry_run and _current_hook
            and _current_hook.strip() == str(refresher_script_path())):
        _access_ok, _access_reason = heroic_hooks.ensure_flatpak_filesystem_access(cand["config_dir"])
        if not _access_ok:
            _restore_managed_hook(cand)
            result["hook"] = {"status": "skipped", "reason": _access_reason}

    lib_path = Path(cand["library_path"])
    data, err = _load_library(lib_path)
    if err:
        result["status"] = "attention_required"
        result["reason"] = err
        return result

    games = data.get("games", [])
    match = None
    for idx, game in enumerate(games):
        if not isinstance(game, dict):
            continue
        if game.get("app_name") == cand["app_name"]:
            match = (idx, game)
            break
    if match is None:
        result["reason"] = "vortex_setup_not_found"
        return result
    _, game = match

    exe = _game_executable(game)
    desired_art = _desired_art_urls(cand["config_dir"], install=False)

    def _same_path(a, b):
        try:
            return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
        except OSError:
            return str(a) == str(b)

    is_setup = _is_vortex_setup_executable(exe)
    is_installed_target = (
        _is_vortex_executable(exe)
        and _same_path(exe, cand["installed_exe"])
        and cand.get("kind") == "installed_exe"
    )

    if not is_setup and not is_installed_target:
        # Maybe already integrated or changed by user; check if already Vortex.exe with OVLS art.
        already_ok = _is_vortex_executable(exe) and _same_path(exe, cand["installed_exe"])
        if game.get("title") != SHORTCUT_TITLE:
            already_ok = False
        for f, v in desired_art.items():
            if game.get(f) != v:
                already_ok = False
                break
        if already_ok:
            # Ensure refresher hook/script exist without overwriting user values.
            current_bl = _get_before_launch_script_path(cand["config_dir"], cand["app_name"])
            hook_needs = not current_bl or not current_bl.strip()
            script_needs = not refresher_script_path().is_file()
            if hook_needs or script_needs:
                if dry_run:
                    result["status"] = "would_change"
                    result["changed"] = True
                    result["changes"] = ["beforeLaunchScriptPath"] if hook_needs else ["refresher_script"]
                    return result
                hook_status, hook_reason = _install_refresher_hook(
                    cand, set_hook=hook_needs, capture_baseline=hook_needs,
                    prefix=prefix,
                )
                if hook_status == "failed":
                    result["status"] = "attention_required"
                    result["reason"] = hook_reason
                    return result
                if hook_status == "skipped":
                    result["hook"] = {"status": "skipped", "reason": hook_reason}
            result["status"] = "ok"
            result["reason"] = "already_integrated"
            return result
        result["reason"] = "vortex_setup_not_found"
        return result

    changes = {}
    if is_setup and exe != cand["installed_exe"]:
        changes["install.executable"] = cand["installed_exe"]
    if game.get("title") != SHORTCUT_TITLE:
        changes["title"] = SHORTCUT_TITLE
    for field, url in desired_art.items():
        if game.get(field) != url:
            changes[field] = url

    if not changes:
        current_bl = _get_before_launch_script_path(cand["config_dir"], cand["app_name"])
        hook_needs = not current_bl or not current_bl.strip()
        script_needs = not refresher_script_path().is_file()
        if hook_needs or script_needs:
            if dry_run:
                result["status"] = "would_change"
                result["changed"] = True
                result["changes"] = ["beforeLaunchScriptPath"] if hook_needs else ["refresher_script"]
                return result
            hook_status, hook_reason = _install_refresher_hook(
                cand, set_hook=hook_needs, capture_baseline=hook_needs,
                prefix=prefix,
            )
            if hook_status == "failed":
                result["status"] = "attention_required"
                result["reason"] = hook_reason
                return result
            if hook_status == "skipped":
                result["hook"] = {"status": "skipped", "reason": hook_reason}
        result["status"] = "ok"
        result["reason"] = "already_integrated"
        return result

    if dry_run:
        result["status"] = "would_change"
        result["changed"] = True
        result["changes"] = sorted(changes.keys())
        return result

    baseline_entry, berr = _capture_baseline(cand["config_dir"], cand["library_path"], cand["app_name"], game)
    if berr:
        result["status"] = "attention_required"
        result["reason"] = berr
        return result
    result["baseline"] = "present"

    # Capture beforeLaunchScriptPath baseline from GamesConfig.
    # Only capture if the field exists and is non-empty.
    _bl_entry, _bl_err = _capture_before_launch_baseline(
        cand["config_dir"], cand["library_path"], cand["app_name"], game
    )
    if _bl_err:
        result["status"] = "attention_required"
        result["reason"] = _bl_err
        return result

    # Ensure Flatpak access and (re)create the stable refresher script before
    # pointing Heroic at it — Heroic aborts the launch when the script path is
    # unreachable, so both the override and the script must be ready first.
    current_bl = _get_before_launch_script_path(cand["config_dir"], cand["app_name"])
    hook_prev = current_bl
    hook_needs = not current_bl or not current_bl.strip()
    hook_changed = False
    hook_status, hook_reason = _install_refresher_hook(
        cand, set_hook=hook_needs, capture_baseline=False, prefix=prefix,
    )
    if hook_status == "failed":
        result["status"] = "attention_required"
        result["reason"] = hook_reason
        return result
    if hook_status == "skipped":
        result["hook"] = {"status": "skipped", "reason": hook_reason}
    elif hook_needs:
        hook_changed = True

    try:
        # Copy art into Heroic config dir so sandboxed Heroic can read it.
        _desired_art_urls(cand["config_dir"], install=True)

        backup = _backup_file(lib_path, stamp)
        result["backup"] = backup
        for field, value in changes.items():
            _set_field(game, field, value)

        payload = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        _write_atomic(lib_path, payload)
        # Verify
        verify_data, verr = _load_library(lib_path)
        if verr:
            raise ValueError(verr)
        vgame = None
        for g in verify_data.get("games", []):
            if isinstance(g, dict) and g.get("app_name") == cand["app_name"]:
                vgame = g
                break
        if vgame is None:
            raise ValueError("entry_missing_after_write")
        vexe = _game_executable(vgame)
        try:
            exe_ok = Path(vexe).expanduser().resolve() == Path(cand["installed_exe"]).expanduser().resolve()
        except Exception:
            exe_ok = vexe == cand["installed_exe"]
        if not exe_ok:
            raise ValueError("executable_not_applied")
        if vgame.get("title") != SHORTCUT_TITLE:
            raise ValueError("title_not_applied")
        for field, url in desired_art.items():
            if vgame.get(field) != url:
                raise ValueError(f"art_not_applied:{field}")
    except Exception as exc:
        if hook_changed:
            try:
                prev = hook_prev if isinstance(hook_prev, str) and hook_prev.strip() else ""
                _set_before_launch_script_path(cand["config_dir"], cand["app_name"], prev)
            except Exception:
                pass
        result["status"] = "attention_required"
        result["reason"] = f"write_failed:{exc}"
        return result

    result["status"] = "ok"
    result["changed"] = True
    result["artwork"] = {k: "ok" for k in desired_art}
    return result


def _current_managed_value(game, field, *, config_dir=None, app_name=None):
    return _field_value(game, field, config_dir=config_dir, app_name=app_name)


def restore(prefix=None, stamp=None, dry_run=False, wait=True, timeout=HEROIC_WAIT_SECONDS, config_dir=None):
    """Restore original managed fields from baseline. Does not overwrite user
    changes made after OVLS integration.
    """
    result = {
        "status": "skipped",
        "reason": None,
        "restored": [],
        "skipped_user_changed": [],
        "unrestored": [],
    }
    baseline, err = _load_baseline()
    if err:
        result["status"] = "attention_required"
        result["reason"] = err
        return result
    if baseline is None:
        result["reason"] = "no_baseline"
        return result

    # Pick relevant baseline entries. If prefix given, filter to entries whose
    # library/config corresponds to games with that wine prefix? Easier: try all
    # entries; only act where library exists and app_name found.
    entries = baseline.get("entries", {})
    if not isinstance(entries, dict) or not entries:
        result["reason"] = "no_baseline"
        return result

    running = _heroic_running()
    if running is None:
        result["status"] = "attention_required"
        result["reason"] = "heroic_state_unknown"
        return result
    if running:
        if not wait or dry_run:
            result["status"] = "attention_required"
            result["reason"] = "heroic_running"
            return result
        try:
            closed = wait_until_closed(timeout=timeout)
        except RuntimeError as exc:
            result["status"] = "attention_required"
            result["reason"] = str(exc) or "heroic_state_unknown"
            return result
        if not closed:
            result["status"] = "attention_required"
            result["reason"] = "heroic_running_timeout"
            return result

    any_changed = False
    restored_keys = []

    for key, bentry in entries.items():
        desired_art = _desired_art_urls(bentry.get("config_dir"), install=False)
        lib_path = Path(bentry.get("library_path", ""))
        app_name = bentry.get("app_name")
        if not lib_path.is_file() or not isinstance(app_name, str):
            continue
        cfg_dir = Path(bentry.get("config_dir", lib_path.parent.parent))
        inst_exe, wine_prefix = _installed_vortex_exe_for_game(cfg_dir, app_name)
        if not inst_exe and wine_prefix:
            inst_exe = str(Path(wine_prefix).expanduser() / VORTEX_EXE_REL)

        # If prefix filter provided, only restore entries matching that prefix.
        if prefix:
            # If we can't resolve, also check baseline-stored exe path vs prefix
            if wine_prefix:
                try:
                    want = Path(prefix).expanduser().resolve()
                    got = Path(wine_prefix).expanduser().resolve()
                except OSError:
                    want = Path(prefix).expanduser()
                    got = Path(wine_prefix).expanduser()
                if want != got:
                    continue
            else:
                continue

        data, lerr = _load_library(lib_path)
        if lerr:
            result["unrestored"].append({"app_name": app_name, "reason": lerr})
            continue
        game = None
        for g in data.get("games", []):
            if isinstance(g, dict) and g.get("app_name") == app_name:
                game = g
                break
        if game is None:
            continue

        fields = bentry.get("fields", {})
        if not isinstance(fields, dict):
            continue

        # Determine OVLS-managed expected current values.
        # install.executable managed value = installed Vortex.exe (from current state at integrate time)
        # but we didn't store it explicitly; we know we set it to installed vortex exe.
        # For restore, we should restore to baseline original only if current == value we set.
        # Baseline has original. We need the "OVLS value" - for exe, it was installed_exe.
        # For art, it was desired_art url.
        ovls_values = {}
        if inst_exe:
            ovls_values["install.executable"] = inst_exe
        ovls_values["title"] = SHORTCUT_TITLE
        for f, v in desired_art.items():
            ovls_values[f] = v
        # OVLS-managed value for beforeLaunchScriptPath is the stable refresher path.
        ovls_values["beforeLaunchScriptPath"] = str(refresher_script_path())

        changes = []
        unknown_value_skip = False
        for field, info in fields.items():
            if not isinstance(info, dict):
                continue
            original_present = bool(info.get("present"))
            original_raw = info.get("value")
            original_value = None
            if original_present and original_raw is not None:
                try:
                    original_value = base64.b64decode(original_raw.encode("ascii")).decode("utf-8")
                except Exception:
                    original_value = None
            if field == "title" and original_value == SHORTCUT_TITLE:
                # Baseline captured after a legacy integration already carried
                # the OVLS title; the clean pre-integration name is plain Vortex.
                original_value = "Vortex"
                original_present = True
            current = _current_managed_value(
                game, field, config_dir=cfg_dir, app_name=app_name,
            )
            ovls_val = ovls_values.get(field)
            # Only restore if current still equals OVLS-managed value.
            if ovls_val is not None and current == ovls_val:
                changes.append((field, original_present, original_value))
            elif ovls_val is not None and current != ovls_val:
                # User changed after integration - do not overwrite.
                result["skipped_user_changed"].append({"app_name": app_name, "field": field})
            else:
                # Can't determine OVLS value (e.g. installed exe missing). Be conservative: skip.
                unknown_value_skip = True
                result["skipped_user_changed"].append({"app_name": app_name, "field": field, "reason": "ovls_value_unknown"})

        if not changes:
            continue

        if dry_run:
            result["restored"].extend([{"app_name": app_name, "field": f} for f, _, _ in changes])
            any_changed = True
            continue

        backup = _backup_file(lib_path, stamp)
        gc_path = _get_gamesconfig_path(cfg_dir, app_name)
        gc_backup = None
        if gc_path and any(_is_gamesconfig_field(f) for f, _, _ in changes):
            try:
                if Path(gc_path).is_file():
                    gc_backup = _backup_file(Path(gc_path), stamp)
            except Exception:
                gc_backup = None
        for field, original_present, original_value in changes:
            if original_present:
                _set_field(
                    game, field, original_value,
                    config_dir=cfg_dir, app_name=app_name,
                )
            else:
                _del_field(
                    game, field,
                    config_dir=cfg_dir, app_name=app_name,
                )
        try:
            payload = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            _write_atomic(lib_path, payload)
            vdata, verr = _load_library(lib_path)
            if verr:
                raise ValueError(verr)
            vgame = None
            for g in vdata.get("games", []):
                if isinstance(g, dict) and g.get("app_name") == app_name:
                    vgame = g
                    break
            if vgame is None:
                raise ValueError("entry_missing_after_write")
            for field, original_present, original_value in changes:
                cur = _current_managed_value(
                    vgame, field, config_dir=cfg_dir, app_name=app_name,
                )
                if original_present:
                    if cur != original_value:
                        raise ValueError(f"restore_not_applied:{field}")
                else:
                    if _field_present(
                        vgame, field, config_dir=cfg_dir, app_name=app_name,
                    ):
                        raise ValueError(f"restore_not_applied:{field}")
        except Exception as exc:
            if gc_backup and gc_path:
                try:
                    shutil.copy2(gc_backup, gc_path)
                except Exception:
                    pass
            result["unrestored"].append({"app_name": app_name, "reason": str(exc), "backup": backup})
            continue

        result["restored"].extend([{"app_name": app_name, "field": f} for f, _, _ in changes])
        any_changed = True
        if not unknown_value_skip:
            # Keep the baseline entry when a field could not be judged
            # (ovls_value_unknown): a later restore may resolve it.
            restored_keys.append(key)

        # beforeLaunchScriptPath is now handled by the same managed-fields
        # flow (field "beforeLaunchScriptPath" via GamesConfig); no extra block.

    if result["unrestored"]:
        result["status"] = "attention_required"
        result["reason"] = "partial_restore"
    elif any_changed:
        result["status"] = "would_change" if dry_run else "ok"
        if dry_run:
            result["changed"] = True
    else:
        result["status"] = "skipped"
        result["reason"] = result["reason"] or "nothing_to_restore"

    # Remove the managed refresher script only when no managed hook still
    # points at it (i.e. every entry was restored or never hooked).
    if not dry_run and not result["unrestored"]:
        if _remove_refresher_if_unused():
            _remove_flatpak_override_if_unused()
        # Remove OVLS-managed artwork copies from Heroic config dirs.
        baseline, err = _load_baseline()
        entries = baseline.get("entries") if (not err and isinstance(baseline, dict)) else None
        if isinstance(entries, dict):
            for bentry in entries.values():
                if isinstance(bentry, dict) and bentry.get("config_dir"):
                    _remove_owned_art_dir(bentry["config_dir"])

    if not dry_run and restored_keys:
        # Drop restored entries after the cleanup above (it reads the baseline
        # to find the Flatpak override and artwork dirs of those entries).
        for key in restored_keys:
            entries.pop(key, None)
        try:
            if entries:
                _save_baseline(baseline)
            else:
                baseline_path().unlink()
        except OSError:
            pass
    return result


def _remove_refresher_if_unused():
    """Delete the refresher script when no GamesConfig entry references it."""
    script = str(refresher_script_path())
    baseline, err = _load_baseline()
    if err:
        return False
    # Restored entries are removed from the baseline; an absent file means
    # nothing is left to protect.
    entries = (baseline or {}).get("entries") if isinstance(baseline, dict) else {}
    if not isinstance(entries, dict):
        entries = {}
    for bentry in entries.values():
        if not isinstance(bentry, dict):
            continue
        cfg_dir = bentry.get("config_dir")
        app_name = bentry.get("app_name")
        if not cfg_dir or not app_name:
            continue
        current = _get_before_launch_script_path(cfg_dir, app_name)
        if current and current.strip() == script:
            return False
    return remove_refresher_script()


def _remove_flatpak_override_if_unused():
    """Remove the narrow Flatpak filesystem override after restore/uninstall."""
    baseline, err = _load_baseline()
    if err:
        return
    entries = (baseline or {}).get("entries") if isinstance(baseline, dict) else {}
    if not isinstance(entries, dict):
        return
    for bentry in entries.values():
        if not isinstance(bentry, dict):
            continue
        cfg_dir = bentry.get("config_dir")
        if cfg_dir and heroic_hooks.is_flatpak_config(cfg_dir):
            heroic_hooks.remove_flatpak_filesystem_access(cfg_dir)


def _remove_owned_art_dir(config_dir):
    """Remove OVLS-managed artwork files from Heroic config dir (best-effort)."""
    try:
        art_dir = _heroic_art_dir(config_dir)
    except Exception:
        return
    if not art_dir.is_dir() or art_dir.is_symlink():
        return
    owned = set(ARTWORK_FIELDS.values())
    for name in owned:
        p = art_dir / name
        try:
            if p.exists() and not p.is_symlink() and p.is_file():
                p.unlink()
        except OSError:
            pass
    try:
        for p in art_dir.glob('.ovls-art-*.tmp'):
            try:
                if p.is_file() and not p.is_symlink():
                    p.unlink()
            except OSError:
                pass
    except OSError:
        pass
    try:
        art_dir.rmdir()
    except OSError:
        pass


def status(prefix=None, config_dir=None):
    """Read-only status for Heroic sideload Vortex integration."""
    result = {
        "status": "skipped",
        "reason": None,
        "app_name": None,
        "library_path": None,
    }
    candidates, errors = _find_candidates(config_dir=config_dir)
    if prefix:
        candidates = [c for c in candidates if _match_prefix(c, prefix)]
    if not candidates:
        # Check if already integrated.
        baseline, err = _load_baseline()
        if err:
            return {"status": "attention_required", "reason": err}
        if baseline and isinstance(baseline.get("entries"), dict):
            for bentry in baseline["entries"].values():
                desired_art = _desired_art_urls(bentry.get("config_dir"), install=False)
                lib_path = Path(bentry.get("library_path", ""))
                app_name = bentry.get("app_name")
                if not lib_path.is_file() or not isinstance(app_name, str):
                    continue
                data, lerr = _load_library(lib_path)
                if lerr:
                    continue
                for g in data.get("games", []):
                    if isinstance(g, dict) and g.get("app_name") == app_name:
                        cfg_dir = Path(bentry.get("config_dir", lib_path.parent.parent))
                        inst_exe, wine_prefix = _installed_vortex_exe_for_game(cfg_dir, app_name)
                        if prefix and wine_prefix:
                            try:
                                want = Path(prefix).expanduser().resolve()
                                got = Path(wine_prefix).expanduser().resolve()
                            except OSError:
                                want = Path(prefix).expanduser(); got = Path(wine_prefix).expanduser()
                            if want != got:
                                continue
                        exe = _game_executable(g)
                        try:
                            same = bool(inst_exe) and Path(exe).expanduser().resolve() == Path(inst_exe).expanduser().resolve()
                        except Exception:
                            same = bool(inst_exe) and exe == inst_exe
                        ok = same
                        if g.get("title") != SHORTCUT_TITLE:
                            ok = False
                        for f, v in desired_art.items():
                            if g.get(f) != v:
                                ok = False
                        return {
                            "status": "ok" if ok else "attention_required",
                            "reason": None if ok else "drifted",
                            "app_name": app_name,
                            "library_path": str(lib_path),
                            "integrated": ok,
                        }
        if errors:
            return {"status": "attention_required", "reason": errors[0]["reason"], "library_path": errors[0]["path"]}
        result["reason"] = "vortex_setup_not_found"
        return result

    if len(candidates) > 1:
        return {"status": "attention_required", "reason": "ambiguous", "candidates": len(candidates)}
    cand = candidates[0]
    # Case B fully integrated: installed exe + all OVLS art already present.
    desired_art = _desired_art_urls(cand.get("config_dir"), install=False)
    lib_path = Path(cand["library_path"])
    data, lerr = _load_library(lib_path)
    if not lerr:
        for g in data.get("games", []):
            if isinstance(g, dict) and g.get("app_name") == cand["app_name"]:
                exe = _game_executable(g)
                try:
                    same = bool(cand.get("installed_exe")) and Path(exe).expanduser().resolve() == Path(cand.get("installed_exe")).expanduser().resolve()
                except Exception:
                    same = bool(cand.get("installed_exe")) and exe == cand.get("installed_exe")
                ok = same
                if g.get("title") != SHORTCUT_TITLE:
                    ok = False
                for f, v in desired_art.items():
                    if g.get(f) != v:
                        ok = False
                if ok:
                    return {
                        "status": "ok",
                        "reason": "already_integrated",
                        "app_name": cand["app_name"],
                        "library_path": cand["library_path"],
                        "integrated": True,
                    }
                break
    result["app_name"] = cand["app_name"]
    result["library_path"] = cand["library_path"]
    result["reason"] = "vortex_setup_not_integrated"
    return result


