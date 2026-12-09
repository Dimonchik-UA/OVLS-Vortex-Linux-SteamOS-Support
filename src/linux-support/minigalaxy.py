"""Read-only discovery and managed sync of standalone Minigalaxy games.

OVLS never modifies Minigalaxy data. Discovery reads only
Minigalaxy's own configuration and game directories:

* Native Minigalaxy (distro package/.deb/AUR/pipx/source): config at
  ``$XDG_CONFIG_HOME/minigalaxy/config.json`` (default
  ``~/.config/minigalaxy/``); the games directory is the
  ``install_dir`` value from that config (default ``~/GOG Games``).
* Flatpak Minigalaxy (``io.github.sharkwouter.Minigalaxy``): the same
  XDG layout inside the sandbox at
  ``~/.var/app/io.github.sharkwouter.Minigalaxy/config/minigalaxy/``;
  its manifest maps the host ``~/GOG Games`` directory into the
  sandbox, which is also the default install directory.

Installed games are the first-level subdirectories of the install
directory carrying Minigalaxy/GOG markers: Linux games have a
``gameinfo`` file (name on line 1, numeric game id on line 5),
Windows games have ``goggame-<id>.info`` JSON (``gameId``,
``rootGameId``, ``name``, ``playTasks``); DLC entries point at a
different ``rootGameId`` and are reported separately. No filesystem
scan outside the configured install directory is performed.

Standalone Minigalaxy belongs to the Steam Vortex environment only;
Heroic is never used as a data source. The managed-sync section at
the bottom transfers games to Vortex through the existing native
GOG registry mechanism, owning only its own
``ovls-minigalaxy-*`` registry sections. All functions are safe when
Minigalaxy is not installed.
"""

import json
import os
import re
from pathlib import Path

_FLATPAK_APP_IDS = ("io.github.sharkwouter.Minigalaxy",)
_GOGGAME_INFO_RE = re.compile(r"^goggame-([0-9]*)\.info$")


def _home():
    try:
        return Path.home()
    except (KeyError, RuntimeError):
        return None


def _resolved(value):
    try:
        return str(Path(value).expanduser().resolve())
    except (OSError, RuntimeError):
        return str(Path(value).expanduser())


def _default_install_dir():
    home = _home()
    return (home / "GOG Games") if home is not None else Path("GOG Games")


def _candidate_roots():
    """Yield ``(type, config_dir)`` for native and Flatpak installs."""
    home = _home()
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    candidates = []
    if xdg_config:
        candidates.append(("native", Path(xdg_config).expanduser() / "minigalaxy"))
    if home is not None:
        candidates.append(("native", home / ".config" / "minigalaxy"))
        for app_id in _FLATPAK_APP_IDS:
            candidates.append(
                ("flatpak", home / ".var" / "app" / app_id / "config" / "minigalaxy")
            )

    seen = set()
    for kind, config_dir in candidates:
        try:
            key = str(config_dir.resolve(strict=False))
        except (OSError, RuntimeError):
            key = str(config_dir)
        if key in seen:
            continue
        seen.add(key)
        yield kind, config_dir


def _minigalaxy_type(path):
    if "/.var/app/" in str(path).lower():
        return "flatpak"
    return "native"


