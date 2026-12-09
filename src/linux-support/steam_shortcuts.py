"""Non-fatal integration of OVLS into an existing Steam non-Steam shortcut.

Steam keeps non-Steam games in the binary VDF
``userdata/<user_id>/config/shortcuts.vdf``. This module reads that file with a
minimal stdlib parser, edits exactly one record belonging to the prefix chosen
during installation, and writes the file back atomically. All unknown fields,
their order, their value types and any trailing bytes are preserved byte for
byte; a roundtrip guard refuses to write a file that cannot be reproduced.

Steam must be closed before the file is changed. Waiting is bounded and errors
are returned to the caller instead of raised, so installation continues.

The same shortcut lookup also installs the bundled Steam Library artwork into
``userdata/<user_id>/config/grid`` for that user's appid. Only the four
AppID-prefixed artwork files are written, with a backup and an atomic replace;
all other games and Steam users are left alone.
"""

import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import desktop
import shortcuts
import steam

APP_DIR = Path("ovls")
LAUNCHER_NAME = "ovls-vortex"
SHORTCUT_NAME = "Vortex (OVLS)"
STEAM_WAIT_SECONDS = 300
STEAM_POLL_SECONDS = 2
BASELINE_NAME = "steam-baseline.json"
PENDING_NAME = "steam-pending.json"
_BACKUP_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}_\d{6}$")
ARTWORK_ASSETS = (
    ("library_grid_600x900.png", "p.png"),
    ("library_header_920x430.png", ".png"),
    ("library_hero_3840x1240.png", "_hero.png"),
    ("shortcut_icon_original_256x256.png", "_icon.png"),
)


def _cstring(data, pos):
    end = data.find(b"\0", pos)
    if end < 0:
        raise ValueError("unterminated VDF string")
    return data[pos:end], end + 1


def _chunk(data, pos, size):
    if pos + size > len(data):
        raise ValueError("truncated VDF value")
    return data[pos:pos + size], pos + size


def _read_map(data, pos):
    if pos >= len(data) or data[pos] != 0:
        raise ValueError("expected VDF map")
    pos += 1
    key, pos = _cstring(data, pos)
    entries = []
    while True:
        if pos >= len(data):
            raise ValueError("unterminated VDF map")
        kind = data[pos]
        if kind == 8:
            return (0, key, entries), pos + 1
        if kind == 0:
            child, pos = _read_map(data, pos)
            entries.append(child)
            continue
        pos += 1
        name, pos = _cstring(data, pos)
        if kind == 1:
            value, pos = _cstring(data, pos)
        elif kind in (2, 3):
            value, pos = _chunk(data, pos, 4)
        elif kind in (4, 7):
            value, pos = _chunk(data, pos, 8)
        elif kind == 6:
            value, pos = _chunk(data, pos, 1)
        elif kind == 5:
            end = data.find(b"\0\0", pos)
            if end < 0:
                raise ValueError("unterminated wide VDF string")
            value, pos = data[pos:end + 2], end + 2
        else:
            raise ValueError(f"unsupported VDF value type {kind}")
        entries.append((kind, name, value))


def _write_entry(entry):
    kind, name, value = entry
    if kind == 0:
        return _write_map(entry)
    payload = value + b"\0" if kind == 1 else value
    return bytes([kind]) + name + b"\0" + payload


def _write_map(node):
    _, name, entries = node
    body = b"".join(_write_entry(entry) for entry in entries)
    return b"\0" + name + b"\0" + body + b"\x08"


def parse(data):
    """Return (root, trailing_bytes); reject any lossy roundtrip."""
    root, pos = _read_map(data, 0)
    trailing = data[pos:]
    if _write_map(root) + trailing != data:
        raise ValueError("VDF roundtrip mismatch")
    return root, trailing


def _string_index(entries, name):
    for index, entry in enumerate(entries):
        if entry[0] == 1 and entry[1] == name:
            return index
    return None


def _string(entries, name):
    index = _string_index(entries, name)
    return entries[index][2] if index is not None else None


def _set_string(entries, name, value):
    data = value.encode("utf-8") if isinstance(value, str) else value
    index = _string_index(entries, name)
    if index is None:
        entries.append((1, name, data))
    else:
        entries[index] = (1, name, data)


