"""Read-only discovery of Heroic Games Launcher installations and games.

OVLS never modifies Heroic. This module only reads Heroic's JSON configuration
files to discover installed games (GOG, Epic/Legendary, Amazon/Nile, sideload)
and their wine prefixes, so that OVLS can take their install volumes into
account for staging (host.json) and report them in diagnostics.

All functions are safe to call when Heroic is not installed: they return empty
results and never raise.
"""

import json
import os
from pathlib import Path


# Candidate root directories for Heroic configuration, in priority order.
_HEROIC_CONFIG_CANDIDATES = (
    Path("~/.config/heroic"),
    Path("~/.var/app/com.heroicgameslauncher.hgl/config/heroic"),
)


def _heroic_config_candidates():
    """Yield Heroic config roots for native and Flatpak installations.

    On the host the native and Flatpak paths are enough.  Inside the Heroic
    Flatpak sandbox ``$HOME`` is remapped to the app-private directory and the
    host configuration is exposed through ``$XDG_CONFIG_HOME`` (usually
    ``/var/config``) or ``$HOME/config``.  Those views never match the host
    paths, so they must be checked explicitly when the OVLS refresher runs from
    ``beforeLaunchScriptPath`` inside the sandbox.
    """
    candidates = []
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config:
        candidates.append(Path(xdg_config).expanduser() / "heroic")
    try:
        candidates.append(Path.home() / "config" / "heroic")
    except (KeyError, RuntimeError):
        pass
    candidates.extend(_HEROIC_CONFIG_CANDIDATES)

    seen = set()
    for candidate in candidates:
        path = Path(candidate).expanduser()
        try:
            key = str(path.resolve(strict=False))
        except (OSError, RuntimeError):
            key = str(path)
        if key in seen:
            continue
        seen.add(key)
        yield path

# Same Vortex prefix markers as steam.is_vortex_prefix, kept local so Heroic
# discovery stays read-only and does not depend on Steam-specific modules.
_VORTEX_EXE_REL = Path("pfx") / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
_VORTEX_USERS_REL = Path("pfx") / "drive_c" / "users"


def find_all_heroic_configs(config_dir=None):
    """Return a list of Heroic config directories (native and/or flatpak).

    If ``config_dir`` is given, returns a single-element list (for tests).
    Otherwise returns all candidates that contain ``config.json``.
    """
    if config_dir is not None:
        path = Path(config_dir).expanduser()
        if (path / "config.json").is_file():
            return [path]
        return []

    result = []
    for candidate in _heroic_config_candidates():
        path = candidate.expanduser()
        if (path / "config.json").is_file():
            result.append(path)
    return result


def find_heroic_config(config_dir=None):
    """Return the first Heroic config directory (native preferred) or None.

    Backward-compatible wrapper around :func:`find_all_heroic_configs`.
    """
    configs = find_all_heroic_configs(config_dir)
    return configs[0] if configs else None


def store_read_errors(config_dir=None):
    """Return ``[(path, error)]`` for Heroic store files that cannot be read.

    A caller that is about to delete OVLS-managed discovery records must not
    treat an unreadable store file as "no games installed": the error list is
    non-empty when a file exists but is not valid JSON (or is unreadable).
    """
    errors = []
    candidates = []
    for config_path in find_all_heroic_configs(config_dir):
        candidates.append(config_path / "gog_store" / "installed.json")
        candidates.append(config_path / "legendaryConfig" / "legendary" / "installed.json")
    candidates.append(Path("~/.config/legendary/installed.json").expanduser())
    for candidate in candidates:
        if not candidate.is_file():
            continue
        _data, error = _safe_read_json(candidate)
        if error:
            errors.append((str(candidate), error))
    return errors


def _heroic_type(config_dir):
    config_dir = str(config_dir).lower()
    if ("com.heroicgameslauncher.hgl" in config_dir
            or "/.var/app/" in config_dir
            or "flatpak" in config_dir):
        return "flatpak"
    return "native"


def _safe_read_json(path):
    """Read a JSON file; return (data, error_string)."""
    path = Path(path)
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle), None
    except FileNotFoundError:
        return None, None
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return None, f"{path}: {exc}"


