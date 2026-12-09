"""Lutris entry integration for OVLS (managed shortcut fields, media and icon).

Analogous to the Heroic sideload entry integration: OVLS keeps the existing
Lutris entry of Vortex usable. It points the entry at the installed
Vortex.exe when the current value is missing or a setup stub, installs the
OVLS icon and media (horizontal banner and vertical cover), records the
original values in a baseline, and restores them on uninstall only when the
user did not change them afterwards.

Only OVLS-managed values are changed. The Lutris database is touched only for
the flags and the visible name of that one game, and global settings, other
games and the Lutris sources are never modified.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import urllib.parse
from pathlib import Path

import desktop
import lutris

BASELINE_NAME = "lutris-entry-baseline.json"
VORTEX_EXE_REL = Path("drive_c") / "Program Files" / "Vortex" / "Vortex.exe"
ICON_TEMPLATE = "lutris_%s.png"
MEDIA_SUFFIXES = (".jpg", ".png")
# Same visible name Steam and Heroic integrations use.
SHORTCUT_TITLE = "Vortex (OVLS)"

# Managed Lutris media: directory, DB flag and OVLS artwork (first existing).
MEDIA_KINDS = {
    "banner": {
        "dir": "banners",
        "flag": "has_custom_banner",
        "sources": ("steam-artwork/library_hero_3840x1240.png", "ovls.png"),
    },
    "cover": {
        "dir": "coverart",
        "flag": "has_custom_coverart_big",
        "sources": ("steam-artwork/library_grid_600x900.png", "ovls.png"),
    },
}


def _ovls_dir():
    return desktop.data_home() / "ovls"


def baseline_path():
    return _ovls_dir() / "backups" / BASELINE_NAME


def _media_backup_dir():
    return _ovls_dir() / "backups" / "lutris-media"


def _assets_dir():
    return Path(__file__).resolve().parent / "assets"


def icon_source():
    return _assets_dir() / "ovls.png"


def icon_path(game):
    """Lutris icon path for a game (``<data>/icons/hicolor/128x128/apps``)."""
    data_dir = game.get("data_dir")
    slug = game.get("slug")
    if not data_dir or not slug:
        return None
    return (
        Path(data_dir).parent
        / "icons"
        / "hicolor"
        / "128x128"
        / "apps"
        / (ICON_TEMPLATE % slug)
    )


def _media_source(kind):
    for name in MEDIA_KINDS[kind]["sources"]:
        candidate = _assets_dir() / name
        if candidate.is_file():
            return candidate
    return None


def _media_candidates(game, kind):
    """Possible Lutris media files for a game, in Lutris priority order."""
    data_dir = game.get("data_dir")
    slug = game.get("slug")
    if not data_dir or not slug:
        return []
    directory = Path(data_dir) / MEDIA_KINDS[kind]["dir"]
    return [directory / (slug + suffix) for suffix in MEDIA_SUFFIXES]


def _sha256(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _write_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass


def _load_baseline():
    try:
        data = json.loads(baseline_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "entries": {}}
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return None
    return data


def _save_baseline(baseline):
    payload = (json.dumps(baseline, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _write_atomic(baseline_path(), payload)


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
    return target in (_resolved(game.get("prefix")), _resolved(game.get("wine_prefix")))


def _entry_matches(entry, target):
    if target is None:
        return True
    return target in (_resolved(entry.get("prefix")), _resolved(entry.get("wine_prefix")))


def _looks_like_setup(exe):
    name = Path(exe).name.lower()
    return "vortex-setup" in name or "vortex_setup" in name


def _read_flag(db_path, game_id, column):
    if not db_path or game_id is None:
        return None
    uri = "file:%s?mode=ro" % urllib.parse.quote(str(Path(db_path)))
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            row = connection.execute(
                "SELECT %s FROM games WHERE id = ?" % column, (game_id,)
            ).fetchone()
        finally:
            connection.close()
        return int(row[0] or 0) if row else None
    except (sqlite3.Error, OSError):
        return None


def _set_flag(db_path, game_id, column, value):
    """Set one flag for one game only. Returns True only when verified."""
    if not db_path or game_id is None or not column:
        return False
    try:
        expected = int(value)
    except (TypeError, ValueError):
        return False
    try:
        connection = sqlite3.connect(str(db_path), timeout=5)
        try:
            cursor = connection.execute(
                "UPDATE games SET %s = ? WHERE id = ?" % column, (expected, game_id)
            )
            if cursor.rowcount != 1:
                connection.rollback()
                return False
            connection.commit()
        finally:
            connection.close()
    except (sqlite3.Error, OSError):
        return False
    return _read_flag(db_path, game_id, column) == expected


def _read_game_name(db_path, game_id):
    if not db_path or game_id is None:
        return None
    uri = "file:%s?mode=ro" % urllib.parse.quote(str(Path(db_path)))
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            row = connection.execute("SELECT name FROM games WHERE id = ?", (game_id,)).fetchone()
        finally:
            connection.close()
        return row[0] if row else None
    except (sqlite3.Error, OSError):
        return None


def _read_game_name_state(db_path, game_id):
    """Return ``(row_exists, name)``; unreadable DB counts as missing."""
    if not db_path or game_id is None:
        return False, None
    uri = "file:%s?mode=ro" % urllib.parse.quote(str(Path(db_path)))
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            row = connection.execute("SELECT name FROM games WHERE id = ?", (game_id,)).fetchone()
        finally:
            connection.close()
        return (row is not None), (row[0] if row else None)
    except (sqlite3.Error, OSError):
        return False, None


def _set_game_name(db_path, game_id, value):
    """Rename one game only. Returns True only when verified.

    An empty string is a valid original name; ``None`` is ambiguous
    (missing row / unreadable DB / NULL capture) and is refused here.
    """
    if not db_path or game_id is None or value is None:
        return False
    try:
        connection = sqlite3.connect(str(db_path), timeout=5)
        try:
            cursor = connection.execute(
                "UPDATE games SET name = ? WHERE id = ?", (value, game_id)
            )
            if cursor.rowcount != 1:
                connection.rollback()
                return False
            connection.commit()
        finally:
            connection.close()
    except (sqlite3.Error, OSError, TypeError, ValueError):
        return False
    return _read_game_name(db_path, game_id) == value


def _sync_name(entry, game):
    """Give the entry the same visible name as Steam/Heroic integrations."""
    db_path = game.get("db_path")
    game_id = game.get("id")
    if not db_path or game_id is None:
        return "not_applicable"
    name = entry.setdefault("name", {"original": None, "managed": None, "db": None})
    if name.get("db") is None:
        name["db"] = {"path": str(db_path), "game_id": game_id}
        name["original"] = _read_game_name(db_path, game_id)
    current = _read_game_name(db_path, game_id)
    if current == SHORTCUT_TITLE:
        return "unchanged"
    if name.get("managed") and current not in (None, "") and current != name["managed"]:
        # The user renamed it after OVLS: keep their name.
        return "skipped:user_modified"
    if _set_game_name(db_path, game_id, SHORTCUT_TITLE):
        name["managed"] = SHORTCUT_TITLE
        return "updated"
    return "failed"


def _sync_media(entry, kind, game):
    """Install one managed media kind (banner/cover) and its DB flag."""
    spec = MEDIA_KINDS[kind]
    candidates = _media_candidates(game, kind)
    source = _media_source(kind)
    status = "not_applicable"
    flag_status = "not_applicable"
    if not candidates or source is None:
        return status, flag_status

    managed_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    media = entry.setdefault(kind, {"path": None, "backups": [], "managed_sha": None, "db": None})
    primary = candidates[0]  # Lutris priority order: .jpg first
    current_sha = _sha256(primary)
    if current_sha == managed_sha:
        status = "unchanged"
        media["path"] = str(primary)
        media["managed_sha"] = managed_sha
    elif media.get("managed_sha") and primary.is_file() and current_sha != media["managed_sha"]:
        # The user replaced the OVLS media after integration: keep it.
        status = "skipped:user_modified"
    else:
        backups = list(media.get("backups") or [])
        backed_suffixes = {Path(item).suffix for item in backups}
        for candidate in candidates:
            if not candidate.is_file() or _sha256(candidate) == managed_sha:
                continue
            if candidate.suffix in backed_suffixes:
                continue
            backup = _media_backup_dir() / (
                hashlib.sha1(str(candidate).encode()).hexdigest()[:16] + candidate.suffix
            )
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, backup)
            backups.append(str(backup))
            backed_suffixes.add(candidate.suffix)
        media["backups"] = backups
        _write_atomic(primary, source.read_bytes())
        # Remove lower-priority OVLS leftovers: one managed file per kind.
        for candidate in candidates[1:]:
            if candidate.is_file() and _sha256(candidate) == managed_sha:
                try:
                    candidate.unlink()
                except OSError:
                    pass
        media["path"] = str(primary)
        media["managed_sha"] = managed_sha
        status = "installed"

    db_path = game.get("db_path")
    game_id = game.get("id")
    if media.get("db") is None and db_path and game_id is not None:
        media["db"] = {
            "path": str(db_path),
            "game_id": game_id,
            "column": spec["flag"],
            "original": _read_flag(db_path, game_id, spec["flag"]),
        }
    db = media.get("db") or {}
    if db.get("path") and db.get("game_id") is not None:
        column = db.get("column") or spec["flag"]
        if _read_flag(db["path"], db["game_id"], column) == 1:
            flag_status = "unchanged"
        elif _set_flag(db["path"], db["game_id"], column, 1):
            flag_status = "set"
        else:
            flag_status = "failed"
    return status, flag_status


def integrate(prefix=None, install_dir=None):
    """Synchronize the Lutris entry of the Vortex prefix (managed values only)."""
    target = _resolved(prefix) if prefix else None
    games = [game for game in _vortex_games(install_dir) if _game_matches(game, target)]
    if not games:
        return {"status": "not_applicable", "reason": "no_lutris_vortex_game", "games": []}
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "games": []}

    source = icon_source()
    managed_icon_sha = hashlib.sha256(source.read_bytes()).hexdigest() if source.is_file() else None
    results = []
    for game in games:
        config_path = _config_path(game)
        if config_path is None or not config_path.is_file():
            results.append({"config": str(config_path), "status": "skipped", "reason": "config_missing"})
            continue
        key = str(config_path)
        entry = baseline["entries"].get(key)
        if entry is None:
            current_exe = lutris._read_game_config(config_path).get("exe")
            entry = {
                "config_path": key,
                "prefix": game.get("prefix"),
                "wine_prefix": game.get("wine_prefix"),
                "slug": game.get("slug"),
                "title": game.get("title"),
                "original_exe": {"present": bool(current_exe), "value": current_exe},
                "managed_exe": None,
                "icon": {"path": None, "backup": None, "managed_sha": None},
            }

        expected = str(Path(game["wine_prefix"]) / VORTEX_EXE_REL)
        current_exe = lutris._read_game_config(config_path).get("exe")
        if current_exe == expected:
            exe_status = "unchanged"
        elif not Path(expected).is_file():
            exe_status = "skipped:vortex_exe_missing"
        elif current_exe and Path(current_exe).is_file() and not _looks_like_setup(current_exe):
            # The user chose another working executable: never overwrite it.
            exe_status = "skipped:user_exe_kept"
        elif lutris.set_yaml_field(config_path, "game", "exe", expected):
            entry["managed_exe"] = expected
            exe_status = "updated"
        else:
            current_after = lutris._read_game_config(config_path).get("exe")
            exe_status = "unchanged" if current_after == expected else "failed"

        icon_status = "not_applicable"
        icon_target = icon_path(game)
        if icon_target is not None and managed_icon_sha is not None:
            icon = entry.setdefault("icon", {"path": None, "backup": None, "managed_sha": None})
            current_icon_sha = _sha256(icon_target)
            if current_icon_sha == managed_icon_sha:
                icon_status = "unchanged"
                icon["path"] = str(icon_target)
                icon["managed_sha"] = managed_icon_sha
            elif icon.get("managed_sha") and icon_target.is_file() and current_icon_sha != icon["managed_sha"]:
                icon_status = "skipped:user_modified"
            else:
                if icon_target.is_file() and not icon.get("backup"):
                    backup = _media_backup_dir() / (
                        hashlib.sha1(str(icon_target).encode()).hexdigest()[:16] + ".png"
                    )
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(icon_target, backup)
                    icon["backup"] = str(backup)
                _write_atomic(icon_target, source.read_bytes())
                icon["path"] = str(icon_target)
                icon["managed_sha"] = managed_icon_sha
                icon_status = "installed"

        banner_status, banner_flag = _sync_media(entry, "banner", game)
        cover_status, cover_flag = _sync_media(entry, "cover", game)
        name_status = _sync_name(entry, game)

        baseline["entries"][key] = entry
        field_statuses = (
            exe_status, icon_status, banner_status, banner_flag,
            cover_status, cover_flag, name_status,
        )
        game_status = (
            "attention_required"
            if any(str(item).startswith("failed") for item in field_statuses)
            else "ok"
        )
        results.append(
            {
                "config": key,
                "status": game_status,
                "exe": exe_status,
                "icon": icon_status,
                "banner": banner_status,
                "banner_flag": banner_flag,
                "cover": cover_status,
                "cover_flag": cover_flag,
                "name": name_status,
            }
        )

    try:
        _save_baseline(baseline)
    except OSError as exc:
        return {"status": "attention_required", "reason": f"baseline_write_failed:{exc}", "games": results}
    overall = (
        "attention_required"
        if any(game.get("status") != "ok" for game in results)
        else "ok"
    )
    return {"status": overall, "games": results}


def status(prefix=None, install_dir=None):
    """Report the managed Lutris entry state for ``prefix`` (read-only)."""
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "entries": []}
    target = _resolved(prefix) if prefix else None
    entries = []
    for key, entry in sorted(baseline["entries"].items()):
        if not _entry_matches(entry, target):
            continue
        config_path = Path(key)
        current_exe = lutris._read_game_config(config_path).get("exe") if config_path.is_file() else None
        managed_exe = entry.get("managed_exe")
        if not managed_exe:
            exe_state = "ok"  # nothing managed: the user's executable is fine
        elif current_exe == managed_exe:
            exe_state = "ok"
        elif not current_exe:
            exe_state = "missing"
        else:
            exe_state = "user_modified"
        icon = entry.get("icon") or {}
        icon_state = "not_applicable"
        if icon.get("path") and icon.get("managed_sha"):
            icon_state = "ok" if _sha256(icon["path"]) == icon["managed_sha"] else "user_modified"
        media_state = {}
        for kind in MEDIA_KINDS:
            media = entry.get(kind) or {}
            if media.get("path") and media.get("managed_sha"):
                media_state[kind] = (
                    "ok" if _sha256(media["path"]) == media["managed_sha"] else "user_modified"
                )
            else:
                media_state[kind] = "not_applicable"
        name = entry.get("name") or {}
        if name.get("managed") and name.get("db"):
            name_state = (
                "ok"
                if _read_game_name(name["db"]["path"], name["db"]["game_id"]) == name["managed"]
                else "user_modified"
            )
        else:
            name_state = "not_applicable"
        entries.append(
            {
                "config": key,
                "title": entry.get("title"),
                "exe": exe_state,
                "icon": icon_state,
                "name": name_state,
                **media_state,
            }
        )
    if not entries:
        return {"status": "not_applicable", "reason": "no_entry", "entries": []}
    ok = all(
        entry["exe"] in ("ok", "missing")
        and entry["icon"] in ("ok", "not_applicable")
        and entry["banner"] in ("ok", "not_applicable")
        and entry["cover"] in ("ok", "not_applicable")
        and entry["name"] in ("ok", "not_applicable")
        for entry in entries
    )
    return {"status": "ok" if ok else "attention_required", "entries": entries}


def restore(prefix=None, install_dir=None):
    """Restore the original Lutris entry values for ``prefix``.

    Each managed field is restored only when its current value is still the
    OVLS-managed value captured in the baseline. User-modified fields are
    kept and reported in ``skipped``. A field that cannot be restored or
    verified keeps its baseline entry and makes the whole result
    ``attention_required``; backups are deleted only after a verified write.
    """
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "restored": [], "skipped": []}
    target = _resolved(prefix) if prefix else None
    restored = []
    skipped = []
    failures = []

    def fail(key, reason):
        skipped.append({"config": key, "reason": reason})
        failures.append({"config": key, "reason": reason})

    for key in sorted(baseline["entries"]):
        entry = baseline["entries"][key]
        if not _entry_matches(entry, target):
            continue
        entry_failed = False

        def record_failure(reason, _key=key):
            nonlocal entry_failed
            entry_failed = True
            fail(_key, reason)

        # --- exe (YAML field, independent) ---
        config_path = Path(key)
        managed_exe = entry.get("managed_exe")
        if managed_exe:
            if not config_path.is_file():
                record_failure("restore_failed_exe")
            else:
                current_exe = lutris._read_game_config(config_path).get("exe")
                if current_exe != managed_exe:
                    skipped.append({"config": key, "reason": "user_modified_exe"})
                else:
                    original = entry.get("original_exe") or {}
                    expected_exe = original.get("value") if original.get("present") else None
                    try:
                        wrote = lutris.set_yaml_field(
                            config_path, "game", "exe", expected_exe
                        )
                        readback_exe = lutris._read_game_config(config_path).get("exe")
                    except Exception:
                        wrote = False
                        readback_exe = None
                    if readback_exe != expected_exe or not (wrote or expected_exe == managed_exe):
                        record_failure("restore_failed_exe")

        # --- icon (file, independent) ---
        icon = entry.get("icon") or {}
        icon_target, icon_sha = icon.get("path"), icon.get("managed_sha")
        if icon_target and icon_sha:
            icon_backup = icon.get("backup")
            target_sha = _sha256(icon_target)
            if target_sha is None and not icon_backup:
                pass  # Managed icon already gone and no original to restore.
            elif target_sha is not None and target_sha != icon_sha:
                skipped.append({"config": key, "reason": "user_modified_icon"})
            elif icon_backup:
                backup_path = Path(icon_backup)
                if not backup_path.is_file():
                    record_failure("restore_failed_icon")
                else:
                    try:
                        backup_data = backup_path.read_bytes()
                        _write_atomic(icon_target, backup_data)
                        verified = _sha256(icon_target) == hashlib.sha256(backup_data).hexdigest()
                    except Exception:
                        verified = False
                    if not verified:
                        record_failure("restore_failed_icon")
                    else:
                        try:
                            backup_path.unlink()
                        except OSError:
                            record_failure("restore_failed_icon")
            else:
                try:
                    Path(icon_target).unlink()
                    removed = not Path(icon_target).exists()
                except OSError:
                    removed = False
                if not removed:
                    record_failure("restore_failed_icon")

        # --- media: file + DB flag are one coupled managed unit ---
        for kind in MEDIA_KINDS:
            media = entry.get(kind) or {}
            media_target, media_sha = media.get("path"), media.get("managed_sha")
            if not media_target or not media_sha:
                continue
            target_sha = _sha256(media_target)
            backups = list(media.get("backups") or [])
            file_state = None  # "user_modified" | "restored" | "failed"
            if target_sha is not None and target_sha != media_sha:
                skipped.append({"config": key, "reason": f"user_modified_{kind}"})
                file_state = "user_modified"
            elif target_sha is None and not backups:
                file_state = "restored"  # Already gone; nothing to restore.
            else:
                file_state = "restored"
                if any(not Path(backup).is_file() for backup in backups):
                    record_failure(f"restore_failed_{kind}")
                    file_state = "failed"
                if target_sha is not None and file_state != "failed":
                    try:
                        Path(media_target).unlink()
                        removed = not Path(media_target).exists()
                    except OSError:
                        removed = False
                    if not removed:
                        record_failure(f"restore_failed_{kind}")
                        file_state = "failed"
                if file_state != "failed":
                    for backup in backups:
                        backup_path = Path(backup)
                        restore_target = Path(media_target).with_suffix(backup_path.suffix)
                        try:
                            backup_data = backup_path.read_bytes()
                            _write_atomic(restore_target, backup_data)
                            verified = _sha256(restore_target) == hashlib.sha256(backup_data).hexdigest()
                        except Exception:
                            verified = False
                        if not verified:
                            record_failure(f"restore_failed_{kind}")
                            file_state = "failed"
                            break
                        try:
                            backup_path.unlink()
                        except OSError:
                            record_failure(f"restore_failed_{kind}")
                            file_state = "failed"
                            break
            if file_state == "failed":
                continue
            if file_state == "user_modified":
                # The user's media file stays; its flag describes that file,
                # so the flag is not reset either.
                continue
            db = media.get("db") or {}
            if db.get("path") and db.get("game_id") is not None:
                column = db.get("column") or MEDIA_KINDS[kind]["flag"]
                current_flag = _read_flag(db["path"], db["game_id"], column)
                original_flag = db.get("original")
                if current_flag is None or original_flag is None:
                    record_failure(f"restore_failed_{kind}_flag")
                elif current_flag != 1:
                    skipped.append({"config": key, "reason": f"user_modified_{kind}_flag"})
                else:
                    try:
                        original_value = int(original_flag)
                    except (TypeError, ValueError):
                        original_value = None
                    if original_value not in (0, 1):
                        record_failure(f"restore_failed_{kind}_flag")
                    elif not _set_flag(db["path"], db["game_id"], column, original_value):
                        record_failure(f"restore_failed_{kind}_flag")

        # --- visible name (DB field, independent) ---
        name = entry.get("name") or {}
        if name.get("managed") and name.get("db"):
            db_path = name["db"].get("path")
            game_id = name["db"].get("game_id")
            row_exists, current_name = _read_game_name_state(db_path, game_id)
            if not row_exists:
                record_failure("restore_failed_name")
            elif current_name != name["managed"]:
                skipped.append({"config": key, "reason": "user_modified_name"})
            elif name.get("original") is None:
                record_failure("restore_failed_name")
            elif not _set_game_name(db_path, game_id, name["original"]):
                record_failure("restore_failed_name")

        if not entry_failed:
            restored.append({"config": key})
            del baseline["entries"][key]

    baseline_error = None
    if baseline["entries"]:
        try:
            _save_baseline(baseline)
        except OSError as exc:
            baseline_error = f"baseline_write_failed:{exc}"
    else:
        try:
            baseline_path().unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            baseline_error = f"baseline_remove_failed:{exc}"

    if failures or baseline_error:
        reason = baseline_error or failures[0]["reason"]
        return {
            "status": "attention_required",
            "reason": reason,
            "restored": restored,
            "skipped": skipped,
        }
    return {"status": "ok", "restored": restored, "skipped": skipped}
