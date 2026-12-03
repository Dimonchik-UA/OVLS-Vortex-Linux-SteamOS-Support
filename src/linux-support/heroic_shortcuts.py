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
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import desktop
import heroic

APP_DIR = "ovls"
BASELINE_NAME = "heroic-shortcut-baseline.json"
HEROIC_WAIT_SECONDS = 300
HEROIC_POLL_SECONDS = 2
SHORTCUT_TITLE = "Vortex (OVLS)"

# Managed artwork fields. Only fields confirmed by current Heroic GameInfo/types
# (src/common/types.ts: art_cover, art_square, art_icon, art_logo, art_background)
# and suitable for available OVLS assets are written.
ARTWORK_FIELDS = {
    "art_cover": "library_grid_600x900.png",
    "art_square": "shortcut_icon_original_256x256.png",
    "art_background": "library_hero_3840x1240.png",
    "art_icon": "ovls.png",
}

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


def _write_json(path, payload):
    data = (json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(path, data)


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


def _heroic_config_dirs(config_dir=None):
    if config_dir is not None:
        p = Path(config_dir).expanduser()
        return [p] if p.is_dir() else []
    dirs = []
    seen = set()
    candidates = []
    if hasattr(heroic, "find_all_heroic_configs"):
        try:
            for cfg in heroic.find_all_heroic_configs() or []:
                p = cfg.get("path") if isinstance(cfg, dict) else cfg
                if p:
                    candidates.append(Path(p))
        except Exception:
            candidates = []
    if not candidates:
        for attr in ("_native_config_candidates", "_flatpak_config_candidates"):
            fn = getattr(heroic, attr, None)
            if callable(fn):
                try:
                    candidates.extend(fn())
                except Exception:
                    pass
    if not candidates:
        # Conservative defaults
        candidates = [
            Path.home() / ".config" / "heroic",
            Path.home() / ".var" / "app" / "com.heroicgameslauncher.hgl" / "config" / "heroic",
        ]
    for p in candidates:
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


def _artwork_source_dir():
    # Prefer installed layout: <...>/linux-support/assets
    here = Path(__file__).resolve().parent
    return here / "assets"


def _artwork_sources():
    src_dir = _artwork_source_dir()
    sources = {}
    for field, filename in ARTWORK_FIELDS.items():
        p = src_dir / filename
        if not p.is_file():
            steam_p = src_dir / "steam-artwork" / filename
            if steam_p.is_file():
                p = steam_p
        if p.is_file():
            sources[field] = p
    return sources


def _file_url(path):
    # Heroic accepts file:// URLs for local art; keep absolute path.
    p = Path(path).expanduser().resolve()
    return "file://" + p.as_posix()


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


def _heroic_art_dir(config_dir):
    return Path(config_dir).expanduser() / "ovls-assets"


def _install_artwork(config_dir):
    """Copy OVLS art into Heroic config dir so Flatpak/sandboxed Heroic can read it."""
    sources = _artwork_sources()
    if not sources:
        return {}
    target_dir = _heroic_art_dir(config_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    urls = {}
    for field, src in sources.items():
        filename = ARTWORK_FIELDS.get(field) or src.name
        target = target_dir / filename
        try:
            same = target.is_file() and target.read_bytes() == src.read_bytes()
        except OSError:
            same = False
        if not same:
            tmp = target.with_name(".ovls-art-" + target.name + ".tmp")
            try:
                shutil.copy2(src, tmp)
                os.replace(tmp, target)
            finally:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except OSError:
                    pass
        urls[field] = _file_url(target)
    return urls


def _desired_art_urls(config_dir=None, install=False):
    if config_dir:
        target_dir = _heroic_art_dir(config_dir)
        urls = {}
        for field, filename in ARTWORK_FIELDS.items():
            src_dir = _artwork_source_dir()
            src = src_dir / filename
            if not src.is_file():
                src = src_dir / "steam-artwork" / filename
            if src.is_file():
                urls[field] = _file_url(target_dir / filename)
        if install:
            _install_artwork(config_dir)
        return urls
    urls = {}
    for field, src in _artwork_sources().items():
        urls[field] = _file_url(src)
    return urls


def _managed_fields():
    return ["install.executable", "title", *ARTWORK_FIELDS.keys()]


def _field_present(game, field):
    if field == "install.executable":
        install = game.get("install")
        return isinstance(install, dict) and "executable" in install
    return field in game


def _field_value(game, field):
    if field == "install.executable":
        install = game.get("install")
        if isinstance(install, dict):
            return install.get("executable")
        return None
    return game.get(field)


def _set_field(game, field, value):
    if field == "install.executable":
        install = game.get("install")
        if not isinstance(install, dict):
            install = {}
            game["install"] = install
        install["executable"] = value
        return
    game[field] = value


def _del_field(game, field):
    if field == "install.executable":
        install = game.get("install")
        if isinstance(install, dict) and "executable" in install:
            del install["executable"]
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
        return baseline["entries"][key], None
    fields = {}
    for field in _managed_fields():
        present = _field_present(game, field)
        value = _field_value(game, field)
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

    # Copy art into Heroic config dir so sandboxed Heroic can read it.
    _desired_art_urls(cand["config_dir"], install=True)

    backup = _backup_file(lib_path, stamp)
    result["backup"] = backup
    for field, value in changes.items():
        _set_field(game, field, value)

    try:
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
        result["status"] = "attention_required"
        result["reason"] = f"write_failed:{exc}"
        return result

    result["status"] = "ok"
    result["changed"] = True
    result["artwork"] = {k: "ok" for k in desired_art}
    return result


def _current_managed_value(game, field):
    return _field_value(game, field)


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

        changes = []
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
            current = _current_managed_value(game, field)
            ovls_val = ovls_values.get(field)
            # Only restore if current still equals OVLS-managed value.
            if ovls_val is not None and current == ovls_val:
                changes.append((field, original_present, original_value))
            elif ovls_val is not None and current != ovls_val:
                # User changed after integration - do not overwrite.
                result["skipped_user_changed"].append({"app_name": app_name, "field": field})
            else:
                # Can't determine OVLS value (e.g. installed exe missing). Be conservative: skip.
                result["skipped_user_changed"].append({"app_name": app_name, "field": field, "reason": "ovls_value_unknown"})

        if not changes:
            continue

        if dry_run:
            result["restored"].extend([{"app_name": app_name, "field": f} for f, _, _ in changes])
            any_changed = True
            continue

        backup = _backup_file(lib_path, stamp)
        for field, original_present, original_value in changes:
            if original_present:
                _set_field(game, field, original_value)
            else:
                _del_field(game, field)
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
                cur = _current_managed_value(vgame, field)
                if original_present:
                    if cur != original_value:
                        raise ValueError(f"restore_not_applied:{field}")
                else:
                    if _field_present(vgame, field):
                        raise ValueError(f"restore_not_applied:{field}")
        except Exception as exc:
            result["unrestored"].append({"app_name": app_name, "reason": str(exc), "backup": backup})
            continue

        result["restored"].extend([{"app_name": app_name, "field": f} for f, _, _ in changes])
        any_changed = True

    if result["unrestored"]:
        result["status"] = "attention_required"
        result["reason"] = "partial_restore"
    elif any_changed:
        result["status"] = "ok"
    else:
        result["status"] = "skipped"
        result["reason"] = result["reason"] or "nothing_to_restore"
    return result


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