def read_heroic_config(config_dir=None):
    """Read Heroic's ``config.json`` and return a normalized dict.

    Keys: ``default_install_path`` (str or None), ``default_wine_prefix``
    (str or None), ``wine_version`` (dict or None), ``type`` (str).
    Returns an empty-ish dict (with found=False) when Heroic is missing.
    """
    if config_dir is not None:
        root = Path(config_dir).expanduser()
        if not (root / "config.json").is_file():
            root = None
    else:
        root = find_heroic_config(None)
    if root is None:
        return {
            "found": False,
            "config_dir": None,
            "type": None,
            "default_install_path": None,
            "default_wine_prefix": None,
            "wine_version": None,
            "errors": [],
        }

    data, error = _safe_read_json(root / "config.json")
    errors = []
    if error:
        errors.append(error)
    data = data if isinstance(data, dict) else {}

    default_settings = data.get("defaultSettings")
    if not isinstance(default_settings, dict):
        default_settings = {}

    default_install_path = default_settings.get("defaultInstallPath")
    if not isinstance(default_install_path, str) or not default_install_path.strip():
        default_install_path = None
    else:
        default_install_path = default_install_path.strip()

    default_wine_prefix = default_settings.get("defaultWinePrefix")
    if not isinstance(default_wine_prefix, str) or not default_wine_prefix.strip():
        default_wine_prefix = None
    else:
        default_wine_prefix = default_wine_prefix.strip()

    wine_version = default_settings.get("wineVersion")
    if not isinstance(wine_version, dict):
        wine_version = None

    return {
        "found": True,
        "config_dir": str(root),
        "type": _heroic_type(root),
        "default_install_path": default_install_path,
        "default_wine_prefix": default_wine_prefix,
        "wine_version": wine_version,
        "errors": errors,
    }


def _game_title_from_library(library_path, app_name):
    """Try to resolve a human-readable title from a Heroic library JSON."""
    data, _ = _safe_read_json(library_path)
    if not isinstance(data, dict):
        return None
    # GOG style: { "games": [ { "appName", "title" } ] }
    # Some GOG metadata uses "app_name"; keep appName priority when both match.
    games = data.get("games")
    if isinstance(games, list):
        for entry in games:
            if not isinstance(entry, dict):
                continue
            app_name_match = entry.get("appName") == app_name
            app_name_fallback_match = entry.get("app_name") == app_name
            if app_name_match or app_name_fallback_match:
                title = entry.get("title")
                if isinstance(title, str) and title.strip():
                    return title.strip()
    # Legendary style: { "library": [ { "app_name", "title" } ] }
    lib = data.get("library")
    if isinstance(lib, list):
        for entry in lib:
            if isinstance(entry, dict) and entry.get("app_name") == app_name:
                title = entry.get("title")
                if isinstance(title, str) and title.strip():
                    return title.strip()
    return None