def _read_install_dir(config_dir, errors=None):
    """Return the configured games directory for one Minigalaxy config."""
    config_path = Path(config_dir).expanduser() / "config.json"
    if not config_path.is_file():
        return _default_install_dir()
    try:
        data = json.loads(config_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        if errors is not None:
            errors.append("minigalaxy: cannot read config %s: %s" % (config_path, exc))
        return _default_install_dir()
    if not isinstance(data, dict):
        if errors is not None:
            errors.append("minigalaxy: config is not an object: %s" % (config_path,))
        return _default_install_dir()
    value = data.get("install_dir")
    if isinstance(value, str) and value.strip():
        path = Path(value.strip()).expanduser()
        if not path.is_absolute():
            home = _home()
            path = (home / path) if home is not None else path
        return path
    return _default_install_dir()


def _build_install(kind, config_dir, errors=None):
    config_dir = Path(config_dir).expanduser()
    return {
        "type": kind,
        "config_dir": str(config_dir),
        "config_path": str(config_dir / "config.json"),
        "install_dir": str(_read_install_dir(config_dir, errors)),
    }


def find_all_minigalaxy_installs(config_dir=None, errors=None):
    """Return Minigalaxy installations (native and/or Flatpak) as dicts.

    Each dict has ``type``, ``config_dir``, ``config_path`` and
    ``install_dir``. If ``config_dir`` is given, only that directory
    is inspected (for tests). Config read errors are appended to
    ``errors`` when given (default install directory is used then).
    """
    if config_dir is not None:
        path = Path(config_dir).expanduser()
        if not path.is_dir():
            return []
        return [_build_install(_minigalaxy_type(path), path, errors)]

    installs = []
    for kind, root in _candidate_roots():
        if not root.is_dir():
            continue
        installs.append(_build_install(kind, root, errors))
    return installs


def _base_record(install, subdir, marker_path, raw):
    return {
        "source": "minigalaxy",
        "install_type": install["type"],
        "game_id": None,
        "title": None,
        "linux_install_path": str(subdir),
        "platform": None,
        "executable": None,
        "marker_path": str(marker_path),
        "config_path": install["config_path"],
        "install_dir_root": install["install_dir"],
        "raw": raw,
    }


def _parse_gameinfo(install, subdir, errors):
    """Return (record, invalid_count) for a gameinfo marker, or (None, 1)."""
    marker = subdir / "gameinfo"
    record = _base_record(install, subdir, marker, None)
    try:
        lines = marker.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        if errors is not None:
            errors.append("minigalaxy: cannot read %s: %s" % (marker, exc))
        return None, 1
    name = lines[0].strip() if lines else ""
    raw_id = lines[4].strip() if len(lines) > 4 else ""
    try:
        game_id = int(raw_id)
    except (TypeError, ValueError):
        game_id = None
    if not name or game_id is None:
        if errors is not None:
            errors.append("minigalaxy: invalid gameinfo %s" % (marker,))
        return None, 1
    record.update(
        {
            "game_id": str(game_id),
            "title": name,
            "platform": "Linux",
            "executable": "start.sh" if (subdir / "start.sh").is_file() else None,
            "raw": {"name": name, "game_id": game_id},
        }
    )
    return record, 0


def _parse_goggame_info(install, subdir, info_path, errors):
    """Return (record, is_dlc, invalid_count) for one goggame info file."""
    try:
        data = json.loads(info_path.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError) as exc:
        if errors is not None:
            errors.append("minigalaxy: cannot read %s: %s" % (info_path, exc))
        return None, False, 1
    if not isinstance(data, dict):
        if errors is not None:
            errors.append("minigalaxy: goggame info is not an object: %s" % (info_path,))
        return None, False, 1
    play_tasks = data.get("playTasks")
    if not isinstance(play_tasks, list) or not play_tasks:
        if errors is not None:
            errors.append("minigalaxy: goggame info without playTasks: %s" % (info_path,))
        return None, False, 1
    try:
        game_id = int(data.get("gameId"))
    except (TypeError, ValueError):
        if errors is not None:
            errors.append("minigalaxy: goggame info without numeric gameId: %s" % (info_path,))
        return None, False, 1
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        if errors is not None:
            errors.append("minigalaxy: goggame info without name: %s" % (info_path,))
        return None, False, 1
    try:
        root_id = int(data.get("rootGameId"))
    except (TypeError, ValueError):
        root_id = game_id
    executable = None
    for task in play_tasks:
        if isinstance(task, dict) and task.get("isPrimary") and isinstance(task.get("path"), str):
            executable = task["path"]
            break
    record = _base_record(install, subdir, info_path, data)
    record.update(
        {
            "game_id": str(game_id),
            "title": name.strip(),
            "platform": "Windows",
            "executable": executable,
        }
    )
    is_dlc = root_id != game_id
    if is_dlc:
        record["root_game_id"] = str(root_id)
    return record, is_dlc, 0


def _minigalaxy_records(install, errors=None):
    """Return (base games, DLC records, invalid count) for one install."""
    games = []
    dlcs = []
    invalid = 0
    install_dir = Path(install["install_dir"]).expanduser()
    if not install_dir.is_dir():
        return games, dlcs, invalid
    try:
        subdirs = sorted(
            (entry for entry in install_dir.iterdir() if entry.is_dir()),
            key=lambda item: item.name,
        )
    except OSError as exc:
        if errors is not None:
            errors.append("minigalaxy: cannot list %s: %s" % (install_dir, exc))
        return games, dlcs, invalid
    for subdir in subdirs:
        gameinfo = subdir / "gameinfo"
        if gameinfo.is_file() and not gameinfo.is_symlink():
            record, bad = _parse_gameinfo(install, subdir, errors)
            invalid += bad
            if record is not None:
                games.append(record)
            continue
        try:
            info_files = sorted(subdir.glob("goggame-*.info"), key=lambda item: item.name)
        except OSError:
            continue
        for info_path in info_files:
            if info_path.is_symlink() or not info_path.is_file():
                continue
            if not _GOGGAME_INFO_RE.match(info_path.name):
                continue
            record, is_dlc, bad = _parse_goggame_info(install, subdir, info_path, errors)
            invalid += bad
            if record is None:
                continue
            if is_dlc:
                dlcs.append(record)
            else:
                games.append(record)
    return games, dlcs, invalid


def list_minigalaxy_games(install, errors=None):
    """Return base games of one Minigalaxy installation (read-only)."""
    games, _dlcs, _invalid = _minigalaxy_records(install, errors)
    return games


def list_minigalaxy_dlcs(install, errors=None):
    """Return DLC records (``rootGameId`` differs) of one installation."""
    _games, dlcs, _invalid = _minigalaxy_records(install, errors)
    return dlcs


def _dedupe_games(games, errors=None):
    """Deduplicate by game id; conflicting paths keep the first record."""
    deduped = []
    seen = {}
    for game in games:
        game_id = str(game.get("game_id"))
        if game_id in seen:
            if _resolved(game.get("linux_install_path")) != _resolved(
                seen[game_id].get("linux_install_path")
            ) and errors is not None:
                errors.append(
                    "minigalaxy: duplicate install %s from %s skipped"
                    % (game_id, game.get("install_type"))
                )
            continue
        seen[game_id] = game
        deduped.append(game)
    return deduped


def list_all_minigalaxy_games(errors=None):
    """Return all standalone Minigalaxy base games, deduplicated."""
    collected = []
    for install in find_all_minigalaxy_installs(errors=errors):
        base, _dlcs, _invalid = _minigalaxy_records(install, errors)
        collected.extend(base)
    return _dedupe_games(collected, errors)


def minigalaxy_status():
    """Return a diagnostic status dict for standalone Minigalaxy (never raises)."""
    errors = []
    installs = find_all_minigalaxy_installs(errors=errors)
    installations = []
    dlc_count = 0
    incomplete_count = 0
    collected = []
    for install in installs:
        games, dlcs, invalid = _minigalaxy_records(install, errors)
        collected.extend(games)
        dlc_count += len(dlcs)
        incomplete_count += invalid
        installations.append(
            {
                "type": install["type"],
                "config_path": install["config_path"],
                "install_dir": install["install_dir"],
                "game_count": len(games),
                "dlc_count": len(dlcs),
            }
        )
    games = _dedupe_games(collected, errors)
    return {
        "found": bool(installs),
        "installations": installations,
        "game_count": len(games),
        "dlc_count": dlc_count,
        "incomplete_count": incomplete_count,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Managed standalone Minigalaxy sync (Steam Vortex environment only)
#
# Vortex reads exactly one GOG client path plus the Games registry
# key in the target prefix, so standalone sections share the prefix
# registry with Heroic managed GOG. Ownership is fully separated:
# standalone sections are ``Games\ovls-minigalaxy-<id>`` carrying
# ``ovlsManaged=minigalaxy``; Heroic keeps ``Games\ovls-<id>`` with
# ``ovlsManaged=1``. Neither cleanup removes the other source's
# sections and no common keep-set is built. Callers must gate on the
# Steam Vortex environment (see diagnostics/extension_installer).
# ---------------------------------------------------------------------------

GOG_GAMES_KEY = r"Software\Wow6432Node\GOG.com\Games"
GOG_CLIENT_KEY = r"Software\Wow6432Node\GOG.com\GalaxyClient\paths"
MANAGED_MARKER_NAME = "ovlsManaged"
STANDALONE_MARKER_VALUE = "minigalaxy"
STANDALONE_SECTION_PREFIX = "ovls-minigalaxy-"


def _managed_dir(managed_dir=None):
    if managed_dir is not None:
        return Path(managed_dir)
    import desktop

    return desktop.data_home() / "ovls"


def _gog_root(managed_dir=None):
    return _managed_dir(managed_dir) / "gog"


def _section_for(game_id):
    return "%s\\%s%s" % (GOG_GAMES_KEY, STANDALONE_SECTION_PREFIX, game_id)


def _game_id_of(game):
    value = game.get("game_id") if isinstance(game, dict) else None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip().isdigit():
        return value.strip()
    return None


def sync_minigalaxy_games(prefix_path, games=None, managed_dir=None, cleanup=False):
    """Write standalone Minigalaxy managed GOG registry entries.

    ``games`` are normalized records from :func:`list_all_minigalaxy_games`.
    Records without a numeric game id or without an existing install
    directory mappable through the target prefix ``Z:`` drive are
    skipped with an error; identifiers are never invented. Returns
    ``{"gog": [...], "client": ..., "errors": [...], "cleanup": ..., "written": bool}``.
    """
    import filesystem
    import registry

    prefix = Path(prefix_path).expanduser().resolve()
    gog_root = _gog_root(managed_dir)
    z_root = filesystem.wine_z_root(str(prefix))
    results = []
    errors = []
    written = False
    seen = {}
    client_reg = None
    client_path = filesystem.wine_path_from_host(gog_root, z_root) if z_root else None

    def _ensure_client():
        nonlocal client_reg, written
        if client_reg is not None or not client_path:
            return
        client_reg = registry.ensure_reg_values(
            prefix,
            GOG_CLIENT_KEY,
            {"client": client_path},
            managed_values={"client": client_path},
        )
        if client_reg and client_reg.get("action") in ("created", "updated"):
            written = True

    for game in games or []:
        if not isinstance(game, dict):
            continue
        root_game_id = game.get("root_game_id")
        game_id = _game_id_of(game)
        if root_game_id and str(root_game_id) != game_id:
            continue
        title_value = game.get("title") if isinstance(game.get("title"), str) else None
        linux_install = game.get("linux_install_path")
        title = (title_value.strip() if title_value and title_value.strip() else None) or (
            Path(linux_install).name if linux_install else None
        ) or game_id

        def _error(reason):
            errors.append(
                {
                    "source": "minigalaxy",
                    "game_id": game_id,
                    "title": title,
                    "reason": reason,
                }
            )

        if not game_id:
            _error("missing_gog_game_id")
            continue
        if game_id in seen:
            if _resolved(linux_install) != seen[game_id]:
                _error("conflicting_gog_game_id")
            continue
        seen[game_id] = _resolved(linux_install) if linux_install else None
        if not linux_install or not Path(linux_install).is_dir():
            _error("missing_gog_install_location")
            continue
        install_location = (
            filesystem.wine_path_from_host(Path(linux_install), z_root) if z_root else None
        )
        if not install_location:
            _error("missing_gog_install_location")
            continue
        managed_section = _section_for(game_id)
        duplicates = [
            key
            for key in registry.find_sections_with_value(
                prefix, GOG_GAMES_KEY, "gameID", game_id
            )
            if key.casefold() != managed_section.casefold()
        ]
        if duplicates:
            results.append(
                {
                    "runner": "gog",
                    "source": "minigalaxy",
                    "game_id": game_id,
                    "title": title,
                    "status": "skipped_duplicate_game_id",
                    "existing_sections": duplicates,
                    "registry": None,
                }
            )
            continue
        existing = registry.read_section_values(prefix, managed_section)
        if existing is not None:
            current = {name.lower(): value for name, value in existing.items()}
            owned = (
                current.get(MANAGED_MARKER_NAME.lower()) == STANDALONE_MARKER_VALUE
                or current.get("gameid") == game_id
            )
            if not owned:
                results.append(
                    {
                        "runner": "gog",
                        "source": "minigalaxy",
                        "game_id": game_id,
                        "title": title,
                        "status": "skipped_unowned_section",
                        "existing_sections": [managed_section],
                        "registry": None,
                    }
                )
                continue
        _ensure_client()
        values = {
            "gameID": game_id,
            "path": install_location,
            "startMenu": title,
            MANAGED_MARKER_NAME: STANDALONE_MARKER_VALUE,
        }
        reg = registry.ensure_reg_values(prefix, managed_section, values)
        if reg and reg.get("action") in ("created", "updated"):
            written = True
        results.append(
            {
                "runner": "gog",
                "source": "minigalaxy",
                "game_id": game_id,
                "title": title,
                "section": managed_section,
                "registry": reg,
            }
        )

    cleanup_result = None
    if cleanup:
        cleanup_result = cleanup_minigalaxy_games(
            prefix_path, games=games, managed_dir=managed_dir
        )
        if cleanup_result.get("gog_removed") or (
            (cleanup_result.get("shared") or {}).get("gog_client") == "removed"
        ):
            written = True
        for cleanup_error in cleanup_result.get("errors") or []:
            errors.append(
                {
                    "source": "minigalaxy_cleanup",
                    "game_id": None,
                    "title": cleanup_error.get("section"),
                    "reason": str(cleanup_error.get("reason")),
                }
            )
    return {
        "gog": results,
        "client": client_reg,
        "errors": errors,
        "cleanup": cleanup_result,
        "written": written,
    }


def cleanup_minigalaxy_games(prefix_path, games=None, managed_dir=None, dry_run=False):
    """Remove standalone Minigalaxy registry sections no longer reported.

    Only sections carrying the standalone marker value are owned;
    Heroic sections (marker value ``1``) and foreign sections are
    never removed. The shared ``client`` value is removed only when
    no standalone and no Heroic managed GOG section remains and the
    value still equals the managed path.
    """
    import filesystem
    import registry

    prefix = Path(prefix_path).expanduser().resolve()
    keep = set()
    for game in games or []:
        game_id = _game_id_of(game) if isinstance(game, dict) else None
        if game_id:
            keep.add(game_id)

    result = {"gog_removed": [], "gog_kept": [], "shared": {}, "errors": []}
    owned_sections = registry.find_sections_with_value(
        prefix, GOG_GAMES_KEY, MANAGED_MARKER_NAME, STANDALONE_MARKER_VALUE
    )
    for key in owned_sections:
        suffix = key.rsplit("\\", 1)[-1]
        if not suffix.casefold().startswith(STANDALONE_SECTION_PREFIX.casefold()):
            result["gog_kept"].append(key)
            continue
        game_id = suffix[len(STANDALONE_SECTION_PREFIX):]
        if not game_id or game_id in keep:
            result["gog_kept"].append(key)
            continue
        try:
            reg = registry.remove_section(
                prefix,
                key,
                dry_run=dry_run,
                require_values={
                    "gameID": game_id,
                    MANAGED_MARKER_NAME: STANDALONE_MARKER_VALUE,
                },
            )
        except registry.RegistryError as exc:
            result["errors"].append({"section": key, "reason": str(exc)})
            continue
        if reg.get("removed") or reg.get("status") == "would_remove":
            result["gog_removed"].append(key)
        else:
            result["gog_kept"].append(key)

    if not dry_run:
        remaining_standalone = registry.find_sections_with_value(
            prefix, GOG_GAMES_KEY, MANAGED_MARKER_NAME, STANDALONE_MARKER_VALUE
        )
        remaining_heroic = registry.find_sections_with_value(
            prefix, GOG_GAMES_KEY, MANAGED_MARKER_NAME, "1"
        )
        if not remaining_standalone and not remaining_heroic:
            z_root = filesystem.wine_z_root(str(prefix))
            expected = (
                filesystem.wine_path_from_host(_gog_root(managed_dir), z_root)
                if z_root is not None
                else None
            )
            if expected:
                try:
                    reg = registry.remove_value(
                        prefix, GOG_CLIENT_KEY, "client", expected
                    )
                    result["shared"]["gog_client"] = reg.get("action")
                except Exception as exc:
                    result["errors"].append(
                        {"section": GOG_CLIENT_KEY, "reason": str(exc)}
                    )
    return result


def purge_minigalaxy_data(prefix_path, managed_dir=None, dry_run=False):
    """Remove every standalone Minigalaxy registry section (uninstall)."""
    result = cleanup_minigalaxy_games(
        prefix_path, games=[], managed_dir=managed_dir, dry_run=dry_run
    )
    if not dry_run:
        try:
            _gog_root(managed_dir).rmdir()
        except OSError:
            pass
    return result
