import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import bottles
import filesystem
import heroic
import heroic_discovery
import lutris
import steam
import tempfiles


EXTENSION_ID = "ovls-linux-support"
LEGACY_EXTENSION_ID = "ovls-json-ipc-v2"
EXTENSION_IDS = (EXTENSION_ID, LEGACY_EXTENSION_ID)
MANAGED_FILES = ("info.json", "index.js", "heroicDiscovery.js", "lutrisDiscovery.js", "bottlesDiscovery.js")
# Generated on install: describes the Windows view of the host mods directory so
# the extension can offer a same-drive staging folder. Removed with the rest.
HOST_FILE = "host.json"
# Generated on install: Heroic discovery snapshot applied by the Vortex
# Extension through its native discovery flow. Managed like host.json but
# not a staging blocker.
HEROIC_DISCOVERY_FILE = heroic_discovery.SNAPSHOT_FILENAME
# Generated on install: Lutris discovery snapshot applied by the Vortex
# Extension through its native discovery flow. Managed like the Heroic one.
LUTRIS_DISCOVERY_FILE = lutris.DISCOVERY_SNAPSHOT_FILENAME
# Generated on install: Bottles discovery snapshot applied by the Vortex
# Extension through its native discovery flow. Managed like the Lutris one.
BOTTLES_DISCOVERY_FILE = bottles.DISCOVERY_SNAPSHOT_FILENAME

# Vortex skips plugin directories whose name ends with ".installing" while it
# scans the plugin directory (renderer.js: /\.installing$/i.test(name)).
# Staging there keeps a leftover from an interrupted run invisible to Vortex.
STAGING_SUFFIX = ".installing"


def _existing_extension_dir(plugins_dir):
    """Return the usable Extension dir: new if present, else legacy, else new.

    A bare new directory without ``info.json`` (for example from an
    interrupted install) does not shadow a valid legacy installation for
    reads/refreshes; install will still target the new directory.
    """
    new = plugins_dir / EXTENSION_ID
    if new.is_symlink() or (new.exists() and not new.is_dir()):
        return new
    if new.is_dir() and (new / "info.json").is_file():
        return new
    legacy = plugins_dir / LEGACY_EXTENSION_ID
    if legacy.exists() or legacy.is_symlink():
        return legacy
    return new


def _migrate_legacy_extension_dir(plugins_dir):
    """Rename a legacy Extension directory to the new name when safe.

    Only a plain legacy directory is renamed, and only when the new
    directory does not already exist. On any failure the legacy directory
    is left untouched and the caller must not proceed as if migrated.
    """
    new = plugins_dir / EXTENSION_ID
    legacy = plugins_dir / LEGACY_EXTENSION_ID
    base = {"target": str(new), "legacy_target": str(legacy)}
    if not legacy.exists() and not legacy.is_symlink():
        return {"status": "absent", **base}
    if new.exists() or new.is_symlink():
        return {"status": "both_present", **base}
    if legacy.is_symlink() or not legacy.is_dir():
        return {
            "status": "unsafe",
            "reason": f"Legacy Extension path is not a plain directory: {legacy}",
            **base,
        }
    try:
        legacy.rename(new)
    except OSError as exc:
        return {"status": "error", "reason": str(exc), **base}
    return {"status": "migrated", **base}


def _cleanup_legacy_managed_files(plugins_dir):
    """Remove only OVLS-managed files from a legacy Extension directory."""
    legacy = plugins_dir / LEGACY_EXTENSION_ID
    base = {"target": str(plugins_dir / EXTENSION_ID), "legacy_target": str(legacy)}
    if not legacy.exists() and not legacy.is_symlink():
        return {"status": "absent", **base}
    if legacy.is_symlink() or not legacy.is_dir():
        return {
            "status": "unsafe",
            "reason": f"Legacy Extension path is not a plain directory: {legacy}",
            **base,
        }
    removed = []
    skipped = []
    for name in MANAGED_FILES + (HOST_FILE, HEROIC_DISCOVERY_FILE, LUTRIS_DISCOVERY_FILE, BOTTLES_DISCOVERY_FILE):
        package_file = legacy / name
        if package_file.is_symlink() or not package_file.exists():
            continue
        if not package_file.is_file():
            skipped.append(name)
            continue
        try:
            package_file.unlink()
        except OSError:
            skipped.append(name)
            continue
        removed.append(name)
    remaining = sorted(entry.name for entry in legacy.iterdir())
    directory_removed = False
    if not remaining and not skipped:
        try:
            legacy.rmdir()
            directory_removed = True
        except OSError:
            skipped.append(".")
    return {
        "status": "legacy_cleanup_partial" if skipped else "legacy_cleaned",
        "removed_files": removed,
        "skipped_files": skipped,
        "remaining_files": remaining,
        "legacy_dir_removed": directory_removed,
        **base,
    }


def _finish_extension_migration(plugins_dir, migration):
    """Complete a both-present migration after the new install succeeds."""
    if migration.get("status") != "both_present":
        return migration
    cleanup = _cleanup_legacy_managed_files(plugins_dir)
    finished = dict(migration)
    finished["removed_files"] = cleanup.get("removed_files", [])
    finished["skipped_files"] = cleanup.get("skipped_files", [])
    finished["remaining_files"] = cleanup.get("remaining_files", [])
    finished["legacy_dir_removed"] = cleanup.get("legacy_dir_removed", False)
    if cleanup["status"] == "legacy_cleaned":
        finished["status"] = "legacy_cleaned"
    elif cleanup["status"] == "legacy_cleanup_partial":
        finished["status"] = "legacy_cleanup_partial"
    elif cleanup["status"] == "unsafe":
        finished["status"] = "legacy_cleanup_failed"
        finished["reason"] = cleanup.get("reason", "")
    return finished


class HostMapRepairError(ValueError):
    """A damaged v2 volume map cannot be rebuilt without losing information."""