def _resolve_install_path(value, default_install_path):
    """Resolve a (possibly relative) install path to an absolute path string."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    path = Path(value).expanduser()
    if path.is_absolute():
        return str(path)
    if default_install_path:
        return str((Path(default_install_path).expanduser() / value).resolve())
    return str(path)


def _parse_gog_installed(path):
    data, _ = _safe_read_json(path)
    if not isinstance(data, dict):
        return []
    installed = data.get("installed")
    if not isinstance(installed, list):
        return []
    result = []
    for entry in installed:
        if not isinstance(entry, dict):
            continue
        app_name = entry.get("appName") or entry.get("app_name")
        if not isinstance(app_name, str) or not app_name.strip():
            continue
        install_path = entry.get("install_path") or entry.get("installPath")
        result.append({
            "id": app_name.strip(),
            "title": None,
            "runner": "gog",
            "install_path": install_path.strip() if isinstance(install_path, str) and install_path.strip() else None,
        })
    return result


def _parse_legendary_installed(path):
    data, _ = _safe_read_json(path)
    if not isinstance(data, dict):
        return []
    result = []
    for app_name, entry in data.items():
        if not isinstance(entry, dict):
            continue
        if app_name in ("version", "explicit"):
            continue
        # Legendary may store the real store ID in the "app_name" field, which
        # can differ from the dictionary key. VortexLinux uses app_name first
        # and falls back to the key. The same order is used here so the ID
        # matches Vortex queryArgs.epic[].id.
        entry_app_name = entry.get("app_name")
        if isinstance(entry_app_name, str) and entry_app_name.strip():
            game_id = entry_app_name.strip()
        else:
            game_id = str(app_name).strip()
        install_path = entry.get("install_path") or entry.get("installPath")
        title = entry.get("title")
        if not isinstance(title, str) or not title.strip():
            title = None
        else:
            title = title.strip()
        executable = entry.get("executable")
        result.append({
            "id": game_id,
            "title": title,
            "runner": "legendary",
            "install_path": install_path.strip() if isinstance(install_path, str) and install_path.strip() else None,
            "executable": executable.strip() if isinstance(executable, str) and executable.strip() else None,
        })
    return result


def _parse_nile_installed(path):
    data, _ = _safe_read_json(path)
    # Format 3: top-level array [ { "id", "path" } ] (VortexLinux format)
    if isinstance(data, list):
        result = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            app_name = entry.get("id") or entry.get("appName") or entry.get("app_name") or entry.get("appId")
            if not isinstance(app_name, str) or not app_name.strip():
                continue
            install_path = entry.get("path") or entry.get("install_path") or entry.get("installPath")
            title = entry.get("title")
            if not isinstance(title, str) or not title.strip():
                title = None
            else:
                title = title.strip()
            result.append({
                "id": app_name.strip(),
                "title": title,
                "runner": "nile",
                "install_path": install_path.strip() if isinstance(install_path, str) and install_path.strip() else None,
            })
        if result:
            return result
        return []

    if not isinstance(data, dict):
        return []
    # Format 1: { "installed": [ { "appName", "install_path" } ] }
    installed = data.get("installed")
    if isinstance(installed, list):
        result = []
        for entry in installed:
            if not isinstance(entry, dict):
                continue
            app_name = entry.get("appName") or entry.get("app_name") or entry.get("id")
            if not isinstance(app_name, str) or not app_name.strip():
                continue
            install_path = entry.get("install_path") or entry.get("installPath") or entry.get("path")
            title = entry.get("title")
            if not isinstance(title, str) or not title.strip():
                title = None
            else:
                title = title.strip()
            result.append({
                "id": app_name.strip(),
                "title": title,
                "runner": "nile",
                "install_path": install_path.strip() if isinstance(install_path, str) and install_path.strip() else None,
            })
        if result:
            return result
    # Format 2: { "library": [ { "app_name", "title", "install": { "install_path", "platform" } } ] }
    library = data.get("library")
    if isinstance(library, list):
        result = []
        for entry in library:
            if not isinstance(entry, dict):
                continue
            app_name = entry.get("app_name") or entry.get("appName") or entry.get("id")
            if not isinstance(app_name, str) or not app_name.strip():
                continue
            title = entry.get("title")
            if not isinstance(title, str) or not title.strip():
                title = None
            else:
                title = title.strip()
            install = entry.get("install")
            install_path = None
            if isinstance(install, dict):
                install_path = install.get("install_path") or install.get("installPath") or install.get("path")
            if not isinstance(install_path, str) or not install_path.strip():
                install_path = None
            else:
                install_path = install_path.strip()
            result.append({
                "id": app_name.strip(),
                "title": title,
                "runner": "nile",
                "install_path": install_path,
            })
        return result
    return []


def _parse_sideload_library(path, default_install_path):
    data, _ = _safe_read_json(path)
    if not isinstance(data, dict):
        return []
    games = data.get("games")
    if not isinstance(games, list):
        return []
    result = []
    for entry in games:
        if not isinstance(entry, dict):
            continue
        app_name = entry.get("app_name") or entry.get("appName")
        if not isinstance(app_name, str) or not app_name.strip():
            continue
        title = entry.get("title")
        if not isinstance(title, str) or not title.strip():
            title = None
        else:
            title = title.strip()
        install = entry.get("install")
        install_path = None
        if isinstance(install, dict):
            # Some versions store an explicit path.
            for key in ("path", "install_path", "installPath", "folder"):
                value = install.get(key)
                if isinstance(value, str) and value.strip():
                    install_path = value.strip()
                    break
        if install_path is None:
            folder_name = entry.get("folder_name") or entry.get("folderName")
            if isinstance(folder_name, str) and folder_name.strip():
                folder_name = folder_name.strip()
                if Path(folder_name).is_absolute():
                    install_path = folder_name
                elif default_install_path:
                    if folder_name in (".", "./"):
                        install_path = default_install_path
                    else:
                        install_path = str((Path(default_install_path).expanduser() / folder_name).resolve())
        result.append({
            "id": app_name.strip(),
            "title": title,
            "runner": "sideload",
            "install_path": _resolve_install_path(install_path, default_install_path) if install_path else None,
        })
    return result


def _read_game_config(config_dir, app_name):
    """Read GamesConfig/<app_name>.json and return (wine_prefix, wine_version)."""
    if not app_name:
        return None, None
    path = Path(config_dir) / "GamesConfig" / f"{app_name}.json"
    data, _ = _safe_read_json(path)
    if not isinstance(data, dict):
        return None, None
    section = data.get(app_name)
    if not isinstance(section, dict):
        # Some files store the config under a different key; try first dict value.
        for value in data.values():
            if isinstance(value, dict) and ("winePrefix" in value or "wineVersion" in value):
                section = value
                break
    if not isinstance(section, dict):
        return None, None
    wine_prefix = section.get("winePrefix")
    if not isinstance(wine_prefix, str) or not wine_prefix.strip():
        wine_prefix = None
    else:
        wine_prefix = wine_prefix.strip()
    wine_version = section.get("wineVersion")
    if not isinstance(wine_version, dict):
        wine_version = None
    return wine_prefix, wine_version


def _title_from_gog_library(config_dir, app_name):
    candidates = (
        Path(config_dir) / "store_cache" / "gog_library.json",
        Path(config_dir) / "gog_store" / "library.json",
    )
    for candidate in candidates:
        title = _game_title_from_library(candidate, app_name)
        if title:
            return title
    return None


def _title_from_legendary_library(config_dir, app_name):
    candidates = (
        Path(config_dir) / "store_cache" / "legendary_library.json",
        Path(config_dir) / "legendaryConfig" / "legendary" / "library.json",
    )
    for candidate in candidates:
        title = _game_title_from_library(candidate, app_name)
        if title:
            return title
    return None


def epic_catalog_info(config_dir, app_id):
    """Return ``(namespace, catalog_item_id)`` for a Legendary Epic app.

    Source of truth: Heroic ``legendaryConfig/legendary/metadata/<app>.json``
    with the Epic asset identifiers under ``asset_infos.Windows``.
    Returns ``(None, None)`` when the metadata is missing or incomplete; the
    caller must not invent Epic catalog identifiers in that case.
    """
    if not app_id:
        return None, None
    root = Path(config_dir).expanduser() if config_dir else None
    candidates = []
    if root is not None:
        candidates.append(root / "legendaryConfig" / "legendary" / "metadata" / f"{app_id}.json")
    for candidate in candidates:
        data, _error = _safe_read_json(candidate)
        if not isinstance(data, dict):
            continue
        asset_infos = data.get("asset_infos")
        windows = asset_infos.get("Windows") if isinstance(asset_infos, dict) else None
        if not isinstance(windows, dict):
            continue
        namespace = windows.get("namespace")
        catalog_item_id = windows.get("catalog_item_id")
        if (
            isinstance(namespace, str) and namespace.strip()
            and isinstance(catalog_item_id, str) and catalog_item_id.strip()
        ):
            return namespace.strip(), catalog_item_id.strip()
    return None, None


def _process_heroic_config(root, cfg):
    """Process a single Heroic config and return its raw list of games.

    Deduplication across configurations is done by :func:`list_heroic_games`,
    which needs to see every entry to detect conflicting install paths.
    """
    root = Path(root)
    default_install_path = cfg.get("default_install_path")
    default_wine_prefix = cfg.get("default_wine_prefix")
    source_type = cfg.get("type") or "native"
    source_label = "flatpak" if source_type == "flatpak" else "native"

    games = []

    # GOG
    gog_path = root / "gog_store" / "installed.json"
    for game in _parse_gog_installed(gog_path):
        if game["title"] is None:
            game["title"] = _title_from_gog_library(root, game["id"])
        if game["title"] is None:
            game["title"] = Path(game["install_path"]).name if game["install_path"] else game["id"]
        wine_prefix, wine_version = _read_game_config(root, game["id"])
        if wine_prefix is None:
            wine_prefix = default_wine_prefix
        if wine_version is None:
            wine_version = cfg.get("wine_version")
        game["wine_prefix"] = wine_prefix
        game["wine_version"] = wine_version
        game["install_path"] = _resolve_install_path(game["install_path"], default_install_path)
        game["source"] = source_label
        games.append(game)

    # Epic / Legendary
    legendary_candidates = (
        root / "legendaryConfig" / "legendary" / "installed.json",
        Path("~/.config/legendary/installed.json").expanduser(),
    )
    legendary_games = []
    for candidate in legendary_candidates:
        parsed = _parse_legendary_installed(candidate)
        if parsed:
            legendary_games = parsed
            break
    for game in legendary_games:
        if game["title"] is None:
            game["title"] = _title_from_legendary_library(root, game["id"])
        if game["title"] is None:
            game["title"] = Path(game["install_path"]).name if game["install_path"] else game["id"]
        wine_prefix, wine_version = _read_game_config(root, game["id"])
        if wine_prefix is None:
            wine_prefix = default_wine_prefix
        if wine_version is None:
            wine_version = cfg.get("wine_version")
        game["wine_prefix"] = wine_prefix
        game["wine_version"] = wine_version
        game["install_path"] = _resolve_install_path(game["install_path"], default_install_path)
        game["source"] = source_label
        games.append(game)

    # Amazon / Nile
    nile_candidates = (
        root / "nile_config" / "nile" / "installed.json",
        root / "store_cache" / "nile_library.json",
    )
    nile_games = []
    for candidate in nile_candidates:
        parsed = _parse_nile_installed(candidate)
        if parsed:
            nile_games = parsed
            break
    for game in nile_games:
        if game["title"] is None:
            game["title"] = game["id"]
        wine_prefix, wine_version = _read_game_config(root, game["id"])
        if wine_prefix is None:
            wine_prefix = default_wine_prefix
        if wine_version is None:
            wine_version = cfg.get("wine_version")
        game["wine_prefix"] = wine_prefix
        game["wine_version"] = wine_version
        game["install_path"] = _resolve_install_path(game["install_path"], default_install_path)
        game["source"] = source_label
        games.append(game)

    # Sideload
    sideload_path = root / "sideload_apps" / "library.json"
    for game in _parse_sideload_library(sideload_path, default_install_path):
        if game["title"] is None:
            game["title"] = game["id"]
        wine_prefix, wine_version = _read_game_config(root, game["id"])
        if wine_prefix is None:
            wine_prefix = default_wine_prefix
        if wine_version is None:
            wine_version = cfg.get("wine_version")
        game["wine_prefix"] = wine_prefix
        game["wine_version"] = wine_version
        game["install_path"] = _resolve_install_path(game["install_path"], default_install_path)
        game["source"] = source_label
        games.append(game)

    return games


def _normalized_install_key(value):
    """Return a comparable form of an install path, or None when unknown.

    Only lexical normalization is applied (``normpath``): symlinks are not
    resolved, so two genuinely different installations never collapse into
    one and two spellings of the same directory still compare equal.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return os.path.normpath(str(Path(text).expanduser()))
    except (OSError, RuntimeError, ValueError):
        return text