def _remove_string(entries, name):
    index = _string_index(entries, name)
    if index is not None:
        entries.pop(index)


def _int_value(entries, name):
    for kind, key, value in entries:
        if kind in (2, 7) and key == name:
            return int.from_bytes(value, "little", signed=True)
    return None


def _u32(value):
    """Compare signed and unsigned representations of the same Steam appid."""
    if value is None:
        return None
    try:
        return int(value) & 0xFFFFFFFF
    except (TypeError, ValueError):
        return None


def appid_from_prefix(prefix):
    """Read the appid from ``.../Steam/steamapps/compatdata/<appid>/...``."""
    if not prefix:
        return None
    parts = Path(prefix).expanduser().resolve().parts
    appid = None
    for index, part in enumerate(parts):
        if part == "compatdata" and index + 1 < len(parts):
            appid = parts[index + 1]
            break
    return _u32(appid)


def desired_fields():
    launcher = shortcuts.bin_dir() / LAUNCHER_NAME
    return {
        b"AppName": SHORTCUT_NAME.encode("utf-8"),
        b"Exe": ('"' + str(launcher) + '"').encode("utf-8"),
        b"StartDir": (str(shortcuts.app_dir()) + os.sep).encode("utf-8"),
        b"icon": str(shortcuts._icon_target()).encode("utf-8"),
    }


def _match_appid_entries(root, appid):
    wanted = _u32(appid)
    if wanted is None:
        return []
    return [
        entry for entry in root[2]
        if entry[0] == 0 and _u32(_int_value(entry[2], b"appid")) == wanted
    ]


def _match_appid(root, appid):
    matches = _match_appid_entries(root, appid)
    return matches[0] if len(matches) == 1 else None


def _match_installer(root):
    matches = [
        entry for entry in root[2]
        if entry[0] == 0 and b"vortex-setup" in (_string(entry[2], b"Exe") or b"").lower()
    ]
    if len(matches) != 1:
        return None
    return matches[0]


def _shortcut_files():
    root = steam.find_steam_root()
    if not root:
        return []
    userdata = Path(root) / "userdata"
    try:
        users = sorted(user for user in userdata.iterdir() if user.is_dir())
    except OSError:
        return []
    files = []
    for user in users:
        path = user / "config" / "shortcuts.vdf"
        if path.is_file() and not path.is_symlink():
            files.append(path)
    return files


def _find_target(files, appid, allow_installer=False):
    """Return the unique matching (path, data, root, trailing, entry)."""
    appid_matches = []
    installer_matches = []
    for path in files:
        data = path.read_bytes()
        root, trailing = parse(data)
        found = _match_appid_entries(root, appid)
        if len(found) > 1:
            return None
        if len(found) == 1:
            appid_matches.append((path, data, root, trailing, found[0]))
        if allow_installer:
            candidate = _match_installer(root)
            if candidate is not None:
                installer_matches.append((path, data, root, trailing, candidate))
    if len(appid_matches) == 1:
        return appid_matches[0]
    if appid_matches:
        return None
    if allow_installer and len(installer_matches) == 1:
        return installer_matches[0]
    return None


def _find_unique_target(files, candidates, allow_installer=False):
    """Return a target only when all supplied appids resolve to one shortcut."""
    matched = []
    for candidate in dict.fromkeys(value for value in candidates if value is not None):
        found = _find_target(files, candidate)
        if found is not None:
            matched.append(found)
    if len(matched) == 1:
        return matched[0]
    if matched:
        return None
    if allow_installer:
        return _find_target(files, None, allow_installer=True)
    return None


