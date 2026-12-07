"""Read-only discovery of Lutris installations, games and Wine prefixes.

OVLS never modifies Lutris. This module reads Lutris's SQLite database
(``pga.db``), its YAML game configurations and ``lutris.conf`` to report
installed games, their Wine prefixes and runners in diagnostics.

Lutris keeps a separate set of files for native and Flatpak installations:
native uses ``$XDG_CONFIG_HOME/lutris`` (deprecated) or ``$XDG_DATA_HOME/lutris``
for both configuration and data, Flatpak uses
``~/.var/app/net.lutris.Lutris/{config,data}/lutris``.

All functions are safe to call when Lutris is not installed: they return
empty results and never raise.
"""

import configparser
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import filesystem

_FLATPAK_ID = "net.lutris.Lutris"

# A key line inside a YAML mapping, e.g. ``  prefix: /games/pfx``.
_YAML_KEY_RE = re.compile(r"^([A-Za-z_][\w-]*):\s*(.*)$")

# Vortex markers. Lutris wine prefixes contain ``drive_c`` directly; some
# entries point at a compatdata-like directory with ``pfx`` inside.
_VORTEX_EXE_REL = Path("drive_c") / "Program Files" / "Vortex" / "Vortex.exe"
_VORTEX_USERS_REL = Path("drive_c") / "users"
_VORTEX_PFX_EXE_REL = Path("pfx") / _VORTEX_EXE_REL
_VORTEX_PFX_USERS_REL = Path("pfx") / _VORTEX_USERS_REL


def _home():
    try:
        return Path.home()
    except (KeyError, RuntimeError):
        return None


def _candidate_installs():
    """Yield ``(type, config_dir, data_dir)`` for native and Flatpak Lutris.

    Both the XDG directory (when set) and the default ``~/.local/share`` path are
    checked, because OVLS may run with a different environment than the Lutris
    session that created the files. Duplicate data directories are skipped.
    """
    home = _home()
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    xdg_data = os.environ.get("XDG_DATA_HOME")

    candidates = []
    if xdg_data:
        config = Path(xdg_config).expanduser() / "lutris" if xdg_config else None
        candidates.append(("native", config, Path(xdg_data).expanduser() / "lutris"))
    elif xdg_config and home is not None:
        # XDG_CONFIG_HOME alone still moves Lutris's config; its data stays
        # in the default ~/.local/share.
        candidates.append(
            ("native", Path(xdg_config).expanduser() / "lutris", home / ".local" / "share" / "lutris")
        )
    if home is not None:
        candidates.append(("native", home / ".config" / "lutris", home / ".local" / "share" / "lutris"))
        flatpak_root = home / ".var" / "app" / _FLATPAK_ID
        candidates.append(
            ("flatpak", flatpak_root / "config" / "lutris", flatpak_root / "data" / "lutris")
        )

    seen = set()
    for kind, config_dir, data_dir in candidates:
        if data_dir is None:
            continue
        try:
            key = str(data_dir.resolve(strict=False))
        except (OSError, RuntimeError):
            key = str(data_dir)
        if key in seen:
            continue
        seen.add(key)
        # Lutris 0.5.23 deprecates ~/.config/lutris and falls back to the data dir.
        effective_config = config_dir if config_dir is not None and config_dir.is_dir() else data_dir
        yield kind, effective_config, data_dir


def _lutris_type(path):
    text = str(path).lower()
    if _FLATPAK_ID.lower() in text or "/.var/app/" in text or "flatpak" in text:
        return "flatpak"
    return "native"