def list_heroic_games(config_dir=None, conflicts=None):
    """Return a list of installed Heroic games.

    Each item is a dict with keys: id, title, runner, install_path,
    wine_prefix, wine_version, source. Safe to call when Heroic is missing.

    Games from native and flatpak installations are merged by (runner, id).
    Entries that describe the same installation (same normalized install
    path) collapse into a single record. Entries that report *different*
    install paths for the same (runner, id) are a conflict: no record is
    returned for them, because choosing one of them would be a guess. Such
    conflicts are appended to ``conflicts`` when that list is given, so the
    caller can report them instead of silently dropping the game.

    The result never depends on the order in which configurations are
    visited.
    """
    configs = find_all_heroic_configs(config_dir)
    if not configs:
        return []

    collected = []
    for config_path in configs:
        cfg = read_heroic_config(config_path)
        if not cfg.get("found"):
            continue
        collected.extend(_process_heroic_config(config_path, cfg))

    groups = {}
    order = []
    for game in collected:
        key = (game["runner"], game["id"])
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(game)

    all_games = []
    for key in order:
        entries = groups[key]
        paths = set()
        for entry in entries:
            normalized = _normalized_install_key(entry.get("install_path"))
            if normalized is not None:
                paths.add(normalized)
        if len(paths) > 1:
            # Conflicting install paths for the same game. Do not guess.
            conflict = {
                "runner": key[0],
                "heroic_id": key[1],
                "title": entries[0].get("title"),
                "install_paths": sorted(paths),
                "sources": sorted({str(e.get("source")) for e in entries}),
            }
            if conflicts is not None:
                conflicts.append(conflict)
            continue
        chosen = None
        for entry in entries:
            if _normalized_install_key(entry.get("install_path")) is not None:
                chosen = entry
                break
        all_games.append(chosen if chosen is not None else entries[0])

    return all_games


