"""Read-only discovery of standalone Epic Games Launcher installations.

OVLS never modifies Epic Games Launcher data. This module reads:

* EGLv2 (the native Linux Epic Games Launcher Preview, ``.deb``/AppImage
  and community Flatpak repackagings): the append-only installations
  journal at ``<data-root>/installations.jsonl`` under
  ``$XDG_DATA_HOME/com.epicgames.eglv2`` (Flatpak:
  ``~/.var/app/<appid>/data/com.epicgames.eglv2``). The journal replays
  last-record-wins per ``installationId``; ``deleted: true`` removes an
  installation, incomplete records and DLC (``parentInstallationId``)
  are reported separately from base games.
* Legacy Windows Epic Games Launcher installed in a Steam compatdata
  Wine prefix: its own ``.item`` manifests under
  ``drive_c/ProgramData/Epic/EpicGamesLauncher/Data/Manifests/``.

Standalone Epic discovery belongs to the Steam Vortex environment
only. Heroic, Lutris and Bottles prefixes are never used as standalone
Epic sources, and callers must not run this discovery for a Vortex
prefix classified as heroic, lutris or bottles.

Both sources are normalized to the same record shape (catalog ids,
install path, launch executable when known). The managed-sync
section at the bottom of this module transfers standalone Epic games
to Vortex through the existing native ``.item``/``AppDataPath``
mechanism, owning only its own ``ovls-epic-*`` manifests; Heroic
managed generation stays in ``heroic_discovery`` untouched. All
functions are safe when Epic is not installed.
"""

import hashlib
import json
import os
import tempfile
from pathlib import Path

# Flatpak app ids whose sandbox data root contains com.epicgames.eglv2.
_FLATPAK_APP_IDS = ("com.epicgames.launcher", "com.epicgames.eglv2")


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


def _candidate_roots():
    """Yield ``(type, data_dir)`` for EGLv2 native and Flatpak installs.

    Both the XDG directory (when set) and the default ``~/.local/share``
    path are checked, because OVLS may run with a different environment
    than the Epic session that created the files. Duplicates skipped.
    """
    home = _home()
    xdg_data = os.environ.get("XDG_DATA_HOME")

    candidates = []
    if xdg_data:
        candidates.append(("native", Path(xdg_data).expanduser() / "com.epicgames.eglv2"))
    if home is not None:
        candidates.append(("native", home / ".local" / "share" / "com.epicgames.eglv2"))
        for app_id in _FLATPAK_APP_IDS:
            candidates.append(
                ("flatpak", home / ".var" / "app" / app_id / "data" / "com.epicgames.eglv2")
            )

    seen = set()
    for kind, data_dir in candidates:
        try:
            key = str(data_dir.resolve(strict=False))
        except (OSError, RuntimeError):
            key = str(data_dir)
        if key in seen:
            continue
        seen.add(key)
        yield kind, data_dir


def _epic_type(path):
    text = str(path).lower()
    if "/.var/app/" in text:
        return "flatpak"
    return "native"


def _build_install(kind, data_dir):
    data_dir = Path(data_dir).expanduser()
    return {
        "type": kind,
        "data_dir": str(data_dir),
        "journal_path": str(data_dir / "installations.jsonl"),
        "compatdata_dir": str(data_dir / "compat" / "compatdata"),
        "runtime_dir": str(data_dir / "compat" / "runtime"),
    }


def find_all_epic_installs(data_dir=None):
    """Return EGLv2 installations (native and/or Flatpak) as dicts.

    Each dict has ``type``, ``data_dir``, ``journal_path``,
    ``compatdata_dir`` and ``runtime_dir``. If ``data_dir`` is given,
    only that directory is inspected (for tests).
    """
    if data_dir is not None:
        path = Path(data_dir).expanduser()
        if not path.is_dir():
            return []
        return [_build_install(_epic_type(path), path)]

    installs = []
    for kind, root in _candidate_roots():
        if not root.is_dir():
            continue
        installs.append(_build_install(kind, root))
    return installs