def _steam_running():
    try:
        result = subprocess.run(
            ["pgrep", "-x", "steam"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0


def _sleep(seconds):
    time.sleep(seconds)


def _clock():
    return time.monotonic()


def _wait_for_steam(timeout=STEAM_WAIT_SECONDS):
    """Wait for Steam; ``timeout=None`` means wait as long as it takes."""
    if not _steam_running():
        return True
    deadline = None if timeout is None else _clock() + timeout
    while _steam_running():
        if deadline is not None:
            remaining = deadline - _clock()
            if remaining <= 0:
                return False
            _sleep(min(STEAM_POLL_SECONDS, remaining))
        else:
            _sleep(STEAM_POLL_SECONDS)
    return True


def cleanup_orphaned_temps():
    """Remove OVLS atomic-write leftovers in the Steam profiles we manage."""
    removed = []
    for shortcut in _shortcut_files():
        directories = [shortcut.parent, shortcut.parent.parent / "config" / "grid"]
        for directory in directories:
            if not directory.is_dir():
                continue
            for prefix in (".ovls-shortcuts-", ".ovls-artwork-"):
                for path in directory.glob(prefix + "*"):
                    if path.is_file() and not path.is_symlink():
                        try:
                            path.unlink()
                            removed.append(str(path))
                        except OSError:
                            pass
    return removed


def wait_until_closed(timeout=STEAM_WAIT_SECONDS):
    """Preflight for install/update: True when Steam is closed, False on timeout.

    The caller must cancel the whole operation when this returns False; no
    component is changed here and Steam is never killed or restarted.
    """
    return _wait_for_steam(timeout)


def _backup_dir():
    return desktop.data_home() / APP_DIR / "backups"


def baseline_path():
    return _backup_dir() / BASELINE_NAME


def pending_path():
    return _backup_dir() / PENDING_NAME


def _encode(data):
    return base64.b64encode(data).decode("ascii") if data is not None else None


def _decode(value):
    if value is None:
        return None
    return base64.b64decode(value.encode("ascii"))


def _read_json(path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _write_json(path, payload):
    data = (json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(path, data)


def _user_id(path):
    return Path(path).parent.parent.name


def _baseline_key(user, appid, prefix):
    return f"{user}:{_u32(appid)}:{Path(prefix).expanduser().resolve()}"


def _is_integrated(entry):
    """True when the record already carries OVLS integration from an older run.

    A legacy installation may use older launcher paths, so any OVLS marker is
    enough to refuse to invent a baseline from already-modified values.
    """
    fields = entry[2]
    name = _string(fields, b"AppName")
    exe = _string(fields, b"Exe") or b""
    return name == SHORTCUT_NAME.encode() or LAUNCHER_NAME.encode() in exe


def _field_state(entries):
    state = {}
    for name in desired_fields():
        index = _string_index(entries, name)
        state[name.decode()] = {
            "present": index is not None,
            "value": _encode(entries[index][2]) if index is not None else None,
        }
    return state


def capture_baseline(prefix, path, entry):
    """Record the original four fields and the four artwork states once."""
    path = Path(path)
    if _is_integrated(entry):
        return {"status": "legacy", "reason": "already_integrated"}
    target = baseline_path()
    if target.exists():
        baseline = _read_json(target)
        if baseline is None or not isinstance(baseline.get("entries"), dict):
            return {"status": "attention_required", "reason": "invalid_baseline"}
    else:
        baseline = {"version": 1, "entries": {}}
    appid = _int_value(entry[2], b"appid")
    key = _baseline_key(_user_id(path), appid, prefix)
    if key in baseline["entries"]:
        return {"status": "exists", "key": key}
    grid, pairs = _artwork_targets(path, appid)
    artwork = {}
    for source, artwork_path in pairs:
        data = artwork_path.read_bytes() if artwork_path.is_file() else None
        ovls_data = (
            source.read_bytes() if source.is_file() and not source.is_symlink() else None
        )
        artwork[artwork_path.name] = {
            "source": source.name,
            "ovls_sha256": hashlib.sha256(ovls_data).hexdigest() if ovls_data else None,
            "existed": data is not None,
            "value": _encode(data),
        }
    baseline["entries"][key] = {
        "user": _user_id(path),
        "appid": appid,
        "prefix": str(Path(prefix).expanduser().resolve()),
        "shortcut": str(path),
        "grid": str(grid) if grid else None,
        "fields": _field_state(entry[2]),
        "artwork": artwork,
    }
    try:
        _write_json(target, baseline)
    except OSError as exc:
        return {"status": "attention_required", "reason": f"baseline_write_failed: {exc}"}
    return {"status": "created", "key": key}


def load_pending():
    return _read_json(pending_path())


def save_pending(reason, items):
    payload = {
        "reason": reason or "restore_failed",
        "items": list(items or []),
    }
    _write_json(pending_path(), payload)
    return payload


def clear_pending():
    try:
        pending_path().unlink()
    except FileNotFoundError:
        pass


def _backup_root(stamp):
    stamp = stamp or datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")
    return desktop.data_home() / APP_DIR / "backups" / stamp / "steam"


def _backup(path, stamp):
    target_dir = _backup_root(stamp)
    target_dir.mkdir(parents=True, exist_ok=True)
    user = re.sub(r"[^A-Za-z0-9_.-]", "_", path.parent.parent.name)
    target = target_dir / f"{user}-shortcuts.vdf"
    shutil.copy2(path, target)
    return target


def _write_atomic(path, data, prefix=".ovls-shortcuts-"):
    try:
        mode = path.stat().st_mode & 0o7777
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
            os.unlink(temporary)


def _artwork_source_dir():
    return shortcuts.ovls_py().parent / "assets" / "steam-artwork"


def _artwork_targets(shortcut_path, appid):
    """Return (grid_dir, [(source, target), ...]) for the found shortcut."""
    appid_value = _u32(appid)
    if shortcut_path is None or appid_value is None:
        return None, []
    user_dir = Path(shortcut_path).parent.parent
    grid = user_dir / "config" / "grid"
    source_dir = _artwork_source_dir()
    pairs = []
    for name, suffix in ARTWORK_ASSETS:
        source = source_dir / name
        if source.is_file():
            pairs.append((source, grid / (str(appid_value) + suffix)))
    return grid, pairs


def _artwork_pending(pairs):
    pending = []
    for source, target in pairs:
        data = source.read_bytes()
        current = target.read_bytes() if target.is_file() else None
        if current != data:
            pending.append((source, target, data))
    return pending


def _artwork_result(grid, status="skipped", reason=None, files=None, backups=None):
    return {
        "status": status,
        "reason": reason,
        "path": str(grid) if grid else None,
        "files": list(files or []),
        "backups": list(backups or []),
    }


def _backup_artwork(path, stamp):
    target_dir = _backup_root(stamp)
    target_dir.mkdir(parents=True, exist_ok=True)
    user = re.sub(r"[^A-Za-z0-9_.-]", "_", path.parent.parent.parent.name)
    target = target_dir / f"{user}-{path.name}"
    shutil.copy2(path, target)
    return target


def _write_artwork(pending, stamp):
    result = _artwork_result(
        pending[0][1].parent, status="ok", files=[item[1].name for item in pending]
    )
    written, backups = [], []
    for source, target, data in pending:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_file():
                backups.append(str(_backup_artwork(target, stamp)))
            _write_atomic(target, data, prefix=".ovls-artwork-")
            written.append(target.name)
        except OSError as exc:
            result.update(status="attention_required", reason=f"artwork_write_failed: {exc}")
            break
    result["files"] = written
    result["backups"] = backups
    return result


def _apply(entry):
    changed = False
    for name, value in desired_fields().items():
        if _string(entry[2], name) != value:
            _set_string(entry[2], name, value)
            changed = True
    return changed


def _target_identity(prefix, saved_appid):
    """Find the unique shortcut belonging to ``prefix``; return (path, appid, user)."""
    if not prefix:
        return None
    candidates = list(dict.fromkeys(
        value
        for value in (appid_from_prefix(prefix), _u32(saved_appid))
        if value is not None
    ))
    if not candidates:
        return None
    try:
        files = _shortcut_files()
        matches = []
        for appid in candidates:
            for path in files:
                found = _match_appid_entries(parse(path.read_bytes())[0], appid)
                if len(found) > 1:
                    return None
                if len(found) == 1:
                    matches.append((path, appid))
    except (OSError, ValueError):
        return None
    if len(matches) != 1:
        return None
    path, appid = matches[0]
    return path, appid, _user_id(path)


def _select_baseline_entry(baseline, prefix, saved_appid):
    """Select a baseline only when user, appid and prefix all match exactly."""
    entries = baseline.get("entries") or {}
    if not entries:
        return None, None
    identity = _target_identity(prefix, saved_appid)
    if identity is None:
        return None, None
    _path, appid, user = identity
    wanted_prefix = Path(prefix).expanduser().resolve()
    hits = [
        (key, entry)
        for key, entry in entries.items()
        if entry.get("user") == user
        and _u32(entry.get("appid")) == appid
        and entry.get("prefix")
        and Path(entry["prefix"]).expanduser().resolve() == wanted_prefix
    ]
    if len(hits) != 1:
        return None, None
    return hits[0]


def _find_restore_target(entry):
    appid = _u32(entry.get("appid"))
    user = entry.get("user")
    if appid is None or not user:
        return None
    paths = list(_shortcut_files())
    stored = Path(entry["shortcut"]) if entry.get("shortcut") else None
    if stored is not None and stored.is_file() and not stored.is_symlink():
        if stored.resolve() not in {path.resolve() for path in paths}:
            paths.append(stored)
    matches = []
    for path in paths:
        try:
            root, trailing = parse(path.read_bytes())
        except (OSError, ValueError):
            continue
        found = _match_appid_entries(root, appid)
        if len(found) > 1:
            return None
        if len(found) == 1:
            matches.append((path, root, trailing, found[0]))
    if len(matches) != 1:
        return None
    path, root, trailing, found = matches[0]
    if _user_id(path) != user:
        return None
    return path, root, trailing, found


def _legacy_baseline(prefix, saved_appid):
    """Build a temporary baseline from the oldest pre-integration Steam backup."""
    identity = _target_identity(prefix, saved_appid)
    if identity is None:
        return None
    path, appid, user = identity
    safe_user = re.sub(r"[^A-Za-z0-9_.-]", "_", user)
    try:
        snapshots = sorted(
            directory
            for directory in _backup_dir().iterdir()
            if directory.is_dir()
            and not directory.is_symlink()
            and _BACKUP_STAMP_RE.match(directory.name)
        )
    except OSError:
        return None
    for snapshot in snapshots:
        backup = snapshot / "steam" / f"{safe_user}-shortcuts.vdf"
        if not backup.is_file() or backup.is_symlink():
            continue
        try:
            old_root, _trailing = parse(backup.read_bytes())
        except (OSError, ValueError):
            continue
        found = _match_appid_entries(old_root, appid)
        if len(found) != 1 or _is_integrated(found[0]):
            continue
        grid, pairs = _artwork_targets(path, appid)
        artwork = {}
        for source, artwork_path in pairs:
            original = snapshot / "steam" / f"{safe_user}-{artwork_path.name}"
            old_data = (
                original.read_bytes()
                if original.is_file() and not original.is_symlink()
                else None
            )
            ovls_data = (
                source.read_bytes() if source.is_file() and not source.is_symlink() else None
            )
            artwork[artwork_path.name] = {
                "source": source.name,
                "ovls_sha256": hashlib.sha256(ovls_data).hexdigest() if ovls_data else None,
                "existed": old_data is not None,
                "value": _encode(old_data),
            }
        key = _baseline_key(user, appid, prefix)
        return {
            "version": 1,
            "entries": {
                key: {
                    "user": user,
                    "appid": appid,
                    "prefix": str(Path(prefix).expanduser().resolve()),
                    "shortcut": str(path),
                    "grid": str(grid) if grid else None,
                    "fields": _field_state(found[0][2]),
                    "artwork": artwork,
                }
            },
        }
    return None


def _synthetic_baseline(prefix, saved_appid):
    """Build a plain-Vortex baseline when no captured baseline exists.

    Only for records byte-identical to untouched OVLS integration
    (``desired_fields``): the synthesized original is the plain Vortex
    shortcut (Vortex.exe inside the prefix). User-modified records stay
    unrestored through the normal restore flow, which compares current
    values against these synthesized originals, and artwork is only
    removed when its hash matches the OVLS bundle.
    """
    identity = _target_identity(prefix, saved_appid)
    if identity is None:
        return None
    path, appid, user = identity
    try:
        root, _trailing = parse(path.read_bytes())
    except (OSError, ValueError):
        return None
    entry = _match_appid(root, appid)
    if entry is None:
        return None
    for name, value in desired_fields().items():
        if _string(entry[2], name) != value:
            return None
    appid_raw = _int_value(entry[2], b"appid")
    grid, pairs = _artwork_targets(path, appid_raw)
    artwork = {}
    for source, artwork_path in pairs:
        ovls_data = (
            source.read_bytes() if source.is_file() and not source.is_symlink() else None
        )
        artwork[artwork_path.name] = {
            "source": source.name,
            "ovls_sha256": hashlib.sha256(ovls_data).hexdigest() if ovls_data else None,
            "existed": False,
            "value": None,
        }
    originals = {
        b"AppName": b"Vortex",
        b"Exe": b'"C:\\Program Files\\Vortex\\Vortex.exe"',
        b"StartDir": b"C:\\Program Files\\Vortex\\",
        b"icon": None,
    }
    fields = {
        name.decode(): {
            "present": originals.get(name) is not None,
            "value": _encode(originals.get(name)),
        }
        for name in desired_fields()
    }
    key = _baseline_key(user, appid_raw, prefix)
    return {
        "version": 1,
        "entries": {
            key: {
                "user": user,
                "appid": appid_raw,
                "prefix": str(Path(prefix).expanduser().resolve()),
                "shortcut": str(path),
                "grid": str(grid) if grid else None,
                "fields": fields,
                "artwork": artwork,
            }
        },
    }


def restore(
    prefix=None,
    saved_appid=None,
    timeout=STEAM_WAIT_SECONDS,
    wait=True,
    dry_run=False,
):
    """Restore only OVLS's own Steam changes from the immutable baseline."""
    result = {
        "status": "skipped",
        "reason": None,
        "baseline": None,
        "baseline_source": None,
        "restored": [],
        "unrestored": [],
    }
    baseline = _read_json(baseline_path())
    if baseline is None:
        baseline = _legacy_baseline(prefix, saved_appid)
        if baseline is None:
            baseline = _synthetic_baseline(prefix, saved_appid)
            if baseline is None:
                result["reason"] = "no_baseline"
                return result
            result["baseline_source"] = "synthetic"
        else:
            result["baseline_source"] = "backup"
    else:
        result["baseline_source"] = "file"
    key, entry = _select_baseline_entry(baseline, prefix, saved_appid)
    if entry is None:
        result["reason"] = "baseline_entry_not_found"
        return result
    result["baseline"] = key
    fields = list(desired_fields())
    artwork_names = list((entry.get("artwork") or {}).keys())
    if wait and not _wait_for_steam(timeout):
        result.update(status="attention_required", reason="steam_running")
        result["unrestored"] = [
            {"element": f"shortcut:{name.decode()}", "reason": "steam_running"}
            for name in fields
        ] + [
            {"element": f"artwork:{name}", "reason": "steam_running"}
            for name in artwork_names
        ]
        return result

    target = _find_restore_target(entry)
    if target is None:
        result.update(status="attention_required", reason="shortcut_not_found")
        result["unrestored"] = [{"element": "shortcuts.vdf", "reason": "shortcut_not_found"}]
        return result
    shortcut_path, root, trailing, target_entry = target
    fields = target_entry[2]
    wanted = desired_fields()
    pending_fields = []
    for name, ovls_value in wanted.items():
        label = f"shortcut:{name.decode()}"
        state = (entry.get("fields") or {}).get(name.decode())
        if not state:
            result["unrestored"].append({"element": label, "reason": "missing_baseline_field"})
            continue
        original = _decode(state.get("value")) if state.get("present") else None
        current = _string(fields, name)
        if current == original:
            continue
        if current != ovls_value:
            result["unrestored"].append({"element": label, "reason": "modified_since_ovls"})
            continue
        pending_fields.append((name, original, label))
        result["restored"].append(label)

    shortcut_conflict = any(
        item["element"].startswith("shortcut:") for item in result["unrestored"]
    )
    if shortcut_conflict:
        # Never write a partially restored record: keep every field untouched
        # until all four can be restored from the baseline.
        result["restored"] = [
            label for label in result["restored"] if not label.startswith("shortcut:")
        ]
        pending_fields = []
    if pending_fields and not dry_run:
        for name, original, label in pending_fields:
            if original is None:
                _remove_string(fields, name)
            else:
                _set_string(fields, name, original)
        try:
            updated = _write_map(root) + trailing
            reparsed, new_trailing = parse(updated)
            if new_trailing != trailing or reparsed != root:
                raise ValueError("modified VDF failed roundtrip")
            _write_atomic(shortcut_path, updated)
        except (OSError, ValueError) as exc:
            result["restored"] = [
                label for label in result["restored"] if not label.startswith("shortcut:")
            ]
            result["unrestored"].extend(
                {"element": label, "reason": f"write_failed: {exc}"}
                for _name, _original, label in pending_fields
            )

    grid = Path(entry["grid"]) if entry.get("grid") else shortcut_path.parent.parent / "config" / "grid"
    for name, state in (entry.get("artwork") or {}).items():
        label = f"artwork:{name}"
        artwork = grid / name
        if artwork.is_symlink():
            result["unrestored"].append({"element": label, "reason": "symlink"})
            continue
        current = artwork.read_bytes() if artwork.is_file() else None
        if current is None:
            continue
        recorded_hash = state.get("ovls_sha256")
        source_name = state.get("source") or name
        source = _artwork_source_dir() / source_name
        ovls_data = source.read_bytes() if source.is_file() and not source.is_symlink() else None
        if recorded_hash:
            is_ovls = hashlib.sha256(current).hexdigest() == recorded_hash
        elif ovls_data is None:
            result["unrestored"].append(
                {"element": label, "reason": "ovls_artwork_source_missing"}
            )
            continue
        else:
            is_ovls = current == ovls_data
        if not is_ovls:
            result["restored"].append(f"{label}:kept_user_version")
            continue
        original = _decode(state.get("value")) if state.get("existed") else None
        if dry_run:
            result["restored"].append(label)
            continue
        try:
            if original is None:
                artwork.unlink()
            else:
                _write_atomic(artwork, original, prefix=".ovls-artwork-")
        except OSError as exc:
            result["unrestored"].append({"element": label, "reason": f"write_failed: {exc}"})
        else:
            result["restored"].append(label)

    result["status"] = "attention_required" if result["unrestored"] else "ok"
    if result["unrestored"] and result["reason"] is None:
        result["reason"] = "partial_restore"
    if not dry_run and result["status"] == "ok" and result.get("baseline_source") == "file":
        # This prefix is fully restored: drop its entry so backups for other
        # prefixes survive the uninstall cleanup.
        _drop_baseline_entry(key)
    return result


def _drop_baseline_entry(key):
    target = baseline_path()
    baseline = _read_json(target)
    if not isinstance(baseline, dict) or not isinstance(baseline.get("entries"), dict):
        return
    if baseline["entries"].pop(key, None) is None:
        return
    try:
        if baseline["entries"]:
            _write_json(target, baseline)
        else:
            target.unlink()
    except OSError:
        pass


def integrate(prefix=None, saved_appid=None, stamp=None, dry_run=False, wait=True):
    """Edit the matching shortcut and install its artwork; never raise."""
    result = {
        "status": "skipped",
        "reason": None,
        "appid": None,
        "path": None,
        "backup": None,
        "changed": False,
        "baseline": None,
        "restore": None,
        "pending": False,
        "artwork": _artwork_result(None),
    }
    pending = load_pending()
    if pending is not None:
        retry = restore(
            prefix,
            saved_appid,
            timeout=STEAM_WAIT_SECONDS,
            wait=wait and not dry_run,
            dry_run=dry_run,
        )
        result["restore"] = retry
        if retry["status"] != "ok":
            if not dry_run:
                save_pending(
                    retry["reason"] or pending.get("reason"),
                    retry["unrestored"] or pending.get("items"),
                )
            result.update(status="attention_required", reason="restore_pending_failed")
            result["pending"] = True
            return result
        if not dry_run:
            clear_pending()
    files = _shortcut_files()
    if not files:
        result["reason"] = "no_shortcuts_file"
        result["artwork"]["reason"] = "no_shortcuts_file"
        return result
    candidates = [appid_from_prefix(prefix), _u32(saved_appid)]
    try:
        target = _find_unique_target(files, candidates, allow_installer=saved_appid is None)
    except (OSError, ValueError) as exc:
        result.update(status="attention_required", reason=f"parse_failed: {exc}")
        result["artwork"].update(reason=f"parse_failed: {exc}")
        return result
    if target is None:
        result["reason"] = "shortcut_not_found"
        result["artwork"]["reason"] = "shortcut_not_found"
        return result
    path, data, root, trailing, entry = target
    result["path"] = str(path)
    result["appid"] = _int_value(entry[2], b"appid")

    if not dry_run:
        baseline = capture_baseline(prefix, path, entry)
        result["baseline"] = baseline
        if baseline["status"] == "attention_required":
            result.update(status="attention_required", reason=baseline["reason"])
            result["artwork"]["reason"] = baseline["reason"]
            return result

    grid, pairs = _artwork_targets(path, result["appid"])
    pending = []
    if not pairs:
        reason = (
            "ambiguous_appid" if _u32(result["appid"]) is None else "artwork_not_available"
        )
        result["artwork"] = _artwork_result(grid, "skipped", reason)
    else:
        names = [item[1].name for item in pairs]
        try:
            pending = _artwork_pending(pairs)
        except OSError as exc:
            result["artwork"] = _artwork_result(
                grid, "attention_required", f"artwork_read_failed: {exc}"
            )
        else:
            if pending:
                result["artwork"] = _artwork_result(
                    grid, "would_update" if dry_run else "ok", files=names
                )
            else:
                result["artwork"] = _artwork_result(grid, "ok", files=names)

    changed = _apply(entry)
    result["changed"] = changed
    if not changed and not pending:
        result["status"] = "ok"
        return result
    if dry_run:
        result["status"] = "would_update"
        if pending:
            result["artwork"]["status"] = "would_update"
        return result
    if wait and not _wait_for_steam():
        if changed:
            result.update(status="skipped", reason="steam_running")
        else:
            result["status"] = "ok"
        if pending:
            result["artwork"].update(status="skipped", reason="steam_running", files=[])
        return result

    shortcut_ok = True
    if changed:
        try:
            updated = _write_map(root) + trailing
            reparsed, new_trailing = parse(updated)
            if new_trailing != trailing or reparsed != root:
                raise ValueError("modified VDF failed roundtrip")
            backup = _backup(path, stamp)
            _write_atomic(path, updated)
        except (OSError, ValueError) as exc:
            shortcut_ok = False
            result.update(status="attention_required", reason=f"write_failed: {exc}")
    if pending:
        result["artwork"] = _write_artwork(pending, stamp)
    if shortcut_ok:
        result["status"] = "ok"
        if changed:
            result["backup"] = str(backup)
    return result


def status(prefix=None, saved_appid=None):
    """Read-only check used by ``package.verify()``."""
    result = {
        "status": "skipped",
        "reason": None,
        "appid": None,
        "path": None,
        "artwork": _artwork_result(None),
    }
    files = _shortcut_files()
    if not files:
        result["reason"] = "no_shortcuts_file"
        result["artwork"]["reason"] = "no_shortcuts_file"
        return result
    candidates = [appid_from_prefix(prefix), _u32(saved_appid)]
    try:
        target = _find_unique_target(files, candidates, allow_installer=saved_appid is None)
    except (OSError, ValueError) as exc:
        result.update(status="attention_required", reason=f"parse_failed: {exc}")
        result["artwork"].update(reason=f"parse_failed: {exc}")
        return result
    if target is None:
        result["reason"] = "shortcut_not_found"
        result["artwork"]["reason"] = "shortcut_not_found"
        return result
    _, _, _, _, entry = target
    result["appid"] = _int_value(entry[2], b"appid")
    result["path"] = str(target[0])
    grid, pairs = _artwork_targets(target[0], result["appid"])
    if not pairs:
        reason = (
            "ambiguous_appid" if _u32(result["appid"]) is None else "artwork_not_available"
        )
        result["artwork"] = _artwork_result(grid, "skipped", reason)
    else:
        names = [item[1].name for item in pairs]
        try:
            pending = _artwork_pending(pairs)
        except OSError as exc:
            result["artwork"] = _artwork_result(
                grid, "attention_required", f"artwork_read_failed: {exc}"
            )
        else:
            if pending:
                result["artwork"] = _artwork_result(
                    grid, "skipped", "artwork_not_installed", files=names
                )
            else:
                result["artwork"] = _artwork_result(grid, "ok", files=names)
    wanted = desired_fields()
    if all(_string(entry[2], name) == value for name, value in wanted.items()):
        result["status"] = "ok"
    else:
        result.update(status="attention_required", reason="not_integrated")
    return result