def heroic_status(config_dir=None):
    """Return a diagnostic status dict for Heroic.

    Aggregates across all found Heroic installations (native + flatpak).
    """
    configs = find_all_heroic_configs(config_dir)
    if not configs:
        return {
            "found": False,
            "config_dir": None,
            "config_dirs": [],
            "type": None,
            "game_count": 0,
            "by_runner": {},
            "conflicts": [],
            "default_install_path": None,
            "default_wine_prefix": None,
            "errors": [],
        }

    all_errors = []
    all_games = []
    conflicts = []
    config_dirs = []
    types = []
    default_install_path = None
    default_wine_prefix = None

    for config_path in configs:
        cfg = read_heroic_config(config_path)
        if not cfg.get("found"):
            all_errors.extend(cfg.get("errors", []))
            continue
        config_dirs.append(str(config_path))
        types.append(cfg.get("type"))
        if default_install_path is None:
            default_install_path = cfg.get("default_install_path")
        if default_wine_prefix is None:
            default_wine_prefix = cfg.get("default_wine_prefix")
        all_errors.extend(cfg.get("errors", []))

    try:
        all_games = list_heroic_games(config_dir, conflicts=conflicts)
    except Exception as exc:  # pragma: no cover - defensive
        all_games = []
        all_errors.append(str(exc))

    by_runner = {}
    for game in all_games:
        runner = game.get("runner") or "unknown"
        by_runner[runner] = by_runner.get(runner, 0) + 1

    # Determine primary type: native if any native found, else flatpak
    primary_type = "native" if "native" in types else (types[0] if types else None)

    return {
        "found": True,
        "config_dir": config_dirs[0] if config_dirs else None,
        "config_dirs": config_dirs,
        "type": primary_type,
        "game_count": len(all_games),
        "by_runner": by_runner,
        "conflicts": conflicts,
        "default_install_path": default_install_path,
        "default_wine_prefix": default_wine_prefix,
        "errors": all_errors,
    }