def _replay_journal(path, errors=None):
    """Replay an EGLv2 installations journal.

    Returns ``(records, incomplete_count)`` where ``records`` maps
    installationId to the last complete record for it and
    ``incomplete_count`` counts installations whose *final* state is
    incomplete (never completed). Deleted lines remove their
    installation; an incomplete update of a previously complete
    installation keeps the previous complete record (update in
    progress) and does not count as incomplete.
    """
    records = {}
    incomplete_ids = set()
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        # The data root exists but EGLv2 has not written a journal yet
        # (fresh install): an empty library, not a read error.
        return records, 0
    except OSError as exc:
        if errors is not None:
            errors.append("epic: cannot read journal %s: %s" % (path, exc))
        return records, 0

    def apply_record(record):
        if not isinstance(record, dict):
            if errors is not None:
                errors.append("epic: journal line is not an object in %s" % (path,))
            return
        installation_id = record.get("installationId")
        if not installation_id:
            if errors is not None:
                errors.append("epic: journal record without installationId in %s" % (path,))
            return
        installation_id = str(installation_id)
        if record.get("deleted") is True:
            records.pop(installation_id, None)
            incomplete_ids.discard(installation_id)
            return
        if record.get("complete") is not True:
            if installation_id not in records:
                incomplete_ids.add(installation_id)
            return
        records[installation_id] = record
        incomplete_ids.discard(installation_id)

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except ValueError as exc:
            if errors is not None:
                errors.append("epic: invalid journal line in %s: %s" % (path, exc))
            continue
        if isinstance(parsed, dict) and isinstance(parsed.get("entries"), list):
            for entry in parsed["entries"]:
                apply_record(entry)
        elif (
            isinstance(parsed, dict)
            and "entries" in parsed
            and "installationId" not in parsed
        ):
            # Journal header ({"version":..,"writtenAt":..,"entries":<int>})
            # is metadata, not an installation record.
            continue
        else:
            apply_record(parsed)
    return records, len(incomplete_ids)


def _catalog_titles(install, errors=None):
    """Map catalog item id -> display title from EGLv2's catalog cache.

    EGLv2 caches store catalog data at
    ``<data-root>/cache/prod/catalog-cache.json`` with
    ``items.<itemId>.item.title``. A missing cache is not an error
    (fresh install); a corrupt one is reported and ignored.
    """
    cache_path = Path(install["data_dir"]) / "cache" / "prod" / "catalog-cache.json"
    if not cache_path.is_file():
        return {}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        if errors is not None:
            errors.append("epic: cannot read catalog cache %s: %s" % (cache_path, exc))
        return {}
    titles = {}
    items = data.get("items") if isinstance(data, dict) else None
    if isinstance(items, dict):
        for item_id, entry in items.items():
            item = entry.get("item") if isinstance(entry, dict) else None
            title = item.get("title") if isinstance(item, dict) else None
            if isinstance(title, str) and title.strip():
                titles[str(item_id)] = title.strip()
    return titles


def _normalize_eglv2_record(install, record, errors=None, catalog_titles=None):
    install_dir = record.get("dir")
    if install_dir is not None and not isinstance(install_dir, str):
        if errors is not None:
            errors.append(
                "epic: journal record %s has invalid dir" % (record.get("installationId"),)
            )
        install_dir = None
    artifact_id = record.get("artifactId")
    artifact_text = str(artifact_id) if artifact_id else None
    compatdata = None
    if artifact_text and "/" not in artifact_text and "\\" not in artifact_text and artifact_text not in (".", ".."):
        compatdata = str(Path(install["compatdata_dir"]) / artifact_text)
    egstore_dir = None
    if install_dir:
        candidate = Path(install_dir).expanduser() / ".egstore"
        if candidate.is_dir():
            egstore_dir = str(candidate)
    return {
        "source": "eglv2",
        "install_type": install["type"],
        "installation_id": str(record.get("installationId")),
        "artifact_id": artifact_text,
        "app_name": None,
        "catalog_namespace": record.get("namespace"),
        "catalog_item_id": record.get("itemId"),
        "title": (catalog_titles or {}).get(str(record.get("itemId"))),
        "linux_install_path": str(install_dir) if install_dir else None,
        "windows_install_path": None,
        "executable": record.get("launchExecutable") if isinstance(
            record.get("launchExecutable"), str
        ) else None,
        "platform": record.get("platform"),
        "prefix_path": compatdata,
        "wine_prefix": None,
        "manifest_path": None,
        "egstore_dir": egstore_dir,
        "raw": record,
    }


