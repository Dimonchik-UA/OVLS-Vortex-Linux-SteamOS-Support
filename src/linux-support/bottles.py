"""Read-only discovery of Bottles installations, bottles and games.

OVLS never modifies Bottles. This module reads Bottles' own data files
to report classic bottles (``bottle.yml``) and UMU games (``game.yml``),
their Wine prefixes and runners in diagnostics.

Bottles keeps both data models under one base directory
(``$XDG_DATA_HOME/bottles``; Flatpak: ``~/.var/app/com.usebottles.bottles/
data/bottles``): classic bottles in ``bottles/<name>/bottle.yml`` and UMU
games in ``umu/games/<uuid>/game.yml``, plus a shared ``library.yml``.
Bottles writes these files as YAML; OVLS reads the fields it needs with a
small subset parser instead of adding a YAML dependency (same approach
as ``lutris.py``).

All functions are safe to call when Bottles is not installed: they return
empty results and never raise.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import filesystem

_FLATPAK_ID = "com.usebottles.bottles"

_KEY_RE = re.compile(r"^(.+?):(?:\s+(.*))?$")
_INT_RE = re.compile(r"^-?\d+$")
_WIN_DRIVE_RE = re.compile(r"^([A-Za-z]):[\\/]")


def _home():
    try:
        return Path.home()
    except (KeyError, RuntimeError):
        return None


def _candidate_bases():
    """Yield ``(type, base_dir)`` for native and Flatpak Bottles.

    Both the XDG directory (when set) and the default ``~/.local/share``
    path are checked, because OVLS may run with a different environment
    than the Bottles session that created the files. Duplicates skipped.
    """
    home = _home()
    xdg_data = os.environ.get("XDG_DATA_HOME")

    candidates = []
    if xdg_data:
        candidates.append(("native", Path(xdg_data).expanduser() / "bottles"))
    if home is not None:
        candidates.append(("native", home / ".local" / "share" / "bottles"))
        candidates.append(
            ("flatpak", home / ".var" / "app" / _FLATPAK_ID / "data" / "bottles")
        )

    seen = set()
    for kind, base in candidates:
        try:
            key = str(base.resolve(strict=False))
        except (OSError, RuntimeError):
            key = str(base)
        if key in seen:
            continue
        seen.add(key)
        yield kind, base


def _bottles_type(path):
    text = str(path).lower()
    if _FLATPAK_ID.lower() in text or "/.var/app/" in text or "flatpak" in text:
        return "flatpak"
    return "native"


def _build_install(kind, base):
    base = Path(base).expanduser()
    return {
        "type": kind,
        "base_dir": str(base),
        "bottles_dir": str(base / "bottles"),
        "library_path": str(base / "library.yml"),
        "umu_dir": str(base / "umu"),
        "umu_games_dir": str(base / "umu" / "games"),
        "umu_prefixes_dir": str(base / "umu" / "prefixes"),
        "runners_dir": str(base / "runners"),
    }


def find_all_bottles_installs(base_dir=None):
    """Return Bottles installations (native and/or Flatpak) as dicts.

    Each dict has ``type``, ``base_dir``, ``bottles_dir``, ``library_path``,
    ``umu_dir``, ``umu_games_dir``, ``umu_prefixes_dir`` and ``runners_dir``.
    If ``base_dir`` is given, only that directory is inspected (for tests).
    """
    if base_dir is not None:
        path = Path(base_dir).expanduser()
        if not path.is_dir():
            return []
        return [_build_install(_bottles_type(path), path)]

    installs = []
    for kind, base in _candidate_bases():
        if not base.is_dir():
            continue
        installs.append(_build_install(kind, base))
    return installs


def _quoted_scalar(value):
    """Decode a quoted YAML scalar; return None when unterminated."""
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
        return None
    for end in range(len(value), 1, -1):
        if value[end - 1] != '"':
            continue
        try:
            return json.loads(value[:end])
        except ValueError:
            continue
    return None


def _parse_scalar(value):
    value = value.strip()
    if not value:
        return None
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        items = []
        current = ""
        quote = None
        for char in inner:
            if quote is not None:
                current += char
                if char == quote:
                    quote = None
            elif char in ("'", '"'):
                quote = char
                current += char
            elif char == ",":
                items.append(_parse_scalar(current))
                current = ""
            else:
                current += char
        if current.strip():
            items.append(_parse_scalar(current))
        return items
    if value[0] in ("'", '"'):
        decoded = _quoted_scalar(value)
        return decoded
    match = re.search(r"\s#", value)
    if match:
        value = value[: match.start()].rstrip()
    lowered = value.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("null", "~"):
        return None
    if _INT_RE.match(value):
        return int(value)
    return value or None


def _yaml_tokens(text):
    tokens = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped in ("---", "..."):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        tokens.append((indent, stripped))
    return tokens


def _join_plain_continuations(rest, tokens, pos, indent):
    """Fold following more-indented lines into a scalar value.

    Bottles' YAML writer wraps long scalars (for example a UMU
    ``executable`` path) onto continuation lines indented deeper than the
    key. YAML folds those lines into the scalar with a single space. A
    scalar-valued key cannot also have a nested block, so deeper tokens
    after a scalar value are continuations. Quoted scalars fold only while
    unterminated on the first line, flow lists only until the closing
    bracket, and block scalars never fold here (handled by the caller).
    """
    if not rest or rest in ("|", ">", "|-", ">-", "|+", ">+"):
        return rest, pos
    if rest[0] in ("'", '"'):
        if _quoted_scalar(rest) is not None:
            return rest, pos
        while pos < len(tokens) and tokens[pos][0] > indent:
            rest = rest + " " + tokens[pos][1]
            pos += 1
            if _quoted_scalar(rest) is not None:
                break
        return rest, pos
    if rest[0] == "[":
        while (
            pos < len(tokens)
            and tokens[pos][0] > indent
            and not rest.rstrip().endswith("]")
        ):
            rest = rest + " " + tokens[pos][1]
            pos += 1
        return rest, pos
    while pos < len(tokens) and tokens[pos][0] > indent:
        rest = rest + " " + tokens[pos][1]
        pos += 1
    return rest, pos


def _parse_yaml_block(tokens, pos, indent):
    if pos >= len(tokens) or tokens[pos][0] < indent:
        return None, pos

    if tokens[pos][1] == "-" or tokens[pos][1].startswith("- "):
        items = []
        while pos < len(tokens) and tokens[pos][0] == indent:
            content = tokens[pos][1]
            if content != "-" and not content.startswith("- "):
                break
            rest = content[1:].strip()
            pos += 1
            if not rest:
                if pos < len(tokens) and tokens[pos][0] > indent:
                    value, pos = _parse_yaml_block(tokens, pos, tokens[pos][0])
                    items.append(value)
                else:
                    items.append(None)
            elif rest in ("|", ">", "|-", ">-", "|+", ">+"):
                while pos < len(tokens) and tokens[pos][0] > indent:
                    pos += 1
                items.append(None)
            elif _KEY_RE.match(rest):
                # List-of-dicts item: this subset parser keeps only the
                # first field as a scalar string, but must skip the item's
                # remaining fields so following items/keys are not lost.
                items.append(_parse_scalar(rest))
                while pos < len(tokens) and tokens[pos][0] > indent:
                    pos += 1
            else:
                rest, pos = _join_plain_continuations(rest, tokens, pos, indent)
                items.append(_parse_scalar(rest))
        return items, pos

    result = {}
    while pos < len(tokens) and tokens[pos][0] == indent:
        content = tokens[pos][1]
        if content == "-" or content.startswith("- "):
            break
        match = _KEY_RE.match(content)
        if not match:
            pos += 1
            continue
        key = match.group(1).strip()
        if key[:1] in ("'", '"'):
            decoded = _quoted_scalar(key)
            if decoded is not None:
                key = decoded
        rest = (match.group(2) or "").strip()
        if rest.startswith("#"):
            rest = ""
        pos += 1
        if rest in ("|", ">", "|-", ">-", "|+", ">+"):
            while pos < len(tokens) and tokens[pos][0] > indent:
                pos += 1
            result[key] = None
        elif not rest:
            if pos < len(tokens) and tokens[pos][0] > indent:
                value, pos = _parse_yaml_block(tokens, pos, tokens[pos][0])
            elif pos < len(tokens) and tokens[pos][0] == indent and (
                tokens[pos][1] == "-" or tokens[pos][1].startswith("- ")
            ):
                value, pos = _parse_yaml_block(tokens, pos, indent)
            else:
                value = None
            result[key] = value
        else:
            rest, pos = _join_plain_continuations(rest, tokens, pos, indent)
            result[key] = _parse_scalar(rest)
    return result, pos


def _read_yaml(path, errors=None):
    """Read a YAML mapping file; return {} and record the error on failure."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        if errors is not None:
            errors.append("bottles: cannot read %s: %s" % (path, exc))
        return {}
    tokens = _yaml_tokens(text)
    if not tokens:
        return {}
    try:
        data, _pos = _parse_yaml_block(tokens, 0, tokens[0][0])
    except Exception as exc:  # never raise from discovery helpers
        if errors is not None:
            errors.append("bottles: cannot parse %s: %s" % (path, exc))
        return {}
    if not isinstance(data, dict):
        if errors is not None:
            errors.append("bottles: %s is not a YAML mapping" % (path,))
        return {}
    return data