def _resolve_plugin_directory(prefix_path):
    prefix = Path(prefix_path).expanduser().resolve(strict=True)
    users_dir = filesystem.wine_root(prefix) / "drive_c" / "users"
    if not users_dir.is_dir():
        raise ValueError(f"Not a Proton prefix with pfx/drive_c/users: {prefix}")

    # Bottles/plain-Wine prefixes also carry a Public profile, which is
    # never the interactive user Vortex runs under.
    profiles = [
        entry for entry in users_dir.iterdir()
        if entry.is_dir() and not entry.is_symlink() and entry.name.casefold() != "public"
    ]
    profiles_with_vortex = [
        profile for profile in profiles
        if (profile / "AppData" / "Roaming" / "Vortex").is_dir()
    ]

    if len(profiles_with_vortex) == 1:
        profile = profiles_with_vortex[0]
    elif len(profiles_with_vortex) > 1:
        raise ValueError(f"Multiple Vortex user profiles found in prefix: {prefix}")
    else:
        steamuser = users_dir / "steamuser"
        # Bottles creates steamuser as a symlink to the real user profile
        # (e.g. users/deck); following it is the intended resolution.
        if steamuser.is_dir():
            profile = steamuser
        elif len(profiles) == 1:
            profile = profiles[0]
        else:
            raise ValueError(
                f"Cannot select a unique Windows user profile in prefix: {users_dir}"
            )

    vortex_dir = profile / "AppData" / "Roaming" / "Vortex"
    plugins_dir = vortex_dir / "plugins"
    resolved_plugins = plugins_dir.resolve(strict=False)
    if os.path.commonpath((str(prefix), str(resolved_plugins))) != str(prefix):
        raise ValueError(f"Vortex plugin directory escapes the selected prefix: {plugins_dir}")

    return vortex_dir, plugins_dir


# Public alias: the installer and verification code resolve the same paths.
resolve_plugin_directory = _resolve_plugin_directory


def _host_home():
    """Home directory of the desktop user, not whatever $HOME points at.

    Wrappers and sandboxes can redirect $HOME, while Vortex reaches the real
    home through the prefix ``z:`` drive. Prefer the passwd entry so both
    install and verify always describe the same directory.
    """
    try:
        import pwd

        pw_dir = pwd.getpwuid(os.getuid()).pw_dir
        if pw_dir:
            return Path(pw_dir)
    except (ImportError, KeyError, OSError):
        pass
    return Path.home()


def _z_root(prefix_path):
    """Host directory mapped to the prefix ``z:`` drive, or None."""
    return filesystem.wine_z_root(prefix_path)


def _wine_path(host_path, z_root):
    """Return the Windows view of ``host_path`` through ``z_root``, or None."""
    return filesystem.wine_path_from_host(host_path, z_root)


def _mount_point(path):
    """Real filesystem mount point containing ``path``, or None."""
    target = steam.findmnt_target(str(path))
    if not target:
        return None
    try:
        return Path(target).resolve(strict=False)
    except (OSError, RuntimeError):
        return None


def _host_path_from_wine(value, z_root):
    """Reverse a generated ``Z:\\...`` path to a host path, or None."""
    if not isinstance(value, str):
        return None
    normalized = value.strip().replace("/", "\\")
    if not normalized.lower().startswith("z:\\"):
        return None
    relative = normalized[3:].replace("\\", "/").lstrip("/")
    try:
        return (z_root / relative).resolve(strict=False) if relative else z_root.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None


def _path_under_host(path, anchor):
    """Directory-boundary check for host paths (no partial-name matches)."""
    try:
        path.relative_to(anchor)
        return True
    except ValueError:
        return False


def _is_bottles_prefix(prefix_path):
    """True for Bottles Vortex prefixes (classic or UMU)."""
    try:
        return bottles.vortex_prefix_info(prefix_path) is not None
    except Exception:
        return False


def _is_lutris_prefix(prefix_path):
    """True for Lutris Vortex prefixes (native or Flatpak)."""
    if not prefix_path:
        return False
    try:
        return lutris.vortex_prefix_info(prefix_path) is not None
    except Exception:
        return False


def _is_heroic_prefix(prefix_path):
    """True for Heroic Vortex prefixes (installed game or sideload entry)."""
    if not prefix_path:
        return False
    try:
        if heroic.vortex_prefix_info(prefix_path) is not None:
            return True
        info, _err = heroic.find_heroic_vortex_sideload_app(prefix_path)
        return info is not None
    except Exception:
        return False


def _library_vortexmods_prefix(prefix_path):
    """True when staging must live under the Steam library mount.

    Bottles, Lutris and Heroic (Flatpak) all run Vortex through
    UMU/pressure-vessel, which mounts each Steam library separately, so
    hardlinks only work when staging is under the game library's own mount.
    Steam prefixes keep the home/mount volumes. Precedence mirrors
    ``package._prefix_kind``: heroic first, then the Steam-shortcut check,
    then Bottles/Lutris.
    """
    if not prefix_path:
        return False
    if _is_heroic_prefix(prefix_path):
        return True
    try:
        import steam_shortcuts

        if steam_shortcuts.appid_from_prefix(prefix_path) is not None:
            return False
    except Exception:
        pass
    return _is_bottles_prefix(prefix_path) or _is_lutris_prefix(prefix_path)


def _existing_volumes(existing_host, z_root, library_vortexmods=False):
    """Return ``(valid_volumes, issue_count)`` from an installed host.json.

    A malformed entry is skipped instead of discarding the whole map, but the
    number of issues is returned so verify can report that the saved map was
    damaged. Structural damage is counted even without a ``z:`` mapping;
    path-level validation additionally needs ``z_root``. A v1 file without
    ``volumes`` is not an issue.
    """
    if not existing_host:
        return [], 0
    try:
        raw = existing_host.decode("utf-8") if isinstance(existing_host, bytes) else existing_host
        parsed = json.loads(raw)
    except (AttributeError, UnicodeError, TypeError, ValueError):
        return [], 1
    if not isinstance(parsed, dict):
        return [], 1
    if "volumes" not in parsed:
        return [], 0
    volumes = parsed.get("volumes")
    if not isinstance(volumes, list) or not volumes:
        return [], 1
    issues = sum(1 for volume in volumes if not isinstance(volume, dict))
    if z_root is None:
        return [], issues
    result = []
    for volume in volumes:
        if not isinstance(volume, dict):
            continue
        anchor_host = _host_path_from_wine(volume.get("anchor"), z_root)
        mods_host = _host_path_from_wine(volume.get("modsRoot"), z_root)
        expected_mods = None
        if anchor_host is not None:
            # Bottles/Lutris/Heroic library volumes anchor at the library
            # itself and stage into <library>/VortexMods; others into
            # <anchor>/Vortex Mods.
            mods_name = "VortexMods" if library_vortexmods else "Vortex Mods"
            try:
                expected_mods = (anchor_host / mods_name).resolve(strict=False)
            except (OSError, RuntimeError, ValueError):
                pass
        generated_anchor = _wine_path(anchor_host, z_root) if anchor_host is not None else None
        existing_anchor = volume.get("anchor")
        if (anchor_host is None or mods_host is None or expected_mods is None
                or mods_host != expected_mods
                or generated_anchor is None or not isinstance(existing_anchor, str)
                or generated_anchor.lower() != existing_anchor.strip().lower().replace("/", "\\")):
            issues += 1
            continue
        result.append((anchor_host, volume))
    return result, issues