def _eglv2_records(install, errors=None):
    """Return (base games, DLC records, incomplete count) for one install."""
    records, incomplete = _replay_journal(install["journal_path"], errors)
    catalog_titles = _catalog_titles(install, errors) if records else {}
    games = []
    dlcs = []
    for record in records.values():
        normalized = _normalize_eglv2_record(install, record, errors, catalog_titles)
        if record.get("parentInstallationId"):
            normalized["parent_installation_id"] = str(record["parentInstallationId"])
            dlcs.append(normalized)
        else:
            games.append(normalized)
    return games, dlcs, incomplete


def list_eglv2_games(install, errors=None):
    """Return complete base games of one EGLv2 installation (read-only)."""
    games, _dlcs, _incomplete = _eglv2_records(install, errors)
    return games


def list_eglv2_dlcs(install, errors=None):
    """Return DLC records (``parentInstallationId`` set) of one installation."""
    _games, dlcs, _incomplete = _eglv2_records(install, errors)
    return dlcs


def _wine_prefix_root(candidate):
    """Wine prefix root (directory with drive_c/dosdevices) or None."""
    base = Path(candidate).expanduser()
    if (base / "drive_c").is_dir():
        return base
    if (base / "pfx" / "drive_c").is_dir():
        return base / "pfx"
    return None


def _host_path_in_prefix(candidate, windows_path):
    """Map a Windows path seen inside ``candidate`` back to its Linux path."""
    if not isinstance(windows_path, str) or not windows_path.strip():
        return None
    import re

    match = re.match(r"^([A-Za-z]):(?:[\\/]+(.*))?$", windows_path.strip())
    if not match:
        return None
    root = _wine_prefix_root(candidate)
    if root is None:
        return None
    drive = match.group(1).lower()
    tail = (match.group(2) or "").replace("\\", "/")
    link = root / "dosdevices" / ("%s:" % (drive,))
    try:
        if not link.is_symlink():
            return None
        target = Path(os.readlink(link))
    except OSError:
        return None
    if not target.is_absolute():
        target = link.parent / target
    try:
        target = target.resolve(strict=False)
    except (OSError, RuntimeError):
        pass
    return str(target / tail) if tail else str(target)


def _legacy_prefix_candidates():
    """Steam compatdata Wine prefix roots known to OVLS, deduplicated.

    Standalone Epic is a Steam-environment source only: Heroic, Lutris
    and Bottles prefixes are deliberately not enumerated here.
    """
    candidates = []
    seen = set()

    def add(prefix):
        if not prefix:
            return
        key = _resolved(prefix)
        if key in seen:
            return
        seen.add(key)
        candidates.append(str(Path(prefix).expanduser()))

    try:
        import steam as _steam

        for install in _steam.find_all_steam_roots():
            for library in _steam.read_library_folders(install["root"]):
                compatdata = Path(library) / "steamapps" / "compatdata"
                if compatdata.is_dir():
                    for entry in sorted(compatdata.iterdir(), key=lambda item: item.name):
                        if entry.is_dir():
                            add(entry)
    except Exception:
        pass

    return candidates