def _is_vortex_prefix(path):
    path = Path(path).expanduser()
    return (path / _VORTEX_USERS_REL).is_dir() and (path / _VORTEX_EXE_REL).is_file()


def find_vortex_prefixes(config_dir=None):
    """Return Heroic wine prefixes that contain an installed Vortex.

    Reads Heroic configuration (native and/or flatpak), collects wine_prefix
    values from known games, and keeps only prefixes that contain Vortex
    (``pfx/drive_c/users`` and ``Vortex.exe``). Read-only and safe when Heroic
    is missing or configuration is broken.
    """
    try:
        games = list_heroic_games(config_dir)
    except Exception:
        return []

    found = []
    seen = set()
    for game in games:
        wine_prefix = game.get("wine_prefix")
        if not isinstance(wine_prefix, str) or not wine_prefix.strip():
            continue
        path = Path(wine_prefix).expanduser()
        try:
            if not _is_vortex_prefix(path):
                continue
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        found.append(resolved)
    return found


def vortex_prefix_info(prefix, config_dir=None):
    """Return Heroic metadata for a Vortex prefix, or None.

    Used for UI labels. Matches by resolved path against wine prefixes from
    Heroic games. Read-only and safe when Heroic is missing.
    """
    try:
        target = Path(prefix).expanduser().resolve()
    except OSError:
        target = Path(prefix).expanduser()
    try:
        games = list_heroic_games(config_dir)
    except Exception:
        return None

    matches = []
    for game in games:
        wine_prefix = game.get("wine_prefix")
        if not isinstance(wine_prefix, str) or not wine_prefix.strip():
            continue
        try:
            candidate = Path(wine_prefix).expanduser().resolve()
        except OSError:
            candidate = Path(wine_prefix).expanduser()
        if candidate == target:
            matches.append(game)
    if not matches:
        return None

    sources = []
    runners = []
    for game in matches:
        source = game.get("source")
        if isinstance(source, str) and source and source not in sources:
            sources.append(source)
        wine_version = game.get("wine_version")
        if isinstance(wine_version, dict):
            name = wine_version.get("name")
            if isinstance(name, str) and name.strip() and name.strip() not in runners:
                runners.append(name.strip())
    return {
        "sources": sources,
        "runners": runners,
        "games": matches,
    }


