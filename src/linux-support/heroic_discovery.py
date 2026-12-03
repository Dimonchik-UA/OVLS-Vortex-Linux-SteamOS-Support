"""Build a versioned Heroic discovery snapshot for future OVLS Extension apply.

This module is READ-ONLY with respect to Heroic and Vortex: it reads Heroic
configuration through ``heroic.list_heroic_games()`` and writes only the OVLS-
managed snapshot file. It never writes Vortex state.v2/LevelDB, never touches
Steam integration, and never uses winePrefix as a game install path.

First stage (Architecture C, stage 1): produce a safe, versioned
``heroic-discovery.json`` for GOG and Epic/Legendary candidates. Applying the
snapshot inside Vortex is a separate later stage.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import heroic

SCHEMA_VERSION = 1
SNAPSHOT_FILENAME = "heroic-discovery.json"
SUPPORTED_RUNNERS = frozenset({"gog", "legendary"})


def z_root_for_prefix(prefix_path):
    """Host directory mapped to the prefix ``z:`` drive, or None."""
    try:
        prefix = Path(prefix_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None
    z_link = prefix / "pfx" / "dosdevices" / "z:"
    try:
        if not z_link.is_symlink():
            return None
        z_target = Path(os.readlink(z_link))
        if not z_target.is_absolute():
            z_target = z_link.parent / z_target
        return z_target.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None


def wine_path_for_host(host_path, z_root):
    """Return the Windows view of ``host_path`` through ``z_root``, or None."""
    if z_root is None:
        return None
    try:
        relative = Path(host_path).resolve(strict=False).relative_to(z_root)
    except (OSError, RuntimeError, ValueError):
        return None
    text = str(relative)
    if text == ".":
        return "Z:\\"
    return "Z:\\" + text.replace("/", "\\")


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

        snapshot["games"].append(
            {
                "runner": runner,
                "heroic_id": heroic_id,
                "title": title if isinstance(title, str) and title.strip() else heroic_id,
                "source": source if source in ("native", "flatpak") else "unknown",
                "linux_install_path": str(install_path),
                "windows_install_path": windows_path,
            }
        )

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


def build_snapshot_bytes(prefix_path, home=None, heroic_config_dir=None, now=None):
    return snapshot_bytes(
        build_snapshot(prefix_path, home=home, heroic_config_dir=heroic_config_dir, now=now)
    )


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


def write_snapshot_atomic(path, snapshot):
    """Write snapshot atomically to ``path``. Creates parent dir."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-heroic-discovery-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(snapshot_bytes(snapshot))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