def _legacy_records(errors=None):
    """Return (games, incomplete_count, prefixes_with_manifests)."""
    games = []
    incomplete = 0
    prefixes_with_manifests = []
    for candidate in _legacy_prefix_candidates():
        root = _wine_prefix_root(candidate)
        if root is None:
            continue
        manifests_dir = (
            root / "drive_c" / "ProgramData" / "Epic" / "EpicGamesLauncher"
            / "Data" / "Manifests"
        )
        if not manifests_dir.is_dir():
            continue
        prefixes_with_manifests.append(candidate)
        for manifest_path in sorted(manifests_dir.glob("*.item"), key=lambda item: item.name):
            if manifest_path.is_symlink() or not manifest_path.is_file():
                continue
            try:
                data = json.loads(
                    manifest_path.read_text(encoding="utf-8", errors="replace")
                )
            except (OSError, ValueError) as exc:
                if errors is not None:
                    errors.append(
                        "epic: cannot read manifest %s: %s" % (manifest_path, exc)
                    )
                continue
            if not isinstance(data, dict):
                if errors is not None:
                    errors.append("epic: manifest is not an object: %s" % (manifest_path,))
                continue
            if data.get("bIsIncompleteInstall") is True:
                incomplete += 1
                continue
            install_location = data.get("InstallLocation")
            games.append(
                {
                    "source": "legacy",
                    "install_type": "legacy",
                    "installation_id": None,
                    "artifact_id": None,
                    "app_name": data.get("AppName"),
                    "catalog_namespace": data.get("CatalogNamespace"),
                    "catalog_item_id": data.get("CatalogItemId"),
                    "title": data.get("DisplayName"),
                    "linux_install_path": _host_path_in_prefix(candidate, install_location),
                    "windows_install_path": install_location,
                    "executable": data.get("LaunchExecutable"),
                    "platform": "Windows",
                    "prefix_path": candidate,
                    "wine_prefix": str(root),
                    "manifest_path": str(manifest_path),
                    "egstore_dir": None,
                    "raw": data,
                }
            )
    return games, incomplete, prefixes_with_manifests


def list_legacy_games(errors=None):
    """Return standalone-EGL games from legacy ``.item`` manifests (read-only)."""
    games, _incomplete, _prefixes = _legacy_records(errors)
    return games


def _epic_dedupe_key(game):
    def _norm(value):
        if value is None:
            return None
        text = str(value).strip().casefold()
        return text or None

    namespace = _norm(game.get("catalog_namespace"))
    item_id = _norm(game.get("catalog_item_id"))
    if namespace and item_id:
        return ("catalog", namespace, item_id)
    identity = (
        _norm(game.get("app_name"))
        or _norm(game.get("installation_id"))
        or _norm(game.get("artifact_id"))
        or _norm(game.get("linux_install_path"))
        or _norm(game.get("manifest_path"))
    )
    if identity:
        return ("identity", identity)
    # No stable identity at all: never collapse distinct records.
    return ("unique", id(game))


def _dedupe_games(games, errors=None):
    """Deduplicate normalized games in order, reporting skips in ``errors``."""
    deduped = []
    seen = set()
    for game in games:
        key = _epic_dedupe_key(game)
        if key in seen:
            if errors is not None:
                errors.append(
                    "epic: duplicate install %s from %s skipped" % (key, game["source"])
                )
            continue
        seen.add(key)
        deduped.append(game)
    return deduped


def list_epic_games(base_dir=None, errors=None):
    """Return all standalone Epic games (EGLv2 + legacy), deduplicated.

    EGLv2 records come first; a later legacy record with the same
    catalog identity is skipped and reported in ``errors`` when given.
    """
    collected = []
    for install in find_all_epic_installs(base_dir):
        collected.extend(list_eglv2_games(install, errors))
    legacy, _incomplete, _prefixes = _legacy_records(errors)
    collected.extend(legacy)
    return _dedupe_games(collected, errors)


