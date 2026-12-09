"""Build a versioned Heroic discovery snapshot and manage OVLS discovery data.

The module reads Heroic configuration through ``heroic.list_heroic_games()``
and writes the OVLS-managed ``heroic-discovery.json`` snapshot, which the Vortex
Extension applies through its native discovery flow. For native Epic and GOG
discovery it also creates and removes only OVLS-owned service data in the Proton
prefix registry. It never writes Vortex state.v2/LevelDB, never touches Steam
integration, and never uses winePrefix as a game install path.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import desktop
import filesystem
import heroic
import registry

SCHEMA_VERSION = 1
SNAPSHOT_FILENAME = "heroic-discovery.json"
SUPPORTED_RUNNERS = frozenset({"gog", "legendary"})


# Thin helpers around filesystem path conversion for Heroic discovery.
def z_root_for_prefix(prefix_path):
    """Host directory mapped to the prefix ``z:`` drive, or None."""
    return filesystem.wine_z_root(prefix_path)


def wine_path_for_host(host_path, z_root):
    """Return the Windows view of ``host_path`` through ``z_root``, or None."""
    return filesystem.wine_path_from_host(host_path, z_root)


def _is_valid_heroic_id(value):
    if not isinstance(value, str):
        return False
    value = value.strip()
    if not value:
        return False
    # Conservative: avoid path-like or control characters in IDs.
    if "/" in value or "\\" in value:
        return False
    if any(ord(ch) < 32 for ch in value):
        return False
    return True


def _normalize_install_path(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return Path(value).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None


def _skip(errors, runner, heroic_id, title, reason):
    errors.append(
        {
            "runner": runner,
            "heroic_id": heroic_id,
            "title": title,
            "reason": reason,
        }
    )


def build_snapshot(prefix_path, home=None, heroic_config_dir=None, now=None):
    """Build a Heroic discovery snapshot dict.

    The snapshot is safe when Heroic is missing or has no supported games: it
    returns schema_version/games=[]/errors=[] without raising.
    """
    try:
        resolved_prefix = str(Path(prefix_path).expanduser().resolve(strict=True))
    except Exception:
        resolved_prefix = str(Path(prefix_path).expanduser()) if prefix_path else None

    generated_at = (now or datetime.now(timezone.utc)).isoformat()
    z_root = z_root_for_prefix(prefix_path)

    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "prefix_path": resolved_prefix,
        "games": [],
        "errors": [],
    }

    try:
        conflicts = []
        games = heroic.list_heroic_games(heroic_config_dir, conflicts=conflicts)
    except Exception as exc:  # pragma: no cover - defensive
        snapshot["errors"].append(
            {
                "runner": None,
                "heroic_id": None,
                "title": None,
                "reason": f"heroic_discovery_failed: {exc}",
            }
        )
        return snapshot

    # Games reported with conflicting install paths by two Heroic installations
    # are excluded by list_heroic_games(); report them so the conflict is not
    # silent. The snapshot schema is unchanged - only a new error reason.
    for conflict in conflicts:
        snapshot["errors"].append(
            {
                "runner": conflict.get("runner"),
                "heroic_id": conflict.get("heroic_id"),
                "title": conflict.get("title"),
                "reason": "conflicting_install_path",
            }
        )

    for game in games:
        runner = game.get("runner")
        heroic_id = game.get("id")
        title = game.get("title")
        source = game.get("source")

        if runner not in SUPPORTED_RUNNERS:
            continue

        if not _is_valid_heroic_id(heroic_id):
            _skip(snapshot["errors"], runner, heroic_id, title, "invalid_heroic_id")
            continue
        heroic_id = heroic_id.strip()

        install_path = _normalize_install_path(game.get("install_path"))
        if install_path is None:
            _skip(snapshot["errors"], runner, heroic_id, title, "missing_install_path")
            continue
        if not install_path.exists() or not install_path.is_dir():
            _skip(
                snapshot["errors"],
                runner,
                heroic_id,
                title,
                "install_path_missing",
            )
            continue

        # Explicit guard: never use winePrefix as the game install path.
        wine_prefix = game.get("wine_prefix")
        try:
            if (
                isinstance(wine_prefix, str)
                and wine_prefix.strip()
                and Path(wine_prefix).expanduser().resolve(strict=False) == install_path
            ):
                _skip(
                    snapshot["errors"],
                    runner,
                    heroic_id,
                    title,
                    "install_path_is_wine_prefix",
                )
                continue
        except (OSError, RuntimeError, ValueError):
            pass

        if z_root is None:
            _skip(snapshot["errors"], runner, heroic_id, title, "missing_z_mapping")
            continue

        windows_path = wine_path_for_host(install_path, z_root)
        if not windows_path:
            _skip(
                snapshot["errors"],
                runner,
                heroic_id,
                title,
                "unmappable_windows_path",
            )
            continue

        entry = {
            "runner": runner,
            "heroic_id": heroic_id,
            "title": title if isinstance(title, str) and title.strip() else heroic_id,
            "source": source if source in ("native", "flatpak") else "unknown",
            "linux_install_path": str(install_path),
            "windows_install_path": windows_path,
        }
        executable = game.get("executable")
        if isinstance(executable, str) and executable.strip():
            entry["executable"] = executable.strip()
        catalog_namespace = None
        catalog_item_id = None
        if runner == "legendary":
            configs = heroic.find_all_heroic_configs(heroic_config_dir)
            config_dir = configs[0] if configs else None
            catalog_namespace, catalog_item_id = heroic.epic_catalog_info(config_dir, heroic_id)
            if catalog_item_id:
                entry["catalog_item_id"] = catalog_item_id
            if catalog_namespace:
                entry["catalog_namespace"] = catalog_namespace
        snapshot["games"].append(entry)

    snapshot["games"].sort(key=lambda g: (g["runner"], g["heroic_id"], g["linux_install_path"]))
    return snapshot


def snapshot_bytes(snapshot):
    """Serialize snapshot dict as deterministic UTF-8 JSON bytes."""
    return (json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(
        "utf-8"
    )


def semantic_snapshot(snapshot):
    """Return snapshot content without volatile fields for comparison."""
    if not isinstance(snapshot, dict):
        return None
    data = dict(snapshot)
    data.pop("generated_at", None)
    return data


def load_snapshot(path):
    """Load snapshot JSON; return (dict_or_None, error_or_None)."""
    path = Path(path)
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return None, "missing"
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        return None, f"invalid:{exc}"
    if not isinstance(data, dict):
        return None, "invalid:not_object"
    if data.get("schema_version") != SCHEMA_VERSION:
        return None, "invalid:schema_version"
    if not isinstance(data.get("games"), list):
        return None, "invalid:games"
    return data, None


def _write_bytes_atomic(path, data):
    """Write arbitrary bytes atomically to ``path``. Creates parent dir."""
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
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return path


# ---------------------------------------------------------------------------
# Managed Epic/GOG discovery data sync (OVLS-owned managed layer)
# ---------------------------------------------------------------------------

MANAGED_BASENAME = "ovls"

# Ownership marker written into every managed GOG registry section. Cleanup
# removes a section only when this marker and the matching ``gameID`` are
# present, never because of the ``ovls-`` name alone.
MANAGED_MARKER_NAME = "ovlsManaged"
MANAGED_MARKER_VALUE = "1"
GOG_GAMES_KEY = r"Software\Wow6432Node\GOG.com\Games"
GOG_CLIENT_KEY = r"Software\Wow6432Node\GOG.com\GalaxyClient\paths"
EPIC_LAUNCHER_KEY = r"Software\Epic Games\EpicGamesLauncher"
# Standalone Epic (epic.py, Steam environment only) owns manifest files
# with this prefix in the same managed Manifests directory. Heroic
# cleanup must never remove them; each source cleans up only its own.
STANDALONE_EPIC_MANIFEST_PREFIX = "ovls-epic-"


def managed_data_dir(home=None):
    """OVLS-managed data root ($XDG_DATA_HOME/ovls)."""
    return desktop.data_home() / MANAGED_BASENAME


def epic_managed_dir(managed_dir):
    """Managed Epic AppData root for native Epic discovery (contains ``Manifests``)."""
    return Path(managed_dir) / "epic"


def gog_managed_dir(managed_dir):
    """Managed GOG client root for native GOG discovery."""
    return Path(managed_dir) / "gog"


def _launch_executable(install_path, executable=None):
    """Resolve the launch executable for a managed Epic install.

    ``executable`` is the value Heroic recorded for the install (relative to the
    install location). When present it wins; no recursive ``.exe`` search is
    performed, so engine tooling inside nested directories can never be picked
    by accident. Without an explicit value only the deterministic
    ``<install-dir>/<dirname>.exe`` fallback is used - never a guessed path.
    """
    if isinstance(executable, str) and executable.strip():
        return executable.strip()
    install = Path(install_path)
    preferred = install / (install.name + ".exe")
    if preferred.is_file():
        return preferred.name
    return None


def epic_manifest_bytes(
    app_id,
    install_location,
    display_name,
    launch_executable,
    catalog_namespace=None,
    catalog_item_id=None,
):
    """Serialize the native Epic ``.item`` manifest consumed by Vortex discovery."""
    manifest = {
        "LaunchExecutable": launch_executable or "",
        "InstallLocation": install_location,
        "DisplayName": display_name,
        "AppName": app_id,
        "CatalogItemId": catalog_item_id or "",
        "CatalogNamespace": catalog_namespace or "",
    }
    return (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def sync_epic_games(prefix_path, home=None, games=None, managed_dir=None):
    """Write managed Epic ``.item`` manifests and the prefix ``AppDataPath``.

    For every ``legendary`` candidate of the snapshot this writes
    ``<managed>/epic/Manifests/<appId>.item`` and points the Proton prefix
    ``HKLM\\Software\\Epic Games\\EpicGamesLauncher`` ``AppDataPath`` at the
    managed Epic root, so the native Epic discovery in Vortex can resolve the
    managed installs. Returns ``{"epic": [...], "errors": [...]}``.
    """
    prefix = Path(prefix_path).expanduser().resolve()
    managed = Path(managed_dir) if managed_dir is not None else managed_data_dir(home)
    epic_root = epic_managed_dir(managed)
    z_root = filesystem.wine_z_root(str(prefix))
    epic_results = []
    epic_errors = []
    for game in games or []:
        if game.get("runner") != "legendary":
            continue
        app_id = game.get("heroic_id")
        if not app_id:
            continue
        title = game.get("title") or app_id
        linux_install = game.get("linux_install_path")
        windows_install = game.get("windows_install_path")
        catalog_namespace = game.get("catalog_namespace")
        catalog_item_id = game.get("catalog_item_id")
        if not catalog_item_id or not catalog_namespace:
            # Required Epic identifiers are not resolvable from Heroic metadata:
            # never invent them, skip the managed manifest instead.
            epic_errors.append({
                "runner": "legendary",
                "heroic_id": str(app_id),
                "title": title,
                "reason": "missing_epic_catalog_ids",
            })
            continue
        install_location = windows_install
        if not install_location and linux_install:
            install_location = filesystem.wine_path_from_host(Path(linux_install), z_root)
        if not install_location:
            # InstallLocation is a required string in the native Epic manifest;
            # Vortex rejects the whole .item when it is null or empty.
            epic_errors.append({
                "runner": "legendary",
                "heroic_id": str(app_id),
                "title": title,
                "reason": "missing_epic_install_location",
            })
            continue
        launch = _launch_executable(Path(linux_install), executable=game.get("executable")) if linux_install else None
        if not launch:
            # LaunchExecutable is required and Vortex stats
            # InstallLocation\\LaunchExecutable before detecting the game.
            epic_errors.append({
                "runner": "legendary",
                "heroic_id": str(app_id),
                "title": title,
                "reason": "missing_epic_launch_executable",
            })
            continue
        epic_root.mkdir(parents=True, exist_ok=True)
        manifests_dir = epic_root / "Manifests"
        manifests_dir.mkdir(parents=True, exist_ok=True)
        data = epic_manifest_bytes(
            app_id,
            install_location,
            title,
            launch,
            catalog_namespace=catalog_namespace,
            catalog_item_id=catalog_item_id,
        )
        manifest_path = manifests_dir / f"{app_id}.item"
        if not (
            manifest_path.is_file()
            and not manifest_path.is_symlink()
            and manifest_path.read_bytes() == data
        ):
            # An unchanged manifest is left alone: rewriting it every refresh
            # only churns its mtime.
            _write_bytes_atomic(manifest_path, data)
        app_data_path = filesystem.wine_path_from_host(epic_root, z_root) if z_root is not None else None
        registry_result = None
        if app_data_path:
            registry_result = registry.ensure_reg_values(
                prefix,
                EPIC_LAUNCHER_KEY,
                {"AppDataPath": app_data_path},
                managed_values={"AppDataPath": app_data_path},
            )
        epic_results.append({
            "runner": "legendary",
            "heroic_id": str(app_id),
            "title": title,
            "manifest": str(manifest_path),
            "app_data_path": app_data_path,
            "registry": registry_result,
        })
    return {"epic": epic_results, "errors": epic_errors}


def sync_gog_games(prefix_path, home=None, games=None, managed_dir=None):
    """Write managed GOG registry entries for native GOG discovery.

    For every ``gog`` candidate this ensures the managed GOG client binding
    (``GalaxyClient\\paths`` -> ``client``) and the managed game entry
    (``GOG.com\\Games\\ovls-<appId>`` with ``gameID``/``path``/``startMenu``).

    Returns ``{"gog": [...], "client": <reg result|None>, "errors": [...]}``.
    """
    prefix = Path(prefix_path).expanduser().resolve()
    managed = Path(managed_dir) if managed_dir is not None else managed_data_dir(home)
    gog_root = gog_managed_dir(managed)
    z_root = filesystem.wine_z_root(str(prefix))
    gog_results = []
    gog_errors = []
    client_reg = None
    client_path = filesystem.wine_path_from_host(gog_root, z_root) if z_root is not None else None
    if client_path:
        client_reg = registry.ensure_reg_values(
            prefix,
            GOG_CLIENT_KEY,
            {"client": client_path},
            managed_values={"client": client_path},
        )
    for game in games or []:
        if game.get("runner") != "gog":
            continue
        app_id = game.get("heroic_id")
        if not app_id:
            continue
        title = game.get("title") or app_id
        managed_section = rf"{GOG_GAMES_KEY}\ovls-{app_id}"
        duplicates = [
            key for key in registry.find_sections_with_value(
                prefix,
                GOG_GAMES_KEY,
                "gameID",
                str(app_id),
            )
            if key.casefold() != managed_section.casefold()
        ]
        if duplicates:
            # A user/third-party GOG entry already carries this gameID. Vortex
            # enumerates Games keys and would see two entries for one game, so
            # never create the managed duplicate; the existing entry is kept.
            gog_results.append({
                "runner": "gog",
                "heroic_id": str(app_id),
                "title": title,
                "status": "skipped_duplicate_game_id",
                "existing_sections": duplicates,
                "registry": None,
            })
            continue
        existing = registry.read_section_values(prefix, managed_section)
        if existing is not None:
            current = {name.lower(): value for name, value in existing.items()}
            owned = (
                current.get(MANAGED_MARKER_NAME.lower()) == MANAGED_MARKER_VALUE
                or current.get("gameid") == str(app_id)
            )
            if not owned:
                # An ``ovls-`` named section without the ownership marker whose
                # gameID belongs to another game was not written by OVLS:
                # never touch it.
                gog_results.append({
                    "runner": "gog",
                    "heroic_id": str(app_id),
                    "title": title,
                    "status": "skipped_unowned_section",
                    "existing_sections": [managed_section],
                    "registry": None,
                })
                continue
        linux_install = game.get("linux_install_path")
        windows_install = game.get("windows_install_path")
        install_location = windows_install
        if not install_location and linux_install:
            install_location = filesystem.wine_path_from_host(Path(linux_install), z_root)
        values = {
            "gameID": str(app_id),
            "path": install_location or "",
            "startMenu": title,
            MANAGED_MARKER_NAME: MANAGED_MARKER_VALUE,
        }
        reg = registry.ensure_reg_values(
            prefix,
            managed_section,
            values,
        )
        gog_results.append({
            "runner": "gog",
            "heroic_id": str(app_id),
            "title": title,
            "registry": reg,
        })
    return {"gog": gog_results, "client": client_reg, "errors": gog_errors}


def cleanup_managed_games(
    prefix_path,
    home=None,
    games=None,
    managed_dir=None,
    protected_ids=None,
    dry_run=False,
):
    """Remove managed Epic/GOG artifacts of games no longer reported by Heroic.

    Ownership is verified, never assumed from the ``ovls-`` name alone:

    * Epic ``.item`` files are removed only inside the OVLS managed directory;
    * GOG ``Games\\ovls-<id>`` sections only when they carry the OVLS ownership
      marker and ``gameID`` equals the section suffix;
    * the shared Epic ``AppDataPath`` / GOG ``client`` values only when no
      managed game remains and the value still equals the managed path.

    ``protected_ids`` keeps records of games that Heroic still knows about but
    that could not be represented in the snapshot (conflicts, incomplete data).
    Returns a result dict and never raises for a single failed removal.
    """
    prefix = Path(prefix_path).expanduser().resolve()
    managed = Path(managed_dir) if managed_dir is not None else managed_data_dir(home)
    protected = {str(value) for value in (protected_ids or []) if value}
    keep_gog = {
        str(game.get("heroic_id"))
        for game in games or []
        if game.get("runner") == "gog" and game.get("heroic_id")
    } | protected
    keep_epic = {
        str(game.get("heroic_id"))
        for game in games or []
        if game.get("runner") == "legendary" and game.get("heroic_id")
    } | protected
    result = {
        "epic_removed": [],
        "epic_kept": [],
        "gog_removed": [],
        "gog_kept": [],
        "shared": {},
        "errors": [],
    }

    manifests = epic_managed_dir(managed) / "Manifests"
    if manifests.is_dir():
        for path in sorted(manifests.glob("*.item")):
            if path.is_symlink() or not path.is_file():
                continue
            if path.name.startswith(STANDALONE_EPIC_MANIFEST_PREFIX):
                # Owned by standalone Epic (Steam environment): Heroic
                # cleanup never removes another source's records.
                result["epic_kept"].append(str(path))
                continue
            if path.stem in keep_epic:
                result["epic_kept"].append(str(path))
                continue
            if dry_run:
                result["epic_removed"].append(str(path))
                continue
            try:
                path.unlink()
                result["epic_removed"].append(str(path))
            except OSError as exc:
                result["errors"].append(
                    {"runner": "legendary", "path": str(path), "reason": str(exc)}
                )

    owned_sections = registry.find_sections_with_value(
        prefix, GOG_GAMES_KEY, MANAGED_MARKER_NAME, MANAGED_MARKER_VALUE
    )
    for key in owned_sections:
        suffix = key.rsplit("\\", 1)[-1]
        game_id = suffix[len("ovls-"):] if suffix.lower().startswith("ovls-") else None
        if not game_id or game_id in keep_gog:
            result["gog_kept"].append(key)
            continue
        try:
            reg = registry.remove_section(
                prefix,
                key,
                dry_run=dry_run,
                require_values={
                    "gameID": game_id,
                    MANAGED_MARKER_NAME: MANAGED_MARKER_VALUE,
                },
            )
        except registry.RegistryError as exc:
            result["errors"].append({"runner": "gog", "section": key, "reason": str(exc)})
            continue
        if reg.get("removed") or reg.get("status") == "would_remove":
            result["gog_removed"].append(key)
        else:
            result["gog_kept"].append(key)

    # Shared values are cleared only when nothing managed is left. In a dry run
    # nothing was removed yet, so the shared check is skipped.
    if not dry_run:
        remaining_gog = registry.find_sections_with_value(
            prefix, GOG_GAMES_KEY, MANAGED_MARKER_NAME, MANAGED_MARKER_VALUE
        ) or registry.find_sections_with_value(
            # Existence only: standalone Minigalaxy sections keep the
            # shared client value alive; their data is never read here.
            prefix, GOG_GAMES_KEY, MANAGED_MARKER_NAME, "minigalaxy"
        )
        remaining_epic = (
            [
                path
                for path in manifests.glob("*.item")
                if path.is_file() and not path.is_symlink()
            ]
            if manifests.is_dir()
            else []
        )
        # Each shared value is gated only on its own store: a remaining
        # Epic manifest must not keep the GOG client alive (and vice
        # versa); the other source's own cleanup removes its value last.
        z_root = filesystem.wine_z_root(str(prefix))
        shared_checks = (
            (
                "epic_appdata_path",
                EPIC_LAUNCHER_KEY,
                "AppDataPath",
                filesystem.wine_path_from_host(epic_managed_dir(managed), z_root)
                if z_root is not None
                else None,
                not remaining_epic,
            ),
            (
                "gog_client",
                GOG_CLIENT_KEY,
                "client",
                filesystem.wine_path_from_host(gog_managed_dir(managed), z_root)
                if z_root is not None
                else None,
                not remaining_gog,
            ),
        )
        for label, section, name, expected, store_empty in shared_checks:
            if not store_empty:
                continue
            if not expected:
                continue
            try:
                reg = registry.remove_value(prefix, section, name, expected)
            except registry.RegistryError as exc:
                result["errors"].append(
                    {"runner": label, "section": section, "reason": str(exc)}
                )
                continue
            result["shared"][label] = reg.get("action")
    return result


def purge_managed_data(prefix_path, home=None, managed_dir=None, dry_run=False):
    """Remove every OVLS-managed Epic/GOG record and prune empty managed dirs.

    Used by uninstall: only records provably owned by OVLS are removed (see
    :func:`cleanup_managed_games`); user and third-party entries are never
    touched. The shared Epic ``AppDataPath`` / GOG ``client`` values are
    removed only when they still equal the managed path. A dry run reports
    what would be removed without writing.
    """
    managed = Path(managed_dir) if managed_dir is not None else managed_data_dir(home)
    result = cleanup_managed_games(
        prefix_path, home=home, games=[], managed_dir=managed, dry_run=dry_run
    )
    if not dry_run:
        for directory in (
            epic_managed_dir(managed) / "Manifests",
            epic_managed_dir(managed),
            gog_managed_dir(managed),
        ):
            try:
                directory.rmdir()
            except OSError:
                pass
    return result


def sync_managed_games(
    prefix_path,
    home=None,
    games=None,
    managed_dir=None,
    cleanup=False,
    protected_ids=None,
):
    """Run the managed Epic + GOG discovery sync for the given candidates.

    ``cleanup`` additionally removes stale managed records; callers must only
    enable it when Heroic is actually present, so a missing or unreadable
    Heroic is never interpreted as "every game was uninstalled".
    """
    epic = sync_epic_games(prefix_path, home=home, games=games, managed_dir=managed_dir)
    gog = sync_gog_games(prefix_path, home=home, games=games, managed_dir=managed_dir)
    errors = list(epic.get("errors") or []) + list(gog.get("errors") or [])
    cleanup_result = None
    if cleanup:
        cleanup_result = cleanup_managed_games(
            prefix_path,
            home=home,
            games=games,
            managed_dir=managed_dir,
            protected_ids=protected_ids,
        )
        errors.extend(cleanup_result.get("errors") or [])
    return {
        "epic": epic.get("epic") or [],
        "gog": gog.get("gog") or [],
        "client": gog.get("client"),
        "cleanup": cleanup_result,
        "errors": errors,
    }