def _norm_prefix_path(path):
    try:
        return Path(path).expanduser().resolve()
    except OSError:
        return Path(path).expanduser()


def _is_vortex_sideload_game(game):
    if not isinstance(game, dict):
        return False
    title = str(game.get("title") or "")
    install = game.get("install")
    exe = ""
    if isinstance(install, dict):
        exe = str(install.get("executable") or "")
    name = Path(exe.replace("\\", "/")).name.lower() if exe else ""
    if "vortex" in title.lower():
        return True
    if name.startswith("vortex-setup") and name.endswith(".exe"):
        return True
    if name == "vortex.exe":
        return True
    return False


def find_heroic_vortex_sideload_app(prefix, config_dir=None):
    """Find the Heroic sideload Vortex app for a target prefix.

    Matches by GamesConfig/<app_name>.json winePrefix (resolved path), as
    requested for NXM routing. Only sideload library entries that look like
    Vortex are considered. Returns (info, error). info is None when not found
    or ambiguous; error is a stable reason string.
    """
    target = _norm_prefix_path(prefix)
    configs = find_all_heroic_configs(config_dir)
    matches = []
    errors = []
    seen = set()

    for cfg_dir in configs:
        sideload_path = Path(cfg_dir) / "sideload_apps" / "library.json"
        data, err = _safe_read_json(sideload_path)
        if err:
            errors.append(err)
            continue
        if not isinstance(data, dict):
            continue
        games = data.get("games")
        if not isinstance(games, list):
            continue
        for game in games:
            if not isinstance(game, dict):
                continue
            app_name = game.get("app_name")
            if not isinstance(app_name, str) or not app_name.strip():
                continue
            if not _is_vortex_sideload_game(game):
                continue
            wine_prefix, wine_version = _read_game_config(cfg_dir, app_name)
            if not isinstance(wine_prefix, str) or not wine_prefix.strip():
                continue
            if _norm_prefix_path(wine_prefix) != target:
                continue
            key = (str(_norm_prefix_path(cfg_dir)), app_name.strip())
            if key in seen:
                continue
            seen.add(key)
            matches.append({
                "app_name": app_name.strip(),
                "runner": "sideload",
                "wine_prefix": str(_norm_prefix_path(wine_prefix)),
                "wine_version": wine_version if isinstance(wine_version, dict) else None,
                "config_dir": str(Path(cfg_dir).expanduser().resolve()),
                "library_path": str(sideload_path),
                "title": game.get("title"),
                "executable": (game.get("install") or {}).get("executable") if isinstance(game.get("install"), dict) else None,
            })

    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return None, "ambiguous_sideload_app"
    if errors:
        return None, "heroic_config_unreadable"
    return None, "sideload_app_not_found"


def proton_runner_for_prefix(prefix, config_dir=None):
    """Return the Heroic-configured Proton runner executable for a prefix.

    Only returns runners with Proton-compatible type/bin. Wine runners are not
    returned because OVLS launch currently uses ``proton run``. Read-only.
    """
    info = vortex_prefix_info(prefix, config_dir=config_dir)
    if not info:
        return None
    for game in info.get("games") or []:
        wine_version = game.get("wine_version")
        if not isinstance(wine_version, dict):
            continue
        bin_path = wine_version.get("bin")
        name = str(wine_version.get("name") or "")
        wtype = str(wine_version.get("type") or "").lower()
        if not isinstance(bin_path, str) or not bin_path.strip():
            continue
        bin_path = str(Path(bin_path).expanduser())
        is_proton = wtype == "proton" or "proton" in name.lower() or Path(bin_path).name == "proton"
        if not is_proton:
            continue
        if os.path.isfile(bin_path) and os.access(bin_path, os.X_OK):
            return bin_path
    return None