def _host_map_issues(existing_host, prefix_path):
    """Number of damaged entries in an installed host.json volume map."""
    return _existing_volumes(
        existing_host, _z_root(prefix_path),
        library_vortexmods=_library_vortexmods_prefix(prefix_path),
    )[1]


def _had_volumes_map(existing_host):
    """True when the installed host.json already used the v2 volume map."""
    if not existing_host:
        return False
    try:
        raw = existing_host.decode("utf-8") if isinstance(existing_host, bytes) else existing_host
        parsed = json.loads(raw)
    except (AttributeError, UnicodeError, TypeError, ValueError):
        return False
    return isinstance(parsed, dict) and "volumes" in parsed


def _reuse_existing_volume(existing, library_path):
    """Most specific saved volume whose anchor contains ``library_path``."""
    matches = [entry for entry in existing if _path_under_host(library_path, entry[0])]
    if not matches:
        return None
    return max(matches, key=lambda entry: len(str(entry[0])))[1]


def _wine_mods_root(prefix_path, home=None, z_root=None):
    """Describe the host home mods directory as seen from inside the prefix."""
    home_dir = Path(home) if home is not None else _host_home()
    mods_root = (home_dir / "Vortex Mods").resolve(strict=False)
    if z_root is None:
        z_root = _z_root(prefix_path)
    if z_root is None:
        return None
    return _wine_path(mods_root, z_root)


def _steam_root_for_home(home):
    """Find the real Steam root under the same home used for modsRoot."""
    base = Path(home)
    for relative in (".local/share/Steam", ".steam/steam", ".steam/root"):
        candidate = base / relative
        if candidate.is_dir() and (candidate / "steamapps").is_dir():
            return candidate
    return None


def _host_volumes(prefix_path, home=None, steam_root=None, z_root=None, existing_host=None):
    """Deterministic staging volumes for registered Steam libraries.

    The anchor is the real filesystem mount point reported by ``findmnt``,
    never ``library_path.parent``. A library inside PASSWD-home shares the home
    anchor only when both are on the same filesystem. A library inside home but
    on another filesystem gets its own mount root. Unavailable libraries are
    reused only from a matching volume in the installed host.json; otherwise
    they are skipped instead of guessed.
    """
    home_dir = Path(home) if home is not None else _host_home()
    if z_root is None:
        z_root = _z_root(prefix_path)
    if z_root is None:
        return []
    root = Path(steam_root) if steam_root is not None else _steam_root_for_home(home_dir)
    if root is None:
        return []
    try:
        home_resolved = home_dir.resolve(strict=False)
    except (OSError, RuntimeError):
        return []
    home_mount = _mount_point(home_resolved)

    library_vortexmods = _library_vortexmods_prefix(prefix_path)
    existing, _issues = _existing_volumes(
        existing_host, z_root, library_vortexmods=library_vortexmods
    )
    volumes = []
    seen = set()
    for library in steam.read_library_folders(str(root), require_exists=False):
        try:
            library_path = Path(library).expanduser().resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            continue

        if library_vortexmods:
            # Bottles/Lutris/Heroic UMU/pressure-vessel mounts every Steam
            # library separately and the kernel refuses hardlinks across
            # mount entries, so staging must live under the same library
            # mount as the game. Saved volumes are not reused: an older
            # home-anchored entry would keep pointing staging at ~/Vortex Mods.
            if not library_path.is_dir():
                continue
            anchor = _wine_path(library_path, z_root)
            mods_root = _wine_path(library_path / "VortexMods", z_root)
            if anchor is None or mods_root is None or anchor in seen:
                continue
            seen.add(anchor)
            volumes.append({"anchor": anchor, "modsRoot": mods_root})
            continue

        if library_path.is_dir():
            library_mount = _mount_point(library_path)
            entry = _reuse_existing_volume(existing, library_path)
            if library_mount is not None and entry is not None:
                saved_anchor = _host_path_from_wine(entry.get("anchor"), z_root)
                if (saved_anchor is not None and saved_anchor != library_mount
                        and _path_under_host(saved_anchor, library_mount)):
                    library_mount = None
            if library_mount is None:
                anchor = entry.get("anchor") if entry is not None else None
                if isinstance(anchor, str) and anchor not in seen:
                    seen.add(anchor)
                    volumes.append(entry)
                continue
            if (home_mount is not None and _path_under_host(library_path, home_resolved)
                    and library_mount == home_mount):
                anchor_host = home_resolved
                mods_dir = home_resolved / "Vortex Mods"
            else:
                anchor_host = library_mount
                mods_dir = library_mount / "Vortex Mods"
            anchor = _wine_path(anchor_host, z_root)
            mods_root = _wine_path(mods_dir, z_root)
            if anchor is None or mods_root is None:
                continue
            entry = {"anchor": anchor, "modsRoot": mods_root}
        else:
            entry = _reuse_existing_volume(existing, library_path)
            anchor = entry.get("anchor") if entry is not None else None
            if not isinstance(anchor, str):
                continue

        if anchor in seen:
            continue
        seen.add(anchor)
        volumes.append(entry)

    volumes.sort(key=lambda entry: entry["anchor"])
    return volumes