def _as_str(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def _windows_to_bottle_unix(bottle_path, win_path):
    """Map a Windows program path inside a bottle to its host path.

    Mirrors Bottles' own conversion (``C:\\...`` -> ``<bottle>/drive_c/...``).
    Absolute Linux paths and non-C: Windows paths are returned unchanged.
    """
    if not win_path:
        return None
    match = _WIN_DRIVE_RE.match(win_path)
    if not match:
        return win_path
    if match.group(1).upper() != "C":
        return win_path
    relative = win_path[match.end() :].replace("\\", "/")
    return str(Path(bottle_path) / "drive_c" / relative)


def _bottle_path(install, config, folder_name):
    """Resolve a classic bottle directory the way Bottles does."""
    base = Path(install["base_dir"])
    if _as_str(config.get("Environment")) == "Steam":
        compat = _as_str(config.get("CompatData"))
        if compat:
            return base / "steam" / compat
    if config.get("Custom_Path"):
        custom = _as_str(config.get("Path"))
        if custom:
            return Path(custom).expanduser()
    name = _as_str(config.get("Path")) or folder_name
    return base / "bottles" / name


def _program_entry(bottle, program_id, raw):
    if not isinstance(raw, dict):
        return None
    win_path = _as_str(raw.get("path"))
    unix_path = _windows_to_bottle_unix(bottle["bottle_path"], win_path)
    folder = _as_str(raw.get("folder"))
    if folder and _WIN_DRIVE_RE.match(folder):
        folder = _windows_to_bottle_unix(bottle["bottle_path"], folder)
    elif folder and not Path(folder).is_absolute():
        folder = None
    arguments = raw.get("arguments")
    if isinstance(arguments, str):
        arguments = [arguments] if arguments.strip() else []
    elif not isinstance(arguments, list):
        arguments = []
    environment = raw.get("environment")
    if not isinstance(environment, dict):
        environment = {}
    return {
        "id": str(program_id),
        "name": _as_str(raw.get("name")),
        "executable": _as_str(raw.get("executable")),
        "path": win_path,
        "executable_path": unix_path,
        "folder": folder,
        "arguments": arguments,
        "environment": {str(k): str(v) for k, v in environment.items()},
        "source": "bottle",
        "bottle_name": bottle["name"],
        "bottle_path": bottle["bottle_path"],
        "prefix_path": bottle["bottle_path"],
        "runner": bottle["runner"],
        "store": None,
    }


def list_bottles(install, errors=None):
    """Return classic bottles of one installation (read-only).

    Enumerates ``<base>/bottles/<name>/bottle.yml`` plus custom-path
    bottles referenced by ``placeholder.yml``, mirroring Bottles' own
    ``check_bottles`` scan. Broken entries are skipped and recorded in
    ``errors`` when given.
    """
    bottles_root = Path(install["bottles_dir"])
    if not bottles_root.is_dir():
        return []

    bottles = []
    for folder in sorted(bottles_root.iterdir(), key=lambda item: item.name):
        if not folder.is_dir():
            continue
        config_path = folder / "bottle.yml"
        placeholder = folder / "placeholder.yml"
        target = None
        if placeholder.is_file():
            data = _read_yaml(placeholder, errors)
            target = _as_str(data.get("Path"))
            if target:
                config_path = Path(target).expanduser() / "bottle.yml"
            else:
                if errors is not None:
                    errors.append(
                        "bottles: placeholder without Path in %s" % (folder,)
                    )
                continue
        if not config_path.is_file():
            if target and errors is not None:
                errors.append(
                    "bottles: custom bottle config not found: %s" % (config_path,)
                )
            continue
        config = _read_yaml(config_path, errors)
        if not config:
            continue

        bottle_path = Path(target).expanduser() if target else _bottle_path(
            install, config, folder.name
        )
        bottle = {
            "name": _as_str(config.get("Name")) or folder.name,
            "path": folder.name,
            "bottle_path": str(bottle_path),
            "config_path": str(config_path),
            "runner": _as_str(config.get("Runner")),
            "working_dir": _as_str(config.get("WorkingDir")),
            "environment": _as_str(config.get("Environment")),
            "custom_path": bool(config.get("Custom_Path")) or target is not None,
            "programs": [],
        }
        raw_programs = config.get("External_Programs")
        if isinstance(raw_programs, dict):
            for program_id in sorted(raw_programs, key=str):
                program = _program_entry(bottle, program_id, raw_programs[program_id])
                if program is not None:
                    bottle["programs"].append(program)
        bottles.append(bottle)
    return bottles


def list_umu_games(install, errors=None):
    """Return UMU games of one installation (read-only).

    Enumerates ``<base>/umu/games/<uuid>/game.yml``; invalid entries are
    skipped and recorded in ``errors`` when given.
    """
    games_root = Path(install["umu_games_dir"])
    if not games_root.is_dir():
        return []

    umu_root = Path(install["umu_dir"])
    games = []
    for folder in sorted(games_root.iterdir(), key=lambda item: item.name):
        if not folder.is_dir():
            continue
        config_path = folder / "game.yml"
        if not config_path.is_file():
            continue
        data = _read_yaml(config_path, errors)
        if not data:
            continue
        game_id = _as_str(data.get("id")) or folder.name
        prefix_data = data.get("prefix")
        if not isinstance(prefix_data, dict):
            prefix_data = {}
        prefix_raw = _as_str(prefix_data.get("path"))
        managed = prefix_data.get("managed", True)
        if not prefix_raw:
            prefix_path = None
        elif managed is False:
            prefix_path = str(Path(prefix_raw).expanduser())
        elif Path(prefix_raw).is_absolute():
            prefix_path = prefix_raw
        else:
            prefix_path = str(umu_root / prefix_raw)
        executable = _as_str(data.get("executable"))
        working_directory = _as_str(data.get("working_directory"))
        if working_directory:
            install_dir = working_directory
        elif executable:
            install_dir = str(Path(executable).parent)
        else:
            install_dir = None
        arguments = data.get("arguments")
        if isinstance(arguments, str):
            arguments = [arguments] if arguments.strip() else []
        elif not isinstance(arguments, list):
            arguments = []
        environment = data.get("environment")
        if isinstance(environment, dict):
            environment = {str(k): str(v) for k, v in environment.items()}
        else:
            environment = {}
        games.append(
            {
                "id": game_id,
                "name": _as_str(data.get("name")),
                "executable": executable,
                "install_dir": install_dir,
                "prefix_path": prefix_path,
                "prefix_managed": managed is not False,
                "proton": _as_str(data.get("proton")),
                "runner": _as_str(data.get("proton")),
                "game_id": _as_str(data.get("game_id")),
                "store": _as_str(data.get("store")) or "none",
                "state": _as_str(data.get("state")),
                "arguments": arguments,
                "working_directory": working_directory,
                "environment": environment,
                "source": "umu",
                "config_path": str(config_path),
            }
        )
    return games


def list_library_entries(install, errors=None):
    """Return entries of the shared ``library.yml`` of one installation."""
    path = Path(install["library_path"])
    if not path.is_file():
        return []
    data = _read_yaml(path, errors)
    entries = []
    for library_id in sorted(data, key=str):
        raw = data[library_id]
        if not isinstance(raw, dict):
            continue
        bottle_ref = raw.get("bottle")
        if isinstance(bottle_ref, dict):
            bottle_ref = {
                "name": _as_str(bottle_ref.get("name")),
                "path": _as_str(bottle_ref.get("path")),
            }
        else:
            bottle_ref = None
        entries.append(
            {
                "library_id": str(library_id),
                "id": _as_str(raw.get("id")),
                "name": _as_str(raw.get("name")),
                "source": _as_str(raw.get("source")),
                "source_id": _as_str(raw.get("source_id")),
                "store": _as_str(raw.get("store")),
                "thumbnail": _as_str(raw.get("thumbnail")),
                "bottle": bottle_ref,
                "icon": _as_str(raw.get("icon")),
            }
        )
    return entries


def list_games(install, errors=None):
    """Return all discovered games of one installation.

    Classic bottle programs (``External_Programs``) plus UMU games,
    mirroring the combined game list of the other client modules.
    """
    games = []
    for bottle in list_bottles(install, errors):
        games.extend(bottle["programs"])
    games.extend(list_umu_games(install, errors))
    return games


def bottles_status(base_dir=None):
    """Return a diagnostic status dict for Bottles (never raises)."""
    installs = find_all_bottles_installs(base_dir)
    if not installs:
        return {
            "found": False,
            "type": None,
            "installations": [],
            "bottle_count": 0,
            "game_count": 0,
            "umu_game_count": 0,
            "library_count": 0,
            "errors": [],
        }

    errors = []
    installations = []
    total_bottles = 0
    total_games = 0
    total_umu = 0
    total_library = 0
    for install in installs:
        bottles = list_bottles(install, errors)
        umu_games = list_umu_games(install, errors)
        library = list_library_entries(install, errors)
        programs = sum(len(bottle["programs"]) for bottle in bottles)
        installations.append(
            {
                "type": install["type"],
                "base_dir": install["base_dir"],
                "bottle_count": len(bottles),
                "program_count": programs,
                "umu_game_count": len(umu_games),
                "library_count": len(library),
            }
        )
        total_bottles += len(bottles)
        total_games += programs + len(umu_games)
        total_umu += len(umu_games)
        total_library += len(library)

    types = [install["type"] for install in installs]
    return {
        "found": True,
        "type": "native" if "native" in types else types[0],
        "installations": installations,
        "bottle_count": total_bottles,
        "game_count": total_games,
        "umu_game_count": total_umu,
        "library_count": total_library,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Vortex prefixes and launch commands
# ---------------------------------------------------------------------------

_VORTEX_EXE_REL = Path("pfx") / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
_VORTEX_USERS_REL = Path("pfx") / "drive_c" / "users"
_VORTEX_DIRECT_EXE_REL = Path("drive_c") / "Program Files" / "Vortex" / "Vortex.exe"
_VORTEX_DIRECT_USERS_REL = Path("drive_c") / "users"


def _resolved(path):
    try:
        return str(Path(path).expanduser().resolve())
    except (OSError, RuntimeError):
        return str(Path(path).expanduser())


def _vortex_wine_prefix(path):
    """Return the Wine prefix root containing Vortex under ``path``, or None.

    Classic Bottles bottles are Wine prefixes with ``drive_c`` directly;
    Proton/UMU prefixes keep the Wine tree under ``pfx/``.
    """
    path = Path(path).expanduser()
    if (path / _VORTEX_USERS_REL).is_dir() and (path / _VORTEX_EXE_REL).is_file():
        return path / "pfx"
    if (path / _VORTEX_DIRECT_USERS_REL).is_dir() and (path / _VORTEX_DIRECT_EXE_REL).is_file():
        return path
    return None


def _prefix_candidates(base_dir=None):
    """Yield ``(install, match_dict)`` for every Bottles prefix candidate."""
    for install in find_all_bottles_installs(base_dir):
        for bottle in list_bottles(install):
            yield install, {
                "kind": "classic",
                "name": bottle["name"],
                "bottle_name": bottle["name"],
                "umu_id": None,
                "umu_library_id": None,
                "prefix_path": bottle["bottle_path"],
                "runner": bottle["runner"],
                "install_type": install["type"],
                "base_dir": install.get("base_dir"),
            }
        for game in list_umu_games(install):
            if not game.get("prefix_path"):
                continue
            yield install, {
                "kind": "umu",
                "name": game["name"],
                "bottle_name": None,
                "umu_id": game["id"],
                "umu_library_id": "umu:%s" % (game["id"],),
                "prefix_path": game["prefix_path"],
                "runner": game["proton"],
                "install_type": install["type"],
                "base_dir": install.get("base_dir"),
            }


def find_vortex_prefixes(base_dir=None):
    """Return Bottles prefixes that contain an installed Vortex.

    Reads classic bottles and UMU games (read-only) and keeps prefixes
    with ``Vortex.exe`` directly or under ``pfx``. Safe when Bottles is
    missing or configuration is broken.
    """
    found = []
    seen = set()
    for _install, match in _prefix_candidates(base_dir):
        prefix = match["prefix_path"]
        try:
            if _vortex_wine_prefix(prefix) is None:
                continue
        except OSError:
            continue
        key = _resolved(prefix)
        if key in seen:
            continue
        seen.add(key)
        found.append(str(Path(prefix).expanduser()))
    return found


def vortex_prefix_info(prefix, base_dir=None):
    """Return Bottles metadata for a Vortex prefix, or None.

    Matches by resolved path against classic bottle paths and UMU game
    prefixes (including their actual Wine prefix roots). Read-only and
    safe when Bottles is missing.
    """
    target = _resolved(prefix)
    matches = []
    for _install, match in _prefix_candidates(base_dir):
        candidates = {_resolved(match["prefix_path"])}
        try:
            actual = _vortex_wine_prefix(match["prefix_path"])
        except OSError:
            actual = None
        if actual is not None:
            candidates.add(_resolved(actual))
        if target in candidates:
            matches.append(match)
    if not matches:
        return None
    return {
        "matches": matches,
        "runners": sorted({_resolve_runner_name(m) for m in matches if m.get("runner")}),
        "sources": sorted({m["install_type"] for m in matches if m.get("install_type")}),
    }


def _resolve_runner_name(match):
    """Full runner name for display.

    UMU games may store an unversioned proton name (``GE-Proton``); the
    actual version is whatever runner directory Bottles installed under
    ``<base>/runners/``. Versioned names (classic ``soda-11.0-10``) are
    returned unchanged.
    """
    runner = match.get("runner") if isinstance(match, dict) else None
    if not isinstance(runner, str) or not runner.strip():
        return runner
    runner = runner.strip()
    if any(ch.isdigit() for ch in runner):
        return runner
    base_dir = match.get("base_dir")
    if not base_dir:
        return runner
    try:
        entries = [
            entry.name
            for entry in (Path(base_dir) / "runners").iterdir()
            if entry.is_dir() and not entry.is_symlink()
        ]
    except OSError:
        return runner
    candidates = [
        name for name in entries if name.casefold().startswith(runner.casefold())
    ]
    if not candidates:
        return runner

    def version_key(name):
        return tuple(int(part) for part in re.findall(r"\d+", name))

    best = max(candidates, key=version_key)
    return runner + best[len(runner):]


def _preferred_match(info):
    # A UMU entry names its game precisely (launch by id); a classic bottle
    # sharing the same resolved prefix is the fallback.
    for match in info["matches"]:
        if match["kind"] == "umu":
            return match
    return info["matches"][0]


def runner_display_name(prefix, base_dir=None):
    """Human-readable runner for a Bottles prefix (for UI labels)."""
    try:
        info = vortex_prefix_info(prefix, base_dir) or {}
        runners = info.get("runners") or []
    except Exception:
        runners = []
    if runners:
        return ", ".join(runners)
    return "Wine/Proton"


def _bottles_cli_command(match):
    if match["install_type"] == "flatpak":
        return ["flatpak", "run", "--command=bottles-cli", _FLATPAK_ID]
    return ["bottles-cli"]


def runner_command(prefix, executable=None, arguments=None, base_dir=None):
    """Build the Bottles command that runs Vortex in ``prefix``.

    Classic bottles run through ``bottles-cli run -b <bottle> -e <exe>``;
    UMU games (including a UMU game that *is* Vortex) through
    ``bottles-cli umu run --game <uuid>`` with repeatable ``--arg``.
    Flatpak installations are invoked from the host with
    ``flatpak run --command=bottles-cli <id>`` (file forwarding for the
    classic executable path), mirroring Bottles' own desktop entries.
    Returns ``(cmd, env)``; raises ``ValueError`` when no Bottles entry
    owns the prefix.
    """
    prefix = Path(prefix).expanduser()
    info = vortex_prefix_info(prefix, base_dir)
    if not info:
        raise ValueError(f"Bottles entry not found for prefix: {prefix}")
    match = _preferred_match(info)
    env = os.environ.copy()
    args = [str(a) for a in (arguments or []) if str(a)]
    if args and args[0] == "--":
        args = args[1:]

    if match["kind"] == "umu":
        cmd = _bottles_cli_command(match) + ["umu", "run", "--game", match["umu_id"]]
        for arg in args:
            # ``--arg=-d`` form: a separate ``--arg -d`` argv pair makes
            # argparse treat the dash-prefixed value as a new option and
            # fail with "expected one argument" (breaks closed-Vortex
            # NXM launches, which pass ``-d <uri>``).
            cmd.append("--arg=%s" % (arg,))
        return cmd, env

    if executable:
        exe = str(Path(executable).expanduser())
    else:
        actual = _vortex_wine_prefix(prefix) or prefix
        exe = str(actual / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe")
    cmd = _bottles_cli_command(match)
    if match["install_type"] == "flatpak":
        cmd = [
            "flatpak",
            "run",
            "--command=bottles-cli",
            "--file-forwarding",
            _FLATPAK_ID,
        ]
    cmd += ["run", "-b", match["bottle_name"], "-e", exe]
    if args:
        cmd += ["--", *args]
    return cmd, env


# ---------------------------------------------------------------------------
# Discovery snapshot for the Vortex Extension
# ---------------------------------------------------------------------------

DISCOVERY_SCHEMA_VERSION = 1
DISCOVERY_SNAPSHOT_FILENAME = "bottles-discovery.json"
# Bottles UMU store id -> Vortex store id. Steam games are left to Vortex's
# own Steam store (same rule as Lutris); other stores are not supported.
SUPPORTED_STORES = {"gog": "gog", "egs": "epic"}


def _is_valid_store_id(value):
    if not isinstance(value, str):
        return False
    value = value.strip()
    if not value:
        return False
    if "/" in value or "\\" in value:
        return False
    return not any(ord(ch) < 32 for ch in value)


def _skip_snapshot(errors, service, bottles_id, title, reason):
    errors.append(
        {
            "service": service,
            "bottles_id": bottles_id,
            "title": title,
            "reason": reason,
        }
    )


def _normalized_path(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return Path(value).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None


def _game_install_dir(game):
    folder = game.get("folder")
    if isinstance(folder, str) and folder.strip():
        return _normalized_path(folder)
    executable = game.get("executable_path") or game.get("executable")
    if isinstance(executable, str) and executable.strip():
        return _normalized_path(str(Path(executable).parent))
    return None


# Store games installed *inside* a bottle (Epic/GOG/Steam clients in the
# bottle) are delivered through this same snapshot as store-keyed
# candidates; only the bottle_store source uses this mapping, the UMU
# store filtering above stays unchanged.
BOTTLE_STORE_SERVICES = {"egs": "epic", "gog": "gog", "steam": "steam"}


def _bottle_wine_root(base):
    """Wine root of a bottle base dir (Classic direct or pfx layout)."""
    base = Path(base).expanduser()
    if (base / "drive_c").is_dir():
        return base
    if (base / "pfx" / "drive_c").is_dir():
        return base / "pfx"
    return None


def _host_path_in_bottle(wine_root, windows_path):
    """Map a Windows path inside a bottle back to its host path."""
    if not isinstance(windows_path, str) or not windows_path.strip():
        return None
    import re

    match = re.match(r"^([A-Za-z]):(?:[\\/]+(.*))?$", windows_path.strip())
    if not match:
        return None
    tail = (match.group(2) or "").replace("\\", "/")
    if ".." in tail.split("/"):
        return None
    link = Path(wine_root) / "dosdevices" / ("%s:" % (match.group(1).lower(),))
    if link.is_symlink():
        try:
            target = Path(os.readlink(link))
        except OSError:
            return None
        if not target.is_absolute():
            target = link.parent / target
        try:
            target = target.resolve(strict=False)
        except (OSError, RuntimeError):
            pass
    elif match.group(1).lower() == "c" and (Path(wine_root) / "drive_c").is_dir():
        # Fallback for bottles/prefix copies without dosdevices links:
        # C: is the bottle's own drive_c by Wine convention.
        target = Path(wine_root) / "drive_c"
    else:
        return None
    return str(target / tail) if tail else str(target)


def _epic_bottle_games(wine_root, errors=None):
    manifests_dir = (
        Path(wine_root) / "drive_c" / "ProgramData" / "Epic"
        / "EpicGamesLauncher" / "Data" / "Manifests"
    )
    if not manifests_dir.is_dir():
        return []
    games = []
    for manifest_path in sorted(manifests_dir.glob("*.item"), key=lambda item: item.name):
        if manifest_path.is_symlink() or not manifest_path.is_file():
            continue
        try:
            data = json.loads(
                manifest_path.read_text(encoding="utf-8-sig", errors="replace")
            )
        except (OSError, ValueError) as exc:
            if errors is not None:
                errors.append("bottles: cannot read epic manifest %s: %s" % (manifest_path, exc))
            continue
        if not isinstance(data, dict) or data.get("bIsIncompleteInstall") is True:
            continue
        app_name = data.get("AppName")
        display_name = data.get("DisplayName")
        namespace = data.get("CatalogNamespace")
        item_id = data.get("CatalogItemId")
        # Catalog IDs are recorded when present but never gate the
        # record: matching keys on AppName, and legacy manifests may
        # legitimately lack catalog fields.
        if not all(
            isinstance(value, str) and value.strip()
            for value in (app_name, display_name)
        ):
            continue
        host_path = _host_path_in_bottle(wine_root, data.get("InstallLocation"))
        if not host_path:
            continue
        games.append(
            {
                "id": str(manifest_path),
                "name": display_name.strip(),
                "executable": data.get("LaunchExecutable")
                if isinstance(data.get("LaunchExecutable"), str)
                else None,
                "install_dir": host_path,
                "prefix_path": None,
                "game_id": app_name.strip(),
                "store": "egs",
                "source": "bottle_store",
                "catalog_namespace": namespace.strip() if isinstance(namespace, str) else None,
                "catalog_item_id": item_id.strip() if isinstance(item_id, str) else None,
                "config_path": str(manifest_path),
            }
        )
    return games


def _gog_bottle_games(base, wine_root, errors=None):
    reg_path = None
    for candidate in (Path(base) / "system.reg", Path(base) / "pfx" / "system.reg"):
        if candidate.is_file():
            reg_path = candidate
            break
    if reg_path is None:
        return []
    try:
        lines = reg_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        if errors is not None:
            errors.append("bottles: cannot read %s: %s" % (reg_path, exc))
        return []
    games = []
    section = None
    values = {}

    def flush(section, values):
        if section is None:
            return
        # system.reg headers escape backslashes (double in the file);
        # normalize before matching the GOG Games key.
        lowered = section.replace(chr(92) * 2, chr(92)).casefold()
        if "\\gog.com\\games\\" not in lowered:
            return
        if "ovlsmanaged" in values:
            # OVLS-managed sections (written by managed sync into this
            # same prefix) are not Galaxy's own records; the real
            # Galaxy entry for the game is scanned instead.
            return
        game_id = values.get("gameid")
        win_path = values.get("path")
        if not game_id or not win_path:
            return
        host_path = _host_path_in_bottle(wine_root, win_path)
        if not host_path:
            return
        games.append(
            {
                "id": str(reg_path),
                "name": values.get("startmenu") or Path(host_path).name,
                "executable": None,
                "install_dir": host_path,
                "prefix_path": None,
                "game_id": str(game_id).strip(),
                "store": "gog",
                "source": "bottle_store",
                "config_path": str(reg_path),
            }
        )

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("["):
            flush(section, values)
            section = stripped.strip("[]").split("]")[0]
            values = {}
            continue
        if "=" in stripped and stripped.startswith('"'):
            key, _, raw_value = stripped.partition("=")
            key = key.strip().strip('"').casefold()
            raw_value = raw_value.strip()
            if len(raw_value) >= 2 and raw_value.startswith('"') and raw_value.endswith('"'):
                values[key] = raw_value[1:-1].replace("\\\\", "\\").replace('\\"', '"')
    flush(section, values)
    return games


def _steam_bottle_games(wine_root, errors=None):
    steam_root = (
        Path(wine_root) / "drive_c" / "Program Files (x86)" / "Steam"
    )
    steamapps = steam_root / "steamapps"
    if not steamapps.is_dir():
        return []
    games = []
    for manifest_path in sorted(steamapps.glob("appmanifest_*.acf"), key=lambda item: item.name):
        if manifest_path.is_symlink() or not manifest_path.is_file():
            continue
        appid = manifest_path.name[len("appmanifest_"):-len(".acf")]
        try:
            text = manifest_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            if errors is not None:
                errors.append("bottles: cannot read %s: %s" % (manifest_path, exc))
            continue
        fields = {}
        for key, value in re.findall(r'"([^"]+)"\s+"([^"]*)"', text):
            fields.setdefault(key.casefold(), value)
        install_name = fields.get("installdir")
        if not install_name:
            continue
        install_name = install_name.strip()
        if (
            not install_name
            or install_name in (".", "..")
            or "/" in install_name
            or "\\" in install_name
            or Path(install_name).is_absolute()
        ):
            # InstallDir must stay a plain folder name under
            # steamapps/common; never let it escape the bottle.
            if errors is not None:
                errors.append(
                    "bottles: steam manifest %s has invalid installdir %r"
                    % (manifest_path, install_name)
                )
            continue
        games.append(
            {
                "id": str(manifest_path),
                "name": fields.get("name") or install_name,
                "executable": None,
                "install_dir": str(steamapps / "common" / install_name),
                "prefix_path": None,
                "game_id": appid,
                "store": "steam",
                "source": "bottle_store",
                "config_path": str(manifest_path),
            }
        )
    return games


def list_bottle_store_games(install, errors=None):
    """Return store games installed inside this installation's bottles.

    Covers Epic (legacy ``.item`` manifests), GOG (Galaxy registry in
    the bottle ``system.reg``) and Steam (appmanifests) clients
    installed inside Classic bottles and UMU prefixes. Host paths are
    mapped through each bottle's own dosdevices. Read-only.
    """
    bases = []
    seen_bases = set()

    def _add_base(path):
        if not path:
            return
        key = _resolved_base(path)
        if key not in seen_bases:
            seen_bases.add(key)
            bases.append(Path(path).expanduser())

    for bottle in list_bottles(install):
        _add_base(bottle.get("bottle_path"))
    for game in list_umu_games(install):
        _add_base(game.get("prefix_path"))

    games = []
    for base in bases:
        wine_root = _bottle_wine_root(base)
        if wine_root is None:
            continue
        games.extend(_epic_bottle_games(wine_root, errors))
        games.extend(_gog_bottle_games(base, wine_root, errors))
        games.extend(_steam_bottle_games(wine_root, errors))
    return games


def _resolved_base(path):
    try:
        return str(Path(path).expanduser().resolve(strict=False))
    except (OSError, RuntimeError):
        return str(Path(path).expanduser())


def _vortex_store_for(game):
    """Vortex store name for a snapshot candidate game, or None."""
    if game.get("source") == "bottle_store":
        return BOTTLE_STORE_SERVICES.get(game.get("store") or "")
    return SUPPORTED_STORES.get(game.get("store") or "")


def build_discovery_snapshot(prefix_path, base_dir=None, now=None):
    """Build a Bottles discovery snapshot dict for the Vortex Extension.

    Reads classic bottle programs and UMU games from Bottles' own data
    (native and Flatpak), keeps store games that Vortex game extensions
    support (GOG, Epic) keyed by store id and every other game as a
    name-matched sideload entry, and maps install paths into the Windows
    view of ``prefix_path`` through that prefix's ``z:`` drive. Safe when
    Bottles is missing: returns a valid snapshot with empty lists.
    """
    try:
        resolved_prefix = str(Path(prefix_path).expanduser().resolve(strict=True))
    except Exception:
        resolved_prefix = str(Path(prefix_path).expanduser()) if prefix_path else None
    snapshot = {
        "schema_version": DISCOVERY_SCHEMA_VERSION,
        "generated_at": (now or datetime.now(timezone.utc)).isoformat(),
        "prefix_path": resolved_prefix,
        "games": [],
        "errors": [],
    }
    z_root = filesystem.wine_z_root(prefix_path)

    read_errors = []
    collected = []  # (install_type, game)
    for install in find_all_bottles_installs(base_dir):
        for game in list_games(install, read_errors):
            collected.append((install["type"], game))
        for game in list_bottle_store_games(install, read_errors):
            collected.append((install["type"], game))
    for error in read_errors:
        snapshot["errors"].append(
            {
                "service": None,
                "bottles_id": None,
                "title": None,
                "reason": "bottles_read_error: %s" % (error,),
            }
        )

    # Group store games by (store, store id): conflicting install paths
    # across installations are reported and skipped, never guessed.
    groups = {}
    for install_type, game in collected:
        bottles_store = game.get("store")
        vortex_store = _vortex_store_for(game)
        if game.get("source") not in ("umu", "bottle_store") or vortex_store is None:
            continue
        store_id = game.get("game_id")
        title = game.get("name")
        if not _is_valid_store_id(store_id):
            _skip_snapshot(
                snapshot["errors"], bottles_store, store_id, title, "invalid_store_id"
            )
            continue
        groups.setdefault((vortex_store, store_id.strip()), []).append(
            (install_type, game)
        )

    conflicted = set()
    for key, members in groups.items():
        paths = {
            _normalized_path(game.get("install_dir"))
            if game.get("source") == "bottle_store"
            else _game_install_dir(game)
            for _t, game in members
        }
        paths.discard(None)
        if len(paths) > 1:
            conflicted.add(key)
            _install_type, game = members[0]
            _skip_snapshot(
                snapshot["errors"],
                game.get("store"),
                key[1],
                game.get("name"),
                "conflicting_install_path",
            )

    seen_store_keys = set()
    for install_type, game in collected:
        bottles_store = game.get("store") or "none"
        vortex_store = _vortex_store_for(game)
        is_umu = game.get("source") == "umu"
        is_bottle_store = game.get("source") == "bottle_store"
        if is_umu and bottles_store not in SUPPORTED_STORES and bottles_store != "none":
            # Unsupported UMU store (steam/amazon/...): not a snapshot
            # entry, same filtering rule as Lutris services.
            continue

        if (is_umu or is_bottle_store) and vortex_store is not None:
            bottles_id = (game.get("game_id") or "").strip()
            if not _is_valid_store_id(bottles_id):
                continue  # already recorded as invalid_store_id above
            if (vortex_store, bottles_id) in conflicted or (
                vortex_store,
                bottles_id,
            ) in seen_store_keys:
                continue
            seen_store_keys.add((vortex_store, bottles_id))
            service = bottles_store
        else:
            bottles_id = game.get("id")
            service = "none"
            vortex_store = None

        title = game.get("name")
        install_path = (
            _normalized_path(game.get("install_dir"))
            if (is_umu or is_bottle_store)
            else _game_install_dir(game)
        )
        if install_path is None:
            _skip_snapshot(
                snapshot["errors"], service, bottles_id, title, "missing_install_path"
            )
            continue
        if not install_path.exists() or not install_path.is_dir():
            _skip_snapshot(
                snapshot["errors"], service, bottles_id, title, "install_path_missing"
            )
            continue
        prefix = game.get("prefix_path")
        try:
            # Guard: never offer a Wine prefix itself (e.g. a store launcher
            # prefix) as a game install path.
            if prefix and Path(prefix).expanduser().resolve(strict=False) == install_path:
                _skip_snapshot(
                    snapshot["errors"], service, bottles_id, title, "install_path_is_wine_prefix"
                )
                continue
        except (OSError, RuntimeError, ValueError):
            pass
        if z_root is None:
            _skip_snapshot(
                snapshot["errors"], service, bottles_id, title, "missing_z_mapping"
            )
            continue
        windows_path = filesystem.wine_path_from_host(install_path, z_root)
        if not windows_path:
            _skip_snapshot(
                snapshot["errors"], service, bottles_id, title, "unmappable_windows_path"
            )
            continue

        entry = {
            "service": service,
            "bottles_id": bottles_id,
            "title": title if isinstance(title, str) and title.strip() else bottles_id,
            "source": install_type if install_type in ("native", "flatpak") else "unknown",
            "bottles_source": game.get("source"),
            "linux_install_path": str(install_path),
            "windows_install_path": windows_path,
        }
        if vortex_store:
            entry["store"] = vortex_store
        executable = game.get("executable_path") or game.get("executable")
        if isinstance(executable, str) and executable.strip():
            entry["executable"] = executable.strip()
        snapshot["games"].append(entry)

    snapshot["games"].sort(
        key=lambda g: (g.get("store") or g["service"], g["bottles_id"], g["linux_install_path"])
    )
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