def _read_settings(config_file):
    """Return the ``[lutris]`` section of ``lutris.conf`` as a dict."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read([str(config_file)], encoding="utf-8")
    except (OSError, configparser.Error, UnicodeDecodeError):
        return {}
    if not parser.has_section("lutris"):
        return {}
    return {key: value for key, value in parser.items("lutris")}


def _build_install(kind, config_dir, data_dir):
    config_dir = Path(config_dir).expanduser()
    data_dir = Path(data_dir).expanduser()
    settings = _read_settings(config_dir / "lutris.conf")

    def pick(key, default):
        value = settings.get(key) or ""
        return Path(value).expanduser() if value else default

    cache_dir = os.environ.get("XDG_CACHE_HOME")
    cache_default = (
        Path(cache_dir).expanduser() / "lutris"
        if cache_dir
        else (_home() or Path("~")).expanduser() / ".cache" / "lutris"
    )
    return {
        "type": kind,
        "config_dir": str(config_dir),
        "data_dir": str(data_dir),
        "db_path": str(pick("pga_path", data_dir / "pga.db")),
        "config_file": str(config_dir / "lutris.conf"),
        "runner_dir": str(pick("runner_dir", data_dir / "runners")),
        "runtime_dir": str(pick("runtime_dir", data_dir / "runtime")),
        "cache_dir": str(pick("cache_dir", cache_default)),
    }


def find_all_lutris_installs(install_dir=None):
    """Return Lutris installations (native and/or Flatpak) as dicts.

    Each dict has ``type``, ``config_dir``, ``data_dir``, ``db_path``,
    ``config_file``, ``runner_dir``, ``runtime_dir`` and ``cache_dir``.
    If ``install_dir`` is given, only that directory is inspected (for tests).
    """
    if install_dir is not None:
        path = Path(install_dir).expanduser()
        if not path.is_dir():
            return []
        return [_build_install(_lutris_type(path), path, path)]

    installs = []
    for kind, config_dir, data_dir in _candidate_installs():
        if not data_dir.is_dir():
            continue
        installs.append(_build_install(kind, config_dir, data_dir))
    return installs


def _quoted_scalar(value):
    """Decode a quoted YAML scalar, ignoring a trailing inline comment."""
    if value[0] == "'":
        out = []
        index = 1
        while index < len(value):
            char = value[index]
            if char == "'":
                if index + 1 < len(value) and value[index + 1] == "'":
                    out.append("'")
                    index += 2
                    continue
                return "".join(out)
            out.append(char)
            index += 1
        return None  # unterminated
    for end in range(len(value), 1, -1):
        if value[end - 1] != '"':
            continue
        try:
            return json.loads(value[:end])
        except ValueError:
            continue
    return None


def _decode_scalar(value):
    """Decode a YAML scalar written by Lutris (``yaml.safe_dump``)."""
    value = value.strip()
    if not value:
        return None
    if value[0] in ("'", '"'):
        return _quoted_scalar(value)
    # Plain scalar: drop a trailing inline comment (" # ...").
    match = re.search(r"\s#", value)
    if match:
        value = value[: match.start()].rstrip()
    return value or None


def _read_game_config(path):
    """Extract the fields OVLS needs from a Lutris game YAML file.

    Lutris writes YAML with ``yaml.safe_dump``: block mappings with two-space
    indentation under each top-level section. OVLS only needs
    ``game.{prefix,exe,args,name}`` and ``wine.version``, so this reads exactly
    those keys instead of adding a YAML dependency. Multi-line scalars are
    skipped so their content cannot be mistaken for a key.

    Returns a dict with keys ``prefix``, ``exe``, ``args``, ``name`` and
    ``wine_version`` (all str or None). Never raises.
    """
    result = {
        "prefix": None,
        "exe": None,
        "args": None,
        "name": None,
        "wine_version": None,
        "custom_wine_path": None,
        "prelaunch_command": None,
    }
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return result

    section = None
    quote = None  # '"' or "'" while inside a multi-line quoted scalar
    block_indent = None  # indent of a "|" / ">" block scalar while inside it

    for raw in lines:
        line = raw.rstrip("\r\n")
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))

        if block_indent is not None:
            if not stripped or indent > block_indent:
                continue
            block_indent = None

        if quote is not None:
            # Continuation of a quoted scalar; look for its closing quote.
            escaped = False
            closes = False
            for char in line:
                if quote == '"':
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == '"':
                        closes = True
                elif char == "'":
                    closes = True
            if closes:
                quote = None
            continue

        if not stripped or stripped.startswith("#") or stripped in ("---", "..."):
            continue

        if indent == 0:
            match = _YAML_KEY_RE.match(line)
            if not match:
                section = None
                continue
            section = match.group(1)
            rest = match.group(2).strip()
            if rest.startswith('"') and not _quoted_closed(rest, '"'):
                quote = '"'
            elif rest.startswith("'") and not _quoted_closed(rest, "'"):
                quote = "'"
            elif rest in ("|", ">", "|-", ">-", "|+", ">+"):
                block_indent = indent
            continue

        if section not in ("game", "wine", "system") or indent < 2:
            continue
        match = _YAML_KEY_RE.match(line[indent:])
        if not match:
            continue
        key, rest = match.group(1), match.group(2).strip()
        pending = False
        if rest.startswith('"') and not _quoted_closed(rest, '"'):
            quote = '"'
            pending = True
        elif rest.startswith("'") and not _quoted_closed(rest, "'"):
            quote = "'"
            pending = True
        elif rest in ("|", ">", "|-", ">-", "|+", ">+"):
            block_indent = indent
            pending = True
        if pending:
            # Multi-line scalar: its first line is not a complete value.
            continue
        value = _decode_scalar(rest)
        if section == "system":
            # Tolerate hand-edited indentation for the one managed field.
            if key == "prelaunch_command":
                result["prelaunch_command"] = value
            continue
        if indent != 2:
            continue
        if section == "wine" and key == "version":
            result["wine_version"] = value
        elif section == "wine" and key == "custom_wine_path":
            result["custom_wine_path"] = value
        elif section == "game" and key in ("prefix", "exe", "args", "name"):
            result[key] = value
    return result


def _quoted_closed(text, quote):
    """True if a scalar that starts with ``quote`` is closed on the same line."""
    escaped = False
    for char in text[1:]:
        if quote == '"':
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                return True
        elif char == "'":
            # In YAML a doubled '' is an escaped quote, not the end.
            return text.endswith("'") and not text.endswith("''''")
    return False


def _expand_path(value, game_dir):
    """Expand ``$GAMEDIR``, ``~`` and env placeholders; None if unresolved."""
    if not value:
        return None
    text = str(value)
    if game_dir:
        text = text.replace("$GAMEDIR", str(game_dir))
    text = os.path.expanduser(os.path.expandvars(text))
    if "$" in text:
        return None
    return text


def _read_database(db_path):
    """Return ``(rows, error)`` for the installed games of ``pga.db``."""
    if not Path(db_path).is_file():
        return [], None
    uri = "file:%s?mode=ro" % urllib.parse.quote(str(Path(db_path)))
    columns = (
        "id", "name", "slug", "runner", "executable", "directory",
        "installed", "configpath", "service", "service_id",
    )
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=1)
        try:
            connection.row_factory = sqlite3.Row
            # Older Lutris databases may lack newer columns (service, ...).
            present = {
                row[1] for row in connection.execute("PRAGMA table_info(games)")
            }
            selected = ", ".join(name for name in columns if name in present)
            if "id" not in present:
                return [], None
            where = " WHERE installed = 1" if "installed" in present else ""
            rows = connection.execute(
                "SELECT %s FROM games%s ORDER BY id" % (selected, where)
            ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows], None
    except sqlite3.Error as exc:
        return [], "%s: %s" % (db_path, exc)


def _normalized_install_key(value):
    path = _normalized_install_path(value)
    return str(path) if path is not None else None


def game_config_path(config_dir, configpath):
    """Path of a Lutris game YAML, or None when ``configpath`` is not a plain name.

    ``configpath`` comes from ``pga.db``; an absolute value or ``..`` must not
    redirect reads or writes outside the ``games/`` directory.
    """
    name = str(configpath or "")
    if not name or name in (".", "..") or name != Path(name).name:
        return None
    if "/" in name or "\\" in name:
        return None
    return Path(config_dir) / "games" / (name + ".yml")


def _normalized_install_path(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return Path(value).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None


def _dedupe_key(game):
    # A store game is identified by its store id: it can share a Wine prefix
    # with the store launcher entry (for example an Epic game installed into
    # the Epic Games Store prefix), and merging by prefix would drop the game
    # from discovery.
    if game.get("service") and game.get("service_id"):
        return (game["service"], str(game["service_id"]))
    prefix = game.get("prefix")
    if prefix:
        try:
            return ("prefix", str(Path(prefix).resolve()))
        except OSError:
            return ("prefix", prefix)
    return (game.get("runner") or "", game.get("slug") or str(game.get("id")))


def list_lutris_games(install_dir=None, errors=None, conflicts=None, dedupe=True):
    """Return installed Lutris games from native and Flatpak installations.

    Each item is a dict with keys: id, title, slug, runner, install_path,
    prefix, executable, wine_version, custom_wine_path, service, service_id,
    configpath, source, config_dir, runner_dir, runtime_dir. Duplicate entries
    across installations are merged by resolved Wine prefix (or store id).
    Entries that describe the same store game with *different* install paths
    are a conflict: no record is returned for them, and the conflict is
    appended to ``conflicts`` when that list is given. Unreadable databases and
    configs are appended to ``errors`` when that list is given. Never raises.

    Everything is read from Lutris files on every call (no caching), so a
    changed runner or Proton/Wine version is reflected immediately. When no
    version is configured for a ``wine`` game, Lutris uses GE-Proton through
    umu and the entry carries the ``"ge-proton"`` sentinel.
    """
    collected = []
    for install in find_all_lutris_installs(install_dir):
        rows, error = _read_database(install["db_path"])
        if error and errors is not None:
            errors.append(error)
        runner_defaults = {}
        for row in rows:
            configpath = row.get("configpath")
            config = {}
            config_file = game_config_path(install["config_dir"], configpath) if configpath else None
            if config_file is not None:
                config = _read_game_config(config_file)
            runner = row.get("runner") or ""
            if runner and runner not in runner_defaults:
                runner_config = _read_game_config(
                    Path(install["config_dir"]) / "runners" / ("%s.yml" % runner)
                )
                runner_defaults[runner] = {
                    "wine_version": runner_config.get("wine_version"),
                    "custom_wine_path": runner_config.get("custom_wine_path"),
                }
            defaults = runner_defaults.get(runner) or {}
            wine_version = config.get("wine_version") or defaults.get("wine_version")
            if not wine_version and runner == "wine":
                # Lutris falls back to GE-Proton (Latest) when no version is configured.
                wine_version = "ge-proton"
            custom_wine_path = config.get("custom_wine_path") or defaults.get("custom_wine_path")
            game_dir = row.get("directory")
            prefix = _expand_path(config.get("prefix"), game_dir)
            executable = _expand_path(config.get("exe"), game_dir) or row.get("executable")
            if executable and game_dir and not os.path.isabs(executable):
                # Lutris joins a relative exe with the game directory.
                executable = os.path.join(game_dir, executable)
            game = {
                "id": row.get("id"),
                "title": row.get("name"),
                "slug": row.get("slug"),
                "runner": runner,
                "install_path": game_dir,
                "prefix": prefix,
                "executable": executable,
                "wine_version": wine_version,
                "custom_wine_path": custom_wine_path,
                "service": row.get("service"),
                "service_id": row.get("service_id"),
                "configpath": configpath,
                "source": install["type"],
                "config_dir": install["config_dir"],
                "data_dir": install["data_dir"],
                "db_path": install["db_path"],
                "runner_dir": install["runner_dir"],
                "runtime_dir": install["runtime_dir"],
            }
            collected.append(game)

    # A store game reported by two installations with different install paths
    # is a conflict: no record is returned for it, because choosing one path
    # would be a guess. Report it so it is not silent.
    store_groups = {}
    for game in collected:
        service = game.get("service")
        store_id = game.get("service_id")
        if not service or not store_id:
            continue
        store_groups.setdefault((service, str(store_id)), []).append(game)

    excluded = set()
    for key, entries in store_groups.items():
        paths = set()
        for entry in entries:
            normalized = _normalized_install_key(entry.get("install_path"))
            if normalized is not None:
                paths.add(normalized)
        if len(paths) < 2:
            continue
        if conflicts is not None:
            conflicts.append(
                {
                    "service": key[0],
                    "lutris_id": key[1],
                    "title": entries[0].get("title"),
                    "install_paths": sorted(paths),
                    "sources": sorted({str(e.get("source")) for e in entries}),
                }
            )
        excluded.update(id(entry) for entry in entries)

    if not dedupe:
        # Every installation's entry, for callers that manage each YAML file
        # separately (native and Flatpak have their own configs).
        return [game for game in collected if id(game) not in excluded]

    # Merge installations by key (resolved Wine prefix or store id).
    games = []
    seen = set()
    for game in collected:
        if id(game) in excluded:
            continue
        key = _dedupe_key(game)
        if key in seen:
            continue
        seen.add(key)
        games.append(game)
    return games


def lutris_status(install_dir=None):
    """Return a diagnostic status dict for Lutris (never raises)."""
    installs = find_all_lutris_installs(install_dir)
    if not installs:
        return {
            "found": False,
            "type": None,
            "installations": [],
            "game_count": 0,
            "by_runner": {},
            "wine_prefixes": 0,
            "errors": [],
        }

    errors = []
    games = list_lutris_games(install_dir, errors=errors)

    by_runner = {}
    for game in games:
        runner = game.get("runner") or "unknown"
        by_runner[runner] = by_runner.get(runner, 0) + 1

    installations = []
    for install in installs:
        rows, _error = _read_database(install["db_path"])
        installations.append(
            {
                "type": install["type"],
                "config_dir": install["config_dir"],
                "data_dir": install["data_dir"],
                "db_path": install["db_path"],
                "game_count": len(rows),
            }
        )

    types = [install["type"] for install in installs]
    return {
        "found": True,
        "type": "native" if "native" in types else types[0],
        "installations": installations,
        "game_count": len(games),
        "by_runner": by_runner,
        "wine_prefixes": sum(1 for game in games if game.get("prefix")),
        "errors": errors,
    }


def _resolved(path):
    try:
        return str(Path(path).expanduser().resolve())
    except (OSError, RuntimeError):
        return str(Path(path).expanduser())


def _vortex_wine_prefix(path):
    """Return the WINEPREFIX that contains Vortex under ``path``, or None.

    Lutris game prefixes are normally Wine prefixes (``drive_c`` directly),
    but an entry can point at a compatdata-like directory with ``pfx`` inside.
    """
    path = Path(path).expanduser()
    if (path / _VORTEX_USERS_REL).is_dir() and (path / _VORTEX_EXE_REL).is_file():
        return path
    if (path / _VORTEX_PFX_USERS_REL).is_dir() and (path / _VORTEX_PFX_EXE_REL).is_file():
        return path / "pfx"
    return None


def find_vortex_prefixes(install_dir=None):
    """Return Lutris wine prefixes that contain an installed Vortex.

    Reads Lutris native and/or Flatpak configuration (read-only), takes the
    Wine prefix of every installed wine game and keeps the ones that contain
    Vortex (``drive_c/users`` + ``Vortex.exe``, directly or under ``pfx``).
    Safe when Lutris is missing or configuration is broken.
    """
    found = []
    seen = set()
    for game in list_lutris_games(install_dir):
        prefix = game.get("prefix")
        if not isinstance(prefix, str) or not prefix.strip():
            continue
        try:
            if _vortex_wine_prefix(prefix) is None:
                continue
        except OSError:
            continue
        key = _resolved(prefix)
        if key in seen:
            continue
        seen.add(key)
        # The OVLS prefix is Lutris's game.prefix: OVLS expects <prefix>/pfx
        # (Lutris creates that symlink in its Wine prefixes).
        found.append(str(Path(prefix).expanduser()))
    return found


def vortex_prefix_info(prefix, install_dir=None):
    """Return Lutris metadata for a Vortex prefix, or None.

    Used for UI labels and for selecting the runner. Matches by resolved path
    against Wine prefixes from Lutris games. Read-only and safe when Lutris is
    missing.
    """
    target = _resolved(prefix)
    matches = []
    for game in list_lutris_games(install_dir, dedupe=False):
        wine_prefix = game.get("prefix")
        if not isinstance(wine_prefix, str) or not wine_prefix.strip():
            continue
        candidates = {_resolved(wine_prefix)}
        try:
            actual = _vortex_wine_prefix(wine_prefix)
        except OSError:
            actual = None
        if actual is not None:
            candidates.add(_resolved(actual))
        if target in candidates:
            matches.append(game)
    if not matches:
        return None
    return {
        "games": matches,
        "runners": sorted({g["wine_version"] for g in matches if g.get("wine_version")}),
        "sources": sorted({g["source"] for g in matches if g.get("source")}),
    }


def runner_display_name(prefix, install_dir=None):
    """Human-readable Wine/Proton runner for a Lutris prefix.

    A pinned version wins over Lutris's default; when several entries pin
    different versions, all are listed (native and Flatpak have separate
    configs). Shared by the installer and the Manager so both show the same.
    """
    try:
        info = vortex_prefix_info(prefix, install_dir) or {}
        runners = info.get("runners") or []
    except Exception:
        # Display-only helper: a broken Lutris config must not break the UI.
        runners = []
    concrete = [runner for runner in runners if runner and runner != "ge-proton"]
    if concrete:
        return ", ".join(concrete)
    if runners:
        return "GE-Proton (Latest)"
    return "Wine/Proton"


def _proton_search_dirs():
    dirs = []
    xdg_data = os.environ.get("XDG_DATA_HOME")
    if xdg_data:
        dirs.append(Path(xdg_data).expanduser() / "Steam" / "compatibilitytools.d")
    home = _home()
    if home is not None:
        dirs.append(home / ".local" / "share" / "Steam" / "compatibilitytools.d")
        # Flatpak Steam keeps its own compatibility tools.
        dirs.append(
            home / ".var" / "app" / "com.valvesoftware.Steam" / ".local"
            / "share" / "Steam" / "compatibilitytools.d"
        )
    return dirs


def _find_proton_dir(version, runner_dir=None):
    search = list(_proton_search_dirs())
    if runner_dir:
        # Proton/GE-Proton can be installed by Lutris itself.
        for kind in ("proton", "wine"):
            search.append(Path(runner_dir) / kind)
    for base in search:
        candidate = base / version
        if candidate.is_dir():
            return candidate
    return None


def _is_proton_version(version):
    text = str(version or "").lower()
    return text == "ge-proton" or "proton" in text


def runner_command(prefix, executable, arguments=None, install_dir=None):
    """Build the command Lutris would use to run ``executable`` in ``prefix``.

    Mirrors Lutris 0.5.23: the Wine version comes from the owning game's
    ``wine.version`` (already cascaded to Lutris's default ``ge-proton``),
    ``custom_wine_path`` is honoured for the ``custom`` version, and Proton
    versions run through ``umu-run`` with ``PROTONPATH``/``GAMEID``.
    Returns ``(cmd, env)``; raises ``ValueError`` when the runner is missing.
    When several Lutris entries share one prefix (native and Flatpak have
    separate configs), a pinned version wins over Lutris's default.
    """
    prefix = Path(prefix).expanduser()
    info = vortex_prefix_info(prefix, install_dir)
    if not info:
        raise ValueError(f"Lutris game not found for prefix: {prefix}")
    game = info["games"][0]
    # Entries can disagree (native and Flatpak have separate configs): a
    # pinned version is a deliberate choice and wins over the default.
    for candidate in info["games"]:
        if (candidate.get("wine_version") or "ge-proton") != "ge-proton":
            game = candidate
            break
    version = game.get("wine_version") or "ge-proton"
    env = os.environ.copy()
    # Lutris prefixes normally are WINEPREFIXes (drive_c inside); a
    # compatdata-like entry keeps the real WINEPREFIX in pfx/.
    env["WINEPREFIX"] = str(_vortex_wine_prefix(prefix) or prefix)
    env.setdefault("WINEARCH", "win64")
    args = [str(a) for a in (arguments or []) if str(a)]
    if args and args[0] == "--":
        args = args[1:]

    if _is_proton_version(version):
        umu = Path(game["runtime_dir"]) / "umu" / "umu-run"
        if not umu.is_file():
            raise ValueError(f"Lutris umu launcher not found: {umu}")
        if version == "ge-proton":
            env["PROTONPATH"] = "GE-Proton"
        else:
            proton_dir = _find_proton_dir(version, game.get("runner_dir"))
            if proton_dir is None:
                raise ValueError(f"Proton version not found for Lutris runner: {version}")
            env["PROTONPATH"] = str(proton_dir)
        # Explicit values: an inherited umu environment must not override
        # the runner OVLS selected for this prefix.
        env["GAMEID"] = "umu-default"
        env["PROTON_VERB"] = "waitforexitandrun"
        # Lutris gives Proton a Windows executable; this keeps the game drive
        # mapping correct (a Unix path logs "unable to use parent for game drive").
        return [str(umu), windows_path_in_prefix(prefix, executable), *args], env

    if version == "custom":
        wine = game.get("custom_wine_path")
    else:
        wine = Path(game["runner_dir"]) / "wine" / version / "bin" / "wine"
    if not wine or not Path(wine).is_file():
        raise ValueError(f"Lutris wine runner not found: {wine}")
    return [str(wine), str(executable), *args], env


# ---------------------------------------------------------------------------
# Discovery snapshot for the Vortex Extension
# ---------------------------------------------------------------------------

DISCOVERY_SCHEMA_VERSION = 1
DISCOVERY_SNAPSHOT_FILENAME = "lutris-discovery.json"
# Lutris service name -> Vortex store id used by game extensions.
SUPPORTED_SERVICES = {"gog": "gog", "egs": "epic"}


def _is_valid_store_id(value):
    if not isinstance(value, str):
        return False
    value = value.strip()
    if not value:
        return False
    if "/" in value or "\\" in value:
        return False
    if any(ord(ch) < 32 for ch in value):
        return False
    return True


def _skip_snapshot(errors, service, lutris_id, title, reason):
    errors.append(
        {
            "service": service,
            "lutris_id": lutris_id,
            "title": title,
            "reason": reason,
        }
    )


def _prefix_root(path):
    """Wine prefix root (the directory with drive_c/dosdevices) or None."""
    base = Path(path).expanduser()
    if (base / "drive_c").is_dir():
        return base
    if (base / "pfx" / "drive_c").is_dir():
        return base / "pfx"
    return None


_WINDOWS_DRIVE_RE = re.compile(r"^([A-Za-z]):(?:[\\/]+(.*))?$")


def host_path_in_prefix(prefix, windows_path):
    """Map a Windows path seen inside ``prefix`` back to its Linux path."""
    match = _WINDOWS_DRIVE_RE.match(str(windows_path or "").strip())
    if not match:
        return None
    root = _prefix_root(prefix)
    if root is None:
        return None
    drive = match.group(1).lower()
    tail = (match.group(2) or "").replace("\\", "/")
    link = root / "dosdevices" / f"{drive}:"
    try:
        if not link.is_symlink():
            return None
        target = Path(os.readlink(link))
        if not target.is_absolute():
            target = link.parent / target
        target = target.resolve(strict=False)
    except OSError:
        return None
    return target / tail if tail else target


def _epic_manifest_records(prefix):
    """Installed Epic games recorded in Epic Games Store ``.item`` manifests."""
    root = _prefix_root(prefix)
    if root is None:
        return []
    manifest_dir = (
        root / "drive_c" / "ProgramData" / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    )
    try:
        paths = sorted(manifest_dir.glob("*.item"))
    except OSError:
        return []
    records = []
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        location = data.get("InstallLocation")
        host = host_path_in_prefix(prefix, location) if location else None
        records.append(
            {
                "app_name": str(data.get("AppName") or "").casefold(),
                "catalog_id": str(data.get("CatalogItemId") or "").casefold(),
                "title": data.get("DisplayName"),
                "install_path": str(host) if host else None,
            }
        )
    return records


def _epic_install_path(game, current):
    """Resolve an Epic game folder from the manifests in its Wine prefix."""
    prefix = game.get("prefix")
    store_id = str(game.get("service_id") or "").strip().casefold()
    if not prefix or not store_id:
        return None
    for record in _epic_manifest_records(prefix):
        if store_id not in (record["app_name"], record["catalog_id"]):
            continue
        path = _normalized_install_path(record.get("install_path"))
        if path is not None and path.is_dir() and path != current:
            return path
    return None


# Store id -> resolver for games whose Lutris entry points at the store
# launcher prefix instead of the game folder. Extend per store when a
# reliable on-disk source of the real install path exists.
_STORE_PATH_RESOLVERS = {"egs": _epic_install_path}


def _store_install_path_needs_resolution(game, install_path):
    if install_path is None or not install_path.is_dir():
        return True
    prefix = game.get("prefix")
    if not prefix:
        return False
    try:
        return Path(prefix).expanduser().resolve(strict=False) == install_path
    except (OSError, RuntimeError, ValueError):
        return False


def build_discovery_snapshot(prefix_path, install_dir=None, now=None):
    """Build a Lutris discovery snapshot dict for the Vortex Extension.

    Reads installed Lutris games (native and Flatpak), keeps store games that
    Vortex game extensions support (GOG through ``gog``, Epic through ``egs``)
    and maps their install paths into the Windows view of ``prefix_path``
    through that prefix's ``z:`` drive. Steam games are left to Vortex's own
    Steam store. Safe when Lutris is missing or has no supported games: it
    returns a valid snapshot with empty lists instead of raising.
    """
    try:
        resolved_prefix = str(Path(prefix_path).expanduser().resolve(strict=True))
    except Exception:
        # Best-effort: the snapshot must be written even for a missing path.
        resolved_prefix = str(Path(prefix_path).expanduser()) if prefix_path else None
    snapshot = {
        "schema_version": DISCOVERY_SCHEMA_VERSION,
        "generated_at": (now or datetime.now(timezone.utc)).isoformat(),
        "prefix_path": resolved_prefix,
        "games": [],
        "errors": [],
    }
    z_root = filesystem.wine_z_root(prefix_path)
    conflicts = []
    try:
        games = list_lutris_games(install_dir, conflicts=conflicts)
    except Exception as exc:  # pragma: no cover - defensive
        snapshot["errors"].append(
            {
                "service": None,
                "lutris_id": None,
                "title": None,
                "reason": f"lutris_discovery_failed: {exc}",
            }
        )
        return snapshot

    for conflict in conflicts:
        snapshot["errors"].append(
            {
                "service": conflict.get("service"),
                "lutris_id": conflict.get("lutris_id"),
                "title": conflict.get("title"),
                "reason": "conflicting_install_path",
            }
        )

    for game in games:
        service = game.get("service") or ""
        store = SUPPORTED_SERVICES.get(service)
        if store is None:
            continue
        store_id = game.get("service_id")
        title = game.get("title")
        if not _is_valid_store_id(store_id):
            _skip_snapshot(snapshot["errors"], service, store_id, title, "invalid_store_id")
            continue
        store_id = store_id.strip()

        install_path = _normalized_install_path(game.get("install_path"))
        if _store_install_path_needs_resolution(game, install_path):
            resolved = _STORE_PATH_RESOLVERS.get(service, lambda *_: None)(game, install_path)
            if resolved is not None:
                install_path = resolved
        if install_path is None:
            _skip_snapshot(snapshot["errors"], service, store_id, title, "missing_install_path")
            continue
        if not install_path.exists() or not install_path.is_dir():
            _skip_snapshot(snapshot["errors"], service, store_id, title, "install_path_missing")
            continue

        prefix = game.get("prefix")
        try:
            if prefix and Path(prefix).expanduser().resolve(strict=False) == install_path:
                _skip_snapshot(snapshot["errors"], service, store_id, title, "install_path_is_wine_prefix")
                continue
        except (OSError, RuntimeError, ValueError):
            pass

        if z_root is None:
            _skip_snapshot(snapshot["errors"], service, store_id, title, "missing_z_mapping")
            continue
        windows_path = filesystem.wine_path_from_host(install_path, z_root)
        if not windows_path:
            _skip_snapshot(snapshot["errors"], service, store_id, title, "unmappable_windows_path")
            continue

        entry = {
            "service": service,
            "store": store,
            "lutris_id": store_id,
            "title": title if isinstance(title, str) and title.strip() else store_id,
            "source": game.get("source") if game.get("source") in ("native", "flatpak") else "unknown",
            "linux_install_path": str(install_path),
            "windows_install_path": windows_path,
        }
        executable = game.get("executable")
        if isinstance(executable, str) and executable.strip():
            entry["executable"] = executable.strip()
        snapshot["games"].append(entry)

    snapshot["games"].sort(key=lambda g: (g["store"], g["lutris_id"], g["linux_install_path"]))
    return snapshot


def snapshot_bytes(snapshot):
    """Serialize a snapshot dict as deterministic UTF-8 JSON bytes."""
    return (json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def semantic_snapshot(snapshot):
    """Return snapshot content without volatile fields for comparison."""
    if not isinstance(snapshot, dict):
        return None
    data = dict(snapshot)
    data.pop("generated_at", None)
    return data


# ---------------------------------------------------------------------------
# Minimal YAML field editing (managed fields only)
# ---------------------------------------------------------------------------

_SAFE_YAML_SCALAR_RE = re.compile(r"^[A-Za-z0-9_./~+@=-]+$")
# YAML 1.1 resolves these plain scalars to booleans, null or numbers.
_YAML_AMBIGUOUS_RE = re.compile(
    r"^(?:true|false|yes|no|on|off|null|~|[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)$",
    re.IGNORECASE,
)


def _yaml_scalar(value):
    text = str(value)
    if _SAFE_YAML_SCALAR_RE.match(text) and not _YAML_AMBIGUOUS_RE.match(text):
        return text
    return "'" + text.replace("'", "''") + "'"


def _write_bytes_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        mode = None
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


def _top_level_keys(lines):
    keys = []
    for line in lines:
        if not line or line.startswith((" ", "\t", "#")):
            continue
        match = _YAML_KEY_RE.match(line)
        if match:
            keys.append(match.group(1))
    return keys


def _backup_yaml_once(config_path):
    """Keep one recovery copy of a user YAML before OVLS edits it."""
    try:
        import desktop

        backup_dir = desktop.data_home() / "ovls" / "backups" / "lutris-yaml"
        backup_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(str(Path(config_path).resolve()).encode()).hexdigest()[:16]
        target = backup_dir / (digest + "-" + Path(config_path).name)
        if not target.exists():
            shutil.copy2(config_path, target)
    except OSError:
        pass


def set_yaml_field(config_path, section_name, field_name, value):
    """Set or remove a scalar field in a top-level YAML section.

    Only the target line is changed; all other lines are preserved, including
    CRLF line endings and the existing indentation. ``value=None`` removes the
    field. The edit is refused when the section has an inline value (appending
    a child would corrupt it) or when it would drop a top-level section.
    Returns True when the file changed.
    """
    config_path = Path(config_path)
    try:
        with config_path.open("r", encoding="utf-8", newline="") as handle:
            text = handle.read()
    except OSError:
        return False
    original_keys = _top_level_keys(text.splitlines())
    out = []
    section = None
    inserted = False
    changed = False
    seen_section = False
    field_re = re.compile(r"^(\s+)%s:\s*(.*)$" % re.escape(field_name))
    for line in text.splitlines():
        stripped = line.strip()
        top_level = bool(line) and not line.startswith((" ", "\t"))
        if top_level and not stripped.startswith("#"):
            if section == section_name and not inserted and value is not None:
                out.append("  %s: %s" % (field_name, _yaml_scalar(value)))
                inserted = True
                changed = True
            section = None
            match = _YAML_KEY_RE.match(line)
            if match:
                section = match.group(1)
                if section == section_name:
                    seen_section = True
                    if match.group(2).strip():
                        # Inline value (e.g. "system: {}"): never append children.
                        section = None
            out.append(line)
            continue
        if section == section_name:
            match = field_re.match(line)
            if match:
                if inserted:
                    # Duplicate keys: refuse to guess which one Lutris reads.
                    return False
                inserted = True
                if value is None:
                    changed = True
                    continue
                new_line = "%s%s: %s" % (match.group(1), field_name, _yaml_scalar(value))
                if new_line != line:
                    changed = True
                out.append(new_line)
                continue
        out.append(line)
    if section == section_name and not inserted and value is not None:
        out.append("  %s: %s" % (field_name, _yaml_scalar(value)))
        changed = True
    elif not seen_section and value is not None:
        out.append("%s:" % section_name)
        out.append("  %s: %s" % (field_name, _yaml_scalar(value)))
        changed = True
    if not changed:
        return False
    if not set(original_keys) <= set(_top_level_keys(out)):
        # Refuse a write that would drop a top-level section.
        return False
    newline = "\r\n" if "\r\n" in text else "\n"
    payload = newline.join(out)
    if text.endswith("\n") or not text:
        payload += newline
    _backup_yaml_once(config_path)
    try:
        _write_bytes_atomic(config_path, payload.encode("utf-8"))
    except OSError:
        return False
    return True


def windows_path_in_prefix(prefix, host_path):
    """Return the Windows view of ``host_path`` through the prefix drives.

    Lutris passes Windows executables to Wine/Proton; OVLS does the same for
    Lutris launches so Proton maps the right game drive. Falls back to the
    input when no drive matches.
    """
    wine_prefix = _vortex_wine_prefix(prefix) or Path(prefix).expanduser()
    try:
        resolved = Path(host_path).expanduser().resolve()
    except (OSError, RuntimeError):
        return str(host_path)
    best = None
    try:
        entries = list((wine_prefix / "dosdevices").iterdir())
    except OSError:
        entries = []
    for entry in entries:
        if len(entry.name) != 2 or entry.name[1] != ":":
            continue
        try:
            if not entry.is_symlink():
                continue
            target = Path(os.readlink(entry))
            if not target.is_absolute():
                target = entry.parent / target
            target = target.resolve(strict=False)
            relative = resolved.relative_to(target)
        except (OSError, RuntimeError, ValueError):
            continue
        if best is None or len(str(target)) > len(str(best[0])):
            best = (target, entry.name[0].upper(), relative)
    if best is None:
        return str(host_path)
    _target, drive, relative = best
    suffix = str(relative).replace("/", "\\")
    return f"{drive}:\\{suffix}" if suffix != "." else f"{drive}:\\"