def _host_payload(prefix_path, home=None, steam_root=None, existing_host=None, was_v2=False):
    """Deterministic host.json bytes shared by install and verify.

    v2 adds ``volumes``; without it the bytes are exactly the old v1 payload.
    ``existing_host`` preserves only still-registered but currently unavailable
    volumes so an unmounted SD card cannot create a false drift. A damaged v2
    map that cannot be rebuilt must never be silently downgraded to v1.
    """
    z_root = _z_root(prefix_path)
    mods_root = _wine_mods_root(prefix_path, home=home, z_root=z_root)
    if mods_root is None:
        return None
    payload = {"modsRoot": mods_root}
    volumes = _host_volumes(
        prefix_path, home=home, steam_root=steam_root, z_root=z_root,
        existing_host=existing_host,
    )
    if volumes:
        payload["volumes"] = volumes
    elif was_v2:
        # No Steam root means the map cannot be rebuilt, but a fully valid
        # installed v2 map must survive unchanged instead of being reported as
        # unrepairable or silently downgraded to v1.
        preserved, preserved_issues = _existing_volumes(
            existing_host, z_root,
            library_vortexmods=_library_vortexmods_prefix(prefix_path),
        )
        saved = None
        if preserved and preserved_issues == 0:
            try:
                raw = (existing_host.decode("utf-8") if isinstance(existing_host, bytes)
                       else existing_host)
                saved = json.loads(raw)
            except (AttributeError, UnicodeError, TypeError, ValueError):
                saved = None
        if (isinstance(saved, dict) and saved.get("modsRoot") == mods_root
                and saved.get("volumes") == [entry for _anchor, entry in preserved]):
            return (existing_host if isinstance(existing_host, bytes)
                    else (json.dumps(saved, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
        raise HostMapRepairError(
            "Cannot rebuild the installed host.json v2 volume map safely; "
            "the existing file was left unchanged"
        )
    return (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def _state_setting_text(values, key):
    raw = values.get(key) if isinstance(values, dict) else None
    if not isinstance(raw, bytes):
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, str) and value.strip() else None


def _host_from_wine_path(value, prefix_path, z_root):
    host = _host_path_from_wine(value, z_root)
    if host is not None:
        return host
    if not isinstance(value, str):
        return None
    normalized = value.strip().replace("/", "\\")
    if normalized.lower().startswith("c:\\"):
        relative = normalized[3:].replace("\\", "/").lstrip("/")
        try:
            return (filesystem.wine_root(prefix_path) / "drive_c" / relative).resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            return None
    return None


def ensure_staging_folders(prefix_path):
    """Create host-side staging folders for games pointed at a volume target.

    The Extension creates the folder from inside the Wine/Bottles
    sandbox view, which may not land on the host filesystem (observed
    with UMU/Bottles Flatpak launches: the folder never appeared in the
    host home). Creating it here, host-side, before Vortex starts makes
    the configured staging path real regardless of the sandbox view.
    Only games whose configured staging path already equals the
    expected volume target (``<volume modsRoot>/<gameId>``) are
    touched; the staging tag is written when the Vortex instance id is
    readable from state.v2. Best-effort: never raises.
    """
    created = []
    try:
        z_root = _z_root(prefix_path)
        if z_root is None:
            return {"status": "skipped", "reason": "no_z_mapping", "created": created}
        _vortex_dir, plugins_dir = resolve_plugin_directory(prefix_path)
        existing_host = _read_installed_host(plugins_dir)
        volumes = _host_volumes(
            prefix_path, existing_host=existing_host, z_root=z_root
        )
        volume_pairs = []
        for entry in volumes:
            anchor_host = _host_path_from_wine(entry.get("anchor"), z_root)
            mods_host = _host_path_from_wine(entry.get("modsRoot"), z_root)
            if anchor_host is not None and mods_host is not None:
                volume_pairs.append((anchor_host, mods_host))
        fallback_mods = None
        if not volume_pairs:
            mods_wine = _wine_mods_root(prefix_path, z_root=z_root)
            if mods_wine:
                fallback_mods = _host_path_from_wine(mods_wine, z_root)
        if not volume_pairs and fallback_mods is None:
            return {"status": "skipped", "reason": "no_volumes", "created": created}

        import state_v2

        values = state_v2.read_state(prefix_path)
        instance = _state_setting_text(values, b"app###instanceId")
        marker = b"settings###mods###installPath###"
        for key in list(values):
            if not isinstance(key, bytes) or not key.startswith(marker):
                continue
            try:
                game_id = key[len(marker):].decode("utf-8")
            except UnicodeDecodeError:
                continue
            if (
                not game_id
                or game_id in (".", "..")
                or any(char in game_id for char in ("\\", "/", ":", "\x00"))
            ):
                continue
            staging_wine = _state_setting_text(values, key)
            if not staging_wine:
                continue
            staging_host = _host_from_wine_path(staging_wine, prefix_path, z_root)
            if staging_host is None:
                continue
            if volume_pairs:
                game_wine = _state_setting_text(
                    values,
                    ("settings###gameMode###discovered###%s###path" % (game_id,)).encode("utf-8"),
                )
                game_host = (
                    _host_from_wine_path(game_wine, prefix_path, z_root) if game_wine else None
                )
                matches = [
                    pair for pair in volume_pairs
                    if game_host is not None and _path_under_host(game_host, pair[0])
                ]
                if not matches:
                    continue
                mods_host = max(matches, key=lambda pair: len(str(pair[0])))[1]
            else:
                mods_host = fallback_mods
            try:
                expected = (mods_host / game_id).resolve(strict=False)
            except (OSError, RuntimeError, ValueError):
                continue
            if staging_host != expected or expected.is_dir():
                continue
            expected.mkdir(parents=True, exist_ok=True)
            created.append(str(expected))
            if instance:
                tag = expected / "__vortex_staging_folder"
                if not tag.is_symlink() and not tag.exists():
                    tag.write_text(
                        json.dumps(
                            {"instance": instance, "game": game_id},
                            separators=(",", ":"),
                        ),
                        encoding="utf-8",
                    )
    except Exception as exc:
        return {"status": "error", "reason": str(exc), "created": created}
    return {"status": "ok", "created": created}


def _read_installed_file(target, name):
    """Bytes of an installed managed file, if it is a regular file."""
    path = Path(target) / name
    try:
        if path.is_symlink() or not path.is_file():
            return None
        return path.read_bytes()
    except OSError:
        return None


def _read_installed_host(target):
    """Bytes of an already installed host.json, if it is a regular file."""
    return _read_installed_file(target, HOST_FILE)


def _snapshot_payload(snapshot, existing_heroic):
    """Deterministic snapshot bytes for ``snapshot``, reusing an unchanged payload."""
    if existing_heroic:
        try:
            old = json.loads(
                existing_heroic.decode("utf-8")
                if isinstance(existing_heroic, bytes)
                else existing_heroic
            )
        except Exception:
            old = None
        if (
            isinstance(old, dict)
            and heroic_discovery.semantic_snapshot(old) == heroic_discovery.semantic_snapshot(snapshot)
        ):
            return existing_heroic if isinstance(existing_heroic, bytes) else heroic_discovery.snapshot_bytes(old)
    return heroic_discovery.snapshot_bytes(snapshot)


def _cleanup_context(snapshot):
    """Whether stale managed records may be removed for this snapshot.

    Cleanup is allowed only when Heroic is actually present and the snapshot
    did not fail globally: a missing or unreadable Heroic must never be read as
    "all games were uninstalled". Games that are still known to Heroic but were
    left out of the snapshot (conflict, incomplete data) are protected.
    """
    errors = snapshot.get("errors") or []
    if any(not error.get("heroic_id") for error in errors):
        return False, set()
    if heroic.store_read_errors():
        # An unreadable store file would silently look like "no games", so
        # never clean up on it.
        return False, set()
    protected = {
        str(error.get("heroic_id")) for error in errors if error.get("heroic_id")
    }
    return bool(heroic.find_all_heroic_configs()), protected


def _sync_managed_games(prefix_path, home, snapshot):
    """Managed Epic/GOG discovery sync shared by install and refresh paths."""
    cleanup, protected = _cleanup_context(snapshot)
    return heroic_discovery.sync_managed_games(
        prefix_path,
        home=home,
        games=snapshot.get("games") or [],
        cleanup=cleanup,
        protected_ids=protected,
    )


def _refresh_standalone_managed(
    prefix_path, load_module, read_status, read_games, run_sync, result_key, extra_keys=()
):
    """Shared Steam-environment gate + read/cleanup-gate skeleton.

    Standalone Epic/Minigalaxy belong to the Steam Vortex environment
    only: for a prefix classified heroic/lutris/bottles (or when
    classification fails for an explicit prefix) this is a no-op
    ``skipped`` result and discovery does not run. Cleanup is allowed
    only when the standalone source was actually found and read
    without errors (duplicate-record notices do not block), so a
    missing/unreadable source is never read as "every game removed".
    Best-effort: never raises for source absence/read failures.
    """
    skipped = {
        "status": "skipped",
        "reason": "steam_environment_only",
        result_key: [],
        "errors": [],
        "cleanup": None,
    }
    if not prefix_path:
        return dict(skipped)
    try:
        module = load_module()
    except Exception as exc:
        return {
            "status": "error",
            "reason": str(exc),
            result_key: [],
            "errors": [],
            "cleanup": None,
        }
    try:
        import package

        if package._prefix_kind(prefix_path) != "steam":
            return dict(skipped)
    except Exception:
        return dict(skipped)
    try:
        status = read_status(module)
        read_errors = list(status.get("errors") or [])
        # Same sink for the second read: its errors must gate cleanup too.
        games = read_games(module, read_errors)
        read_errors = list(dict.fromkeys(read_errors))
        # Duplicate-record notices are conservative skips, not read
        # failures: they must not block cleanup forever.
        blockers = [e for e in read_errors if "duplicate install" not in e]
        cleanup_allowed = bool(status.get("found")) and not blockers
        sync = run_sync(module, prefix_path, games, cleanup_allowed)
    except Exception as exc:
        return {
            "status": "error",
            "reason": str(exc),
            result_key: [],
            "errors": [],
            "cleanup": None,
        }
    result = {
        "status": "written" if sync.get("written") else "unchanged",
        result_key: sync.get(result_key) or [],
        "errors": read_errors + list(sync.get("errors") or []),
        "cleanup": sync.get("cleanup"),
        "found": status.get("found"),
        "game_count": len(games),
    }
    for key in extra_keys:
        result[key] = sync.get(key)
    return result


def refresh_epic_managed_games(prefix_path, home=None):
    """Sync standalone Epic managed manifests for a Steam Vortex prefix.

    Standalone Epic belongs to the Steam environment only: for a
    prefix classified heroic/lutris/bottles (or when classification
    fails for an explicit prefix) this is a no-op ``skipped`` result
    and discovery does not run. Cleanup is allowed only when the
    standalone source was actually found and read without errors, so
    a missing/unreadable EGL is never read as "every game removed".
    Best-effort: never raises for Epic absence/read failures.
    """

    def _load():
        import epic

        return epic

    return _refresh_standalone_managed(
        prefix_path,
        _load,
        lambda module: module.epic_status(),
        lambda module, errors: module.list_epic_games(errors=errors),
        lambda module, prefix, games, cleanup_allowed: module.sync_standalone_epic_games(
            prefix, games=games, cleanup=cleanup_allowed
        ),
        "epic",
    )


def refresh_minigalaxy_managed_games(prefix_path, home=None):
    """Sync standalone Minigalaxy managed GOG entries for a Steam prefix.

    Standalone Minigalaxy belongs to the Steam environment only: for a
    prefix classified heroic/lutris/bottles (or when classification
    fails for an explicit prefix) this is a no-op ``skipped`` result
    and discovery does not run. Cleanup is allowed only when the
    standalone source was actually found and read without errors.
    Best-effort: never raises for Minigalaxy absence/read failures.
    """

    def _load():
        import minigalaxy

        return minigalaxy

    return _refresh_standalone_managed(
        prefix_path,
        _load,
        lambda module: module.minigalaxy_status(),
        lambda module, errors: module.list_all_minigalaxy_games(errors=errors),
        lambda module, prefix, games, cleanup_allowed: module.sync_minigalaxy_games(
            prefix, games=games, cleanup=cleanup_allowed
        ),
        "gog",
        extra_keys=("client",),
    )

def _heroic_snapshot_bytes(prefix_path, home=None, existing_heroic=None):
    """Deterministic bytes for the managed Heroic discovery snapshot."""
    snapshot = heroic_discovery.build_snapshot(prefix_path, home=home)
    try:
        _sync_managed_games(prefix_path, home, snapshot)
    except Exception:
        # Managed sync is best-effort: it must never block installing the
        # Extension or writing its snapshot. refresh_heroic_snapshot reports
        # sync failures through its own status instead.
        pass
    return _snapshot_payload(snapshot, existing_heroic)


def _lutris_snapshot_bytes(prefix_path, existing_lutris=None, snapshot=None):
    """Deterministic bytes for the managed Lutris discovery snapshot."""
    if snapshot is None:
        snapshot = lutris.build_discovery_snapshot(prefix_path)
    if existing_lutris:
        try:
            old = json.loads(
                existing_lutris.decode("utf-8")
                if isinstance(existing_lutris, bytes)
                else existing_lutris
            )
        except Exception:
            old = None
        if (
            isinstance(old, dict)
            and lutris.semantic_snapshot(old) == lutris.semantic_snapshot(snapshot)
        ):
            return existing_lutris if isinstance(existing_lutris, bytes) else lutris.snapshot_bytes(old)
    return lutris.snapshot_bytes(snapshot)


def _bottles_snapshot_bytes(prefix_path, existing_bottles=None, snapshot=None):
    """Deterministic bytes for the managed Bottles discovery snapshot."""
    if snapshot is None:
        snapshot = bottles.build_discovery_snapshot(prefix_path)
    if existing_bottles:
        try:
            old = json.loads(
                existing_bottles.decode("utf-8")
                if isinstance(existing_bottles, bytes)
                else existing_bottles
            )
        except Exception:
            old = None
        if (
            isinstance(old, dict)
            and bottles.semantic_snapshot(old) == bottles.semantic_snapshot(snapshot)
        ):
            return existing_bottles if isinstance(existing_bottles, bytes) else bottles.snapshot_bytes(old)
    return bottles.snapshot_bytes(snapshot)


def _read_source_package(
    source_path, prefix_path=None, home=None, steam_root=None, existing_host=None,
    existing_heroic=None, existing_lutris=None, existing_bottles=None,
):
    source = Path(source_path).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError(f"Extension source is not a directory: {source}")

    source_info = source / "info.json"
    source_index = source / "index.js"
    for package_file in (source_info, source_index):
        if package_file.is_symlink() or not package_file.is_file():
            raise ValueError(f"Required regular package file is missing: {package_file}")

    try:
        metadata = json.loads(source_info.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read Extension metadata: {exc}") from exc

    if not isinstance(metadata, dict) or metadata.get("id") != EXTENSION_ID:
        raise ValueError(f"Expected Extension id {EXTENSION_ID!r} in {source_info}")

    package_files = {name: (source / name).read_bytes() for name in MANAGED_FILES}
    if prefix_path is not None:
        host_bytes = _host_payload(
            prefix_path, home=home, steam_root=steam_root, existing_host=existing_host,
            was_v2=_had_volumes_map(existing_host),
        )
        if host_bytes is not None:
            package_files[HOST_FILE] = host_bytes
        # Always write a safe snapshot (possibly empty) when prefix context exists.
        package_files[HEROIC_DISCOVERY_FILE] = _heroic_snapshot_bytes(
            prefix_path, home=home, existing_heroic=existing_heroic
        )
        package_files[LUTRIS_DISCOVERY_FILE] = _lutris_snapshot_bytes(
            prefix_path, existing_lutris=existing_lutris
        )
        package_files[BOTTLES_DISCOVERY_FILE] = _bottles_snapshot_bytes(
            prefix_path, existing_bottles=existing_bottles
        )
    return source, package_files


def install_extension(source_path, prefix_path, backup_dir=None, home=None, steam_root=None):
    vortex_dir, plugins_dir = _resolve_plugin_directory(prefix_path)
    target = plugins_dir / EXTENSION_ID
    if target.is_symlink():
        raise ValueError(f"Refusing to install through a symlinked Extension directory: {target}")
    if target.exists() and not target.is_dir():
        raise ValueError(f"Extension target exists and is not a directory: {target}")

    existing_target = _existing_extension_dir(plugins_dir)
    existing_host = _read_installed_host(existing_target)
    existing_heroic = _read_installed_file(existing_target, HEROIC_DISCOVERY_FILE)
    existing_lutris = _read_installed_file(existing_target, LUTRIS_DISCOVERY_FILE)
    existing_bottles = _read_installed_file(existing_target, BOTTLES_DISCOVERY_FILE)
    try:
        source, source_bytes = _read_source_package(
            source_path, prefix_path, home=home, steam_root=steam_root,
            existing_host=existing_host, existing_heroic=existing_heroic,
            existing_lutris=existing_lutris, existing_bottles=existing_bottles,
        )
    except HostMapRepairError as exc:
        return {
            "status": "host_map_unrepairable",
            "extension_id": EXTENSION_ID,
            "target": str(target),
            "reason": str(exc),
            "host_map_issues": _host_map_issues(existing_host, prefix_path),
        }
    host_map_issues = _host_map_issues(existing_host, prefix_path)
    host_path = existing_target / HOST_FILE
    stale_host = (
        HOST_FILE not in source_bytes
        and (host_path.is_symlink() or host_path.exists())
    )

    if existing_target.is_dir() and stale_host:
        return {
            "status": "stale_host",
            "extension_id": EXTENSION_ID,
            "target": str(target),
            "stale_host": str(host_path),
            "files": list(source_bytes),
        }

    # A directory, FIFO or symlink at a managed name must be reported, never
    # replaced partially or silently skipped.
    if existing_target.is_dir() and (host_path.is_symlink() or (host_path.exists() and not host_path.is_file())):
        return {
            "status": "invalid_host_file",
            "extension_id": EXTENSION_ID,
            "target": str(target),
            "invalid_host_file": str(host_path),
        }
    heroic_path = existing_target / HEROIC_DISCOVERY_FILE
    if existing_target.is_dir() and (
        heroic_path.is_symlink() or (heroic_path.exists() and not heroic_path.is_file())
    ):
        return {
            "status": "invalid_managed_file",
            "extension_id": EXTENSION_ID,
            "target": str(target),
            "invalid_managed_file": str(heroic_path),
        }
    lutris_path = existing_target / LUTRIS_DISCOVERY_FILE
    if existing_target.is_dir() and (
        lutris_path.is_symlink() or (lutris_path.exists() and not lutris_path.is_file())
    ):
        return {
            "status": "invalid_managed_file",
            "extension_id": EXTENSION_ID,
            "target": str(target),
            "invalid_managed_file": str(lutris_path),
        }
    bottles_path = existing_target / BOTTLES_DISCOVERY_FILE
    if existing_target.is_dir() and (
        bottles_path.is_symlink() or (bottles_path.exists() and not bottles_path.is_file())
    ):
        return {
            "status": "invalid_managed_file",
            "extension_id": EXTENSION_ID,
            "target": str(target),
            "invalid_managed_file": str(bottles_path),
        }

    migration = _migrate_legacy_extension_dir(plugins_dir)
    if migration["status"] in ("unsafe", "error"):
        return {
            "status": "migration_failed",
            "extension_id": EXTENSION_ID,
            "target": str(target),
            "legacy_target": migration["legacy_target"],
            "reason": migration.get("reason", ""),
            "extension_migration": migration,
        }

    if target.is_dir() and all(
        (target / name).is_file()
        and not (target / name).is_symlink()
        and (target / name).read_bytes() == data
        for name, data in source_bytes.items()
    ):
        try:
            epic_managed = refresh_epic_managed_games(str(prefix_path), home=home)
        except Exception as exc:  # pragma: no cover - wrapper never raises
            epic_managed = {"status": "error", "reason": str(exc)}
        try:
            minigalaxy_managed = refresh_minigalaxy_managed_games(str(prefix_path), home=home)
        except Exception as exc:  # pragma: no cover - wrapper never raises
            minigalaxy_managed = {"status": "error", "reason": str(exc)}
        try:
            staging_folders = ensure_staging_folders(str(prefix_path))
        except Exception as exc:  # pragma: no cover - helper never raises
            staging_folders = {"status": "error", "reason": str(exc), "created": []}
        migration = _finish_extension_migration(plugins_dir, migration)
        return {
            "status": "unchanged",
            "extension_id": EXTENSION_ID,
            "target": str(target),
            "extension_migration": migration,
            "files": list(source_bytes),
            "host_map_issues": host_map_issues,
            "epic_managed": epic_managed,
            "minigalaxy_managed": minigalaxy_managed,
            "staging_folders": staging_folders,
        }

    backups = []
    if backup_dir is not None:
        backup_dir = Path(backup_dir)
        for name, data in source_bytes.items():
            existing = target / name
            if existing.is_symlink() or not existing.is_file():
                continue
            if existing.read_bytes() == data:
                continue
            backup_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(existing, backup_dir / name)
            backups.append(str(backup_dir / name))

    plugins_dir.mkdir(parents=True, exist_ok=True)
    for extension_id in EXTENSION_IDS:
        tempfiles.cleanup_orphaned_dirs(
            plugins_dir, f".{extension_id}-", STAGING_SUFFIX
        )
    staging_dir = Path(tempfile.mkdtemp(
        prefix=f".{EXTENSION_ID}-{os.getpid()}-",
        suffix=STAGING_SUFFIX,
        dir=str(plugins_dir),
    ))
    try:
        for name, data in source_bytes.items():
            (staging_dir / name).write_bytes(data)

        target.mkdir(parents=True, exist_ok=True)
        # Replace only the files owned by this Extension; leave all other
        # plugins and any additional files in this Extension directory intact.
        for name in source_bytes:
            os.replace(staging_dir / name, target / name)
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)

    try:
        epic_managed = refresh_epic_managed_games(str(prefix_path), home=home)
    except Exception as exc:  # pragma: no cover - wrapper never raises
        epic_managed = {"status": "error", "reason": str(exc)}
    try:
        minigalaxy_managed = refresh_minigalaxy_managed_games(str(prefix_path), home=home)
    except Exception as exc:  # pragma: no cover - wrapper never raises
        minigalaxy_managed = {"status": "error", "reason": str(exc)}
    try:
        staging_folders = ensure_staging_folders(str(prefix_path))
    except Exception as exc:  # pragma: no cover - helper never raises
        staging_folders = {"status": "error", "reason": str(exc), "created": []}
    migration = _finish_extension_migration(plugins_dir, migration)
    return {
        "status": "installed",
        "extension_id": EXTENSION_ID,
        "target": str(target),
        "extension_migration": migration,
        "files": list(source_bytes),
        "source": str(source),
        "backups": backups,
        "host_map_issues_repaired": host_map_issues,
        "epic_managed": epic_managed,
        "minigalaxy_managed": minigalaxy_managed,
        "staging_folders": staging_folders,
    }


def remove_extension(prefix_path):
    """Remove only the files owned by this Extension.

    Both the current and legacy Extension directories are handled so a
    pre-rename installation can be removed without first migrating it.
    The Extension directory itself is removed only when it holds nothing
    else, so files added by the user into a managed directory are never
    deleted. Every neighbouring plugin is left untouched.
    """
    _vortex_dir, plugins_dir = _resolve_plugin_directory(prefix_path)
    new_target = plugins_dir / EXTENSION_ID
    targets = []
    for extension_id in EXTENSION_IDS:
        target = plugins_dir / extension_id
        if target.is_symlink() or target.exists():
            targets.append(target)
    if not targets:
        return {
            "status": "not_installed",
            "extension_id": EXTENSION_ID,
            "target": str(new_target),
            "removed_files": [],
        }
    for target in targets:
        if target.is_symlink():
            raise ValueError(f"Refusing to remove through a symlinked Extension directory: {target}")
        if not target.is_dir():
            raise ValueError(f"Extension target exists and is not a directory: {target}")

    def remove_from(target):
        removed = []
        skipped = []
        for name in MANAGED_FILES + (HOST_FILE, HEROIC_DISCOVERY_FILE, LUTRIS_DISCOVERY_FILE, BOTTLES_DISCOVERY_FILE):
            package_file = target / name
            if package_file.is_symlink() or not package_file.exists():
                continue
            if not package_file.is_file():
                skipped.append(name)
                continue
            package_file.unlink()
            removed.append(name)
        remaining = sorted(entry.name for entry in target.iterdir())
        directory_removed = False
        if not remaining and not skipped:
            target.rmdir()
            directory_removed = True
        return removed, skipped, remaining, directory_removed

    results = [(target, *remove_from(target)) for target in targets]
    if len(results) == 1:
        target, removed, skipped, remaining, directory_removed = results[0]
        return {
            "status": "removed",
            "extension_id": target.name,
            "target": str(target),
            "removed_files": removed,
            "skipped_files": skipped,
            "directory_removed": directory_removed,
            "remaining_files": remaining,
        }

    return {
        "status": "removed",
        "extension_id": EXTENSION_ID,
        "target": str(new_target),
        "targets": [str(target) for target, _removed, _skipped, _remaining, _dir_removed in results],
        "removed_files": [
            f"{target.name}/{name}"
            for target, removed, _skipped, _remaining, _dir_removed in results
            for name in removed
        ],
        "skipped_files": [
            f"{target.name}/{name}"
            for target, _removed, skipped, _remaining, _dir_removed in results
            for name in skipped
        ],
        "directory_removed": all(result[4] for result in results),
        "remaining_files": [
            f"{target.name}/{name}"
            for target, _removed, _skipped, remaining, _dir_removed in results
            for name in remaining
        ],
    }


# Data written by the removed Stage 9 JSON IPC (OVLS 0.4.0) under Vortex's
# userData directory. Only these exact names are removed.
LEGACY_IPC_DIR = "OVLS_IPC_V2"
LEGACY_IPC_ENTRIES = (
    "sessions", "requests", "processing", "responses", "acks", "dedup",
    "processed", "quarantine", "client_state", "status.json", "processed_ids.json",
)
LEGACY_IPC_TEMP = re.compile(r"^(status|processed_ids)\.json\..+\.tmp$")


def remove_legacy_ipc_data(prefix_path, dry_run=False):
    """Delete the leftovers of the removed IPC channel from one prefix.

    Removes only the fixed names listed above and matching temp files in the
    OVLS_IPC_V2 directory. Foreign files are never touched; the directory
    itself is removed only when it becomes empty. Idempotent: an absent
    directory is reported as ``absent``.
    """
    try:
        vortex_dir, _plugins_dir = _resolve_plugin_directory(prefix_path)
    except (OSError, ValueError) as exc:
        return {"status": "unresolved", "reason": str(exc)}

    root = vortex_dir / LEGACY_IPC_DIR
    if not root.is_symlink() and not root.exists():
        return {"status": "absent", "target": str(root), "removed": []}
    if root.is_symlink() or not root.is_dir():
        return {
            "status": "skipped", "target": str(root),
            "reason": "not a real directory; left untouched",
        }

    try:
        names = sorted(entry.name for entry in root.iterdir())
    except OSError as exc:
        return {"status": "error", "target": str(root), "reason": str(exc), "removed": []}

    owned = [
        name for name in names
        if name in LEGACY_IPC_ENTRIES or LEGACY_IPC_TEMP.match(name)
    ]
    removed = []
    try:
        for name in owned:
            path = root / name
            if not dry_run:
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            removed.append(name)
        remaining = [name for name in names if name not in removed]
        directory_removed = False
        if not remaining and not dry_run:
            root.rmdir()
            directory_removed = True
    except OSError as exc:
        return {
            "status": "error", "target": str(root), "reason": str(exc),
            "removed": removed,
        }

    return {
        "status": "would_remove" if dry_run else ("removed" if removed or directory_removed else "absent"),
        "target": str(root),
        "removed": removed,
        "kept_foreign": remaining,
        "directory_removed": directory_removed if not dry_run else False,
    }


def is_installed(prefix_path):
    """Return True when this Extension is installed in the given prefix.

    Non-mutating: used by ``package.uninstall`` to refuse removing global
    OVLS components from a prefix that never had OVLS installed. A symlinked
    or non-directory target counts as not installed, mirroring
    ``remove_extension``.
    """
    try:
        _vortex_dir, plugins_dir = _resolve_plugin_directory(prefix_path)
    except (OSError, ValueError):
        return False
    for extension_id in EXTENSION_IDS:
        target = plugins_dir / extension_id
        if target.is_symlink() or not target.is_dir():
            continue
        if (target / "info.json").is_file():
            return True
    return False


def refresh_heroic_snapshot(prefix_path, home=None):
    """Best-effort refresh of the managed Heroic discovery snapshot.

    Writes ``heroic-discovery.json`` into the installed OVLS extension dir.
    Returns a status dict; never raises for missing Heroic/games/prefix mapping.
    """
    try:
        _vortex_dir, plugins_dir = _resolve_plugin_directory(prefix_path)
    except (OSError, ValueError) as exc:
        return {"status": "unresolved", "reason": str(exc)}
    target = _existing_extension_dir(plugins_dir)
    if target.is_symlink() or not target.is_dir():
        return {"status": "not_installed", "target": str(target)}
    snapshot_path = target / HEROIC_DISCOVERY_FILE
    if snapshot_path.is_symlink() or (snapshot_path.exists() and not snapshot_path.is_file()):
        return {
            "status": "invalid_managed_file",
            "target": str(snapshot_path),
        }
    existing = _read_installed_file(target, HEROIC_DISCOVERY_FILE)
    try:
        snapshot = heroic_discovery.build_snapshot(prefix_path, home=home)
        sync = _sync_managed_games(prefix_path, home, snapshot)
        payload = _snapshot_payload(snapshot, existing)
    except Exception as exc:
        return {"status": "error", "reason": str(exc), "target": str(snapshot_path)}
    if existing == payload:
        return {"status": "unchanged", "target": str(snapshot_path), "sync": sync}
    try:
        target.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{HEROIC_DISCOVERY_FILE}.", suffix=".tmp", dir=str(target)
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, snapshot_path)
        finally:
            try:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except OSError:
                pass
    except OSError as exc:
        return {"status": "error", "reason": str(exc), "target": str(snapshot_path)}
    return {"status": "written", "target": str(snapshot_path), "sync": sync}


def refresh_lutris_snapshot(prefix_path, install_dir=None):
    """Best-effort refresh of the managed Lutris discovery snapshot.

    Writes ``lutris-discovery.json`` into the installed OVLS extension dir.
    Returns a status dict; never raises for missing Lutris/games/prefix mapping.
    """
    try:
        _vortex_dir, plugins_dir = _resolve_plugin_directory(prefix_path)
    except (OSError, ValueError) as exc:
        return {"status": "unresolved", "reason": str(exc)}
    target = _existing_extension_dir(plugins_dir)
    if target.is_symlink() or not target.is_dir():
        return {"status": "not_installed", "target": str(target)}
    snapshot_path = target / LUTRIS_DISCOVERY_FILE
    if snapshot_path.is_symlink() or (snapshot_path.exists() and not snapshot_path.is_file()):
        return {"status": "invalid_managed_file", "target": str(snapshot_path)}
    existing = _read_installed_file(target, LUTRIS_DISCOVERY_FILE)
    try:
        snapshot = lutris.build_discovery_snapshot(prefix_path, install_dir=install_dir)
        payload = _lutris_snapshot_bytes(prefix_path, existing_lutris=existing, snapshot=snapshot)
    except Exception as exc:
        return {"status": "error", "reason": str(exc), "target": str(snapshot_path)}
    if existing == payload:
        return {
            "status": "unchanged",
            "target": str(snapshot_path),
            "game_count": len(snapshot.get("games") or []),
        }
    try:
        target.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{LUTRIS_DISCOVERY_FILE}.", suffix=".tmp", dir=str(target)
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, snapshot_path)
        finally:
            try:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except OSError:
                pass
    except OSError as exc:
        return {"status": "error", "reason": str(exc), "target": str(snapshot_path)}
    return {
        "status": "written",
        "target": str(snapshot_path),
        "game_count": len(snapshot.get("games") or []),
    }


def refresh_bottles_snapshot(prefix_path, base_dir=None):
    """Best-effort refresh of the managed Bottles discovery snapshot.

    Writes ``bottles-discovery.json`` into the installed OVLS extension dir.
    Returns a status dict; never raises for missing Bottles/games/prefix mapping.
    """
    try:
        _vortex_dir, plugins_dir = _resolve_plugin_directory(prefix_path)
    except (OSError, ValueError) as exc:
        return {"status": "unresolved", "reason": str(exc)}
    target = _existing_extension_dir(plugins_dir)
    if target.is_symlink() or not target.is_dir():
        return {"status": "not_installed", "target": str(target)}
    snapshot_path = target / BOTTLES_DISCOVERY_FILE
    if snapshot_path.is_symlink() or (snapshot_path.exists() and not snapshot_path.is_file()):
        return {"status": "invalid_managed_file", "target": str(snapshot_path)}
    existing = _read_installed_file(target, BOTTLES_DISCOVERY_FILE)
    try:
        snapshot = bottles.build_discovery_snapshot(prefix_path, base_dir=base_dir)
        payload = _bottles_snapshot_bytes(prefix_path, existing_bottles=existing, snapshot=snapshot)
    except Exception as exc:
        return {"status": "error", "reason": str(exc), "target": str(snapshot_path)}
    if existing == payload:
        return {
            "status": "unchanged",
            "target": str(snapshot_path),
            "game_count": len(snapshot.get("games") or []),
        }
    try:
        target.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{BOTTLES_DISCOVERY_FILE}.", suffix=".tmp", dir=str(target)
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, snapshot_path)
        finally:
            try:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except OSError:
                pass
    except OSError as exc:
        return {"status": "error", "reason": str(exc), "target": str(snapshot_path)}
    return {
        "status": "written",
        "target": str(snapshot_path),
        "game_count": len(snapshot.get("games") or []),
    }