def epic_status(base_dir=None):
    """Return a diagnostic status dict for standalone Epic (never raises)."""
    installs = find_all_epic_installs(base_dir)
    errors = []
    installations = []
    dlc_count = 0
    incomplete_count = 0
    collected = []
    for install in installs:
        games, dlcs, incomplete = _eglv2_records(install, errors)
        collected.extend(games)
        dlc_count += len(dlcs)
        incomplete_count += incomplete
        installations.append(
            {
                "type": install["type"],
                "data_dir": install["data_dir"],
                "journal_path": install["journal_path"],
                "game_count": len(games),
                "dlc_count": len(dlcs),
            }
        )
    legacy_games, legacy_incomplete, legacy_prefixes = _legacy_records(errors)
    collected.extend(legacy_games)
    incomplete_count += legacy_incomplete
    for prefix in legacy_prefixes:
        count = sum(1 for game in legacy_games if game["prefix_path"] == prefix)
        installations.append(
            {"type": "legacy", "prefix_path": prefix, "game_count": count}
        )

    games = _dedupe_games(collected, errors)
    found = bool(installs or legacy_games or legacy_prefixes)
    return {
        "found": found,
        "installations": installations,
        "game_count": len(games),
        "dlc_count": dlc_count,
        "incomplete_count": incomplete_count,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Managed standalone Epic sync (Steam Vortex environment only)
#
# Standalone Epic shares the physical AppDataPath/Manifests directory
# with the Heroic managed Epic path (Vortex reads exactly one
# AppDataPath), but ownership is fully separated: standalone files are
# named ``ovls-epic-<digest>.item`` where the digest is derived from
# the catalog namespace/item id, Heroic keeps ``<heroic_id>.item``.
# Neither cleanup ever removes the other source's files and no common
# keep-set is built. Callers must gate on the Steam Vortex
# environment (see diagnostics/extension_installer wrappers).
# ---------------------------------------------------------------------------

EPIC_LAUNCHER_KEY = r"Software\Epic Games\EpicGamesLauncher"
STANDALONE_MANIFEST_PREFIX = "ovls-epic-"


def _managed_dir(managed_dir=None):
    if managed_dir is not None:
        return Path(managed_dir)
    import desktop

    return desktop.data_home() / "ovls"


def _epic_root(managed_dir=None):
    return _managed_dir(managed_dir) / "epic"


def _standalone_manifest_name(catalog_namespace, catalog_item_id):
    key = "%s\x1f%s" % (
        str(catalog_namespace).strip().casefold(),
        str(catalog_item_id).strip().casefold(),
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return "%s%s.item" % (STANDALONE_MANIFEST_PREFIX, digest)


def _manifest_bytes(app_name, install_location, display_name, launch_executable,
                    catalog_namespace, catalog_item_id):
    """Serialize a standalone Epic ``.item`` manifest (Vortex schema)."""
    manifest = {
        "LaunchExecutable": launch_executable or "",
        "InstallLocation": install_location,
        "DisplayName": display_name,
        "AppName": app_name,
        "CatalogItemId": catalog_item_id or "",
        "CatalogNamespace": catalog_namespace or "",
    }
    return (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _write_bytes_atomic(path, data):
    """Write bytes atomically to ``path``, creating the parent dir."""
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


def _launch_executable(install_path, executable=None):
    """Explicit executable wins; else deterministic ``<dirname>.exe`` only.

    The dirname fallback is case-insensitive (live EGLv2 installs ship
    e.g. ``limbo.exe`` for a ``Limbo`` directory on a case-sensitive
    filesystem).
    """
    if isinstance(executable, str) and executable.strip():
        return executable.strip()
    install = Path(install_path)
    preferred = install / (install.name + ".exe")
    if preferred.is_file():
        return preferred.name
    wanted = (install.name + ".exe").casefold()
    try:
        for entry in install.iterdir():
            if entry.is_file() and entry.name.casefold() == wanted:
                return entry.name
    except OSError:
        pass
    return None


def _record_app_name(game):
    for key in ("app_name", "artifact_id"):
        value = game.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if value:
            return str(value).strip()
    return None


def sync_standalone_epic_games(prefix_path, games=None, managed_dir=None, cleanup=False):
    """Write standalone Epic ``.item`` manifests and the prefix ``AppDataPath``.

    ``games`` are normalized records from :func:`list_epic_games`
    (EGLv2 and/or legacy Steam-compatdata). Records without catalog
    ids, without an app identity, without an existing install
    directory mappable through the target prefix ``Z:`` drive, or
    without a resolvable launch executable are skipped with an error
    - identifiers are never invented. The legacy source-prefix
    Windows path is ignored; ``InstallLocation`` is always recomputed
    from the Linux install path through the target Vortex prefix.

    Returns ``{"epic": [...], "errors": [...], "cleanup": ..., "written": bool}``.
    """
    import filesystem
    import registry

    prefix = Path(prefix_path).expanduser().resolve()
    epic_root = _epic_root(managed_dir)
    manifests_dir = epic_root / "Manifests"
    z_root = filesystem.wine_z_root(str(prefix))
    results = []
    errors = []
    written = False
    seen = {}

    for game in games or []:
        if not isinstance(game, dict) or game.get("parent_installation_id"):
            continue
        source = game.get("source")
        namespace = game.get("catalog_namespace")
        item_id = game.get("catalog_item_id")
        app_name = _record_app_name(game)
        title = game.get("title") if isinstance(game.get("title"), str) else None
        display_name = (title.strip() if title and title.strip() else None) or app_name

        def _error(reason):
            errors.append(
                {
                    "source": source,
                    "app_name": app_name,
                    "title": display_name,
                    "reason": reason,
                }
            )

        if not (
            isinstance(namespace, str) and namespace.strip()
            and isinstance(item_id, str) and item_id.strip()
        ):
            _error("missing_epic_catalog_ids")
            continue
        namespace = namespace.strip()
        item_id = item_id.strip()
        if not app_name:
            _error("missing_epic_app_name")
            continue
        linux_install = game.get("linux_install_path")
        if not linux_install or not Path(linux_install).is_dir():
            _error("missing_epic_install_location")
            continue
        install_location = (
            filesystem.wine_path_from_host(Path(linux_install), z_root) if z_root else None
        )
        if not install_location:
            _error("missing_epic_install_location")
            continue
        launch = _launch_executable(Path(linux_install), executable=game.get("executable"))
        if not launch:
            _error("missing_epic_launch_executable")
            continue
        data = _manifest_bytes(
            app_name, install_location, display_name, launch, namespace, item_id
        )
        manifest_name = _standalone_manifest_name(namespace, item_id)
        if manifest_name in seen:
            if seen[manifest_name] != data:
                _error("conflicting_epic_catalog_ids")
            continue
        seen[manifest_name] = data
        manifest_path = manifests_dir / manifest_name
        if not (
            manifest_path.is_file()
            and not manifest_path.is_symlink()
            and manifest_path.read_bytes() == data
        ):
            _write_bytes_atomic(manifest_path, data)
            written = True
        results.append(
            {
                "source": source,
                "app_name": app_name,
                "title": display_name,
                "catalog_namespace": namespace,
                "catalog_item_id": item_id,
                "manifest": str(manifest_path),
                "app_data_path": None,
                "registry": None,
            }
        )

    registry_result = None
    app_data_path = None
    if results:
        app_data_path = (
            filesystem.wine_path_from_host(epic_root, z_root) if z_root is not None else None
        )
        if app_data_path:
            registry_result = registry.ensure_reg_values(
                prefix,
                EPIC_LAUNCHER_KEY,
                {"AppDataPath": app_data_path},
                managed_values={"AppDataPath": app_data_path},
            )
            if registry_result and registry_result.get("action") in ("created", "updated"):
                written = True
        for result in results:
            result["app_data_path"] = app_data_path
            result["registry"] = registry_result

    cleanup_result = None
    if cleanup:
        cleanup_result = cleanup_epic_games(
            prefix_path, games=games, managed_dir=managed_dir
        )
        if cleanup_result.get("epic_removed") or (
            cleanup_result.get("shared") or {}
        ).get("epic_appdata_path") == "removed":
            written = True
        for cleanup_error in cleanup_result.get("errors") or []:
            errors.append(
                {
                    "source": "standalone_epic_cleanup",
                    "app_name": None,
                    "title": cleanup_error.get("path"),
                    "reason": str(cleanup_error.get("reason")),
                }
            )
    return {
        "epic": results,
        "errors": errors,
        "cleanup": cleanup_result,
        "written": written,
    }


def cleanup_epic_games(prefix_path, games=None, managed_dir=None, dry_run=False):
    """Remove standalone Epic manifests no longer reported standalone.

    Only ``ovls-epic-*`` files whose filename digest matches the
    catalog ids inside the file are considered owned; Heroic files,
    foreign files and digest-mismatched files are never removed. The
    shared ``AppDataPath`` value is removed only when no ``.item``
    remains in the managed Manifests directory and the value still
    equals the managed path. Returns a result dict; never raises for
    a single failed removal.
    """
    import filesystem
    import registry

    prefix = Path(prefix_path).expanduser().resolve()
    epic_root = _epic_root(managed_dir)
    manifests_dir = epic_root / "Manifests"
    keep = set()
    for game in games or []:
        if not isinstance(game, dict):
            continue
        namespace = game.get("catalog_namespace")
        item_id = game.get("catalog_item_id")
        if (
            isinstance(namespace, str) and namespace.strip()
            and isinstance(item_id, str) and item_id.strip()
        ):
            keep.add(_standalone_manifest_name(namespace, item_id))

    result = {
        "epic_removed": [],
        "epic_kept": [],
        "epic_skipped_foreign": [],
        "shared": {},
        "errors": [],
    }
    if manifests_dir.is_dir():
        for path in sorted(manifests_dir.glob("*.item"), key=lambda item: item.name):
            if path.is_symlink() or not path.is_file():
                continue
            if not path.name.startswith(STANDALONE_MANIFEST_PREFIX):
                continue
            if path.name in keep:
                result["epic_kept"].append(str(path))
                continue
            # Ownership proof: filename digest must match catalog ids.
            try:
                data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                result["epic_skipped_foreign"].append(str(path))
                continue
            namespace = data.get("CatalogNamespace") if isinstance(data, dict) else None
            item_id = data.get("CatalogItemId") if isinstance(data, dict) else None
            if (
                not isinstance(namespace, str)
                or not isinstance(item_id, str)
                or _standalone_manifest_name(namespace, item_id) != path.name
            ):
                result["epic_skipped_foreign"].append(str(path))
                continue
            if dry_run:
                result["epic_removed"].append(str(path))
                continue
            try:
                path.unlink()
                result["epic_removed"].append(str(path))
            except OSError as exc:
                result["errors"].append({"path": str(path), "reason": str(exc)})

    if not dry_run:
        remaining = []
        if manifests_dir.is_dir():
            # Symlinked manifests also block shared-value removal: they
            # are never deleted here, so AppDataPath must stay while
            # any .item entry (file or link) remains in the directory.
            remaining = [
                path
                for path in manifests_dir.glob("*.item")
                if path.is_file() or path.is_symlink()
            ]
        if not remaining:
            z_root = filesystem.wine_z_root(str(prefix))
            expected = (
                filesystem.wine_path_from_host(epic_root, z_root)
                if z_root is not None
                else None
            )
            if expected:
                try:
                    reg = registry.remove_value(
                        prefix, EPIC_LAUNCHER_KEY, "AppDataPath", expected
                    )
                    result["shared"]["epic_appdata_path"] = reg.get("action")
                except Exception as exc:
                    result["errors"].append(
                        {"path": EPIC_LAUNCHER_KEY, "reason": str(exc)}
                    )
    return result


def purge_epic_data(prefix_path, managed_dir=None, dry_run=False):
    """Remove every standalone-owned Epic manifest (used by uninstall)."""
    result = cleanup_epic_games(
        prefix_path, games=[], managed_dir=managed_dir, dry_run=dry_run
    )
    if not dry_run:
        epic_root = _epic_root(managed_dir)
        for directory in (epic_root / "Manifests", epic_root):
            try:
                directory.rmdir()
            except OSError:
                pass
    return result
