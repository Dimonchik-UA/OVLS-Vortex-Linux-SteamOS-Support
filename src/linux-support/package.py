"""Autonomous OVLS package: installed code copy, updates and safe removal.

The installed copy lives directly in ``$XDG_DATA_HOME/ovls`` and mirrors the
package layout::

    ovls/
      install.sh
      README.md
      VERSION
      MANIFEST.sha256
      ovls/*.py
      ovls/extension/*
      backups/<timestamp>/{app,extension,registry}

``MANIFEST.sha256`` lists every file owned by OVLS. Removal deletes only those
paths, rejects absolute or ``..`` entries and never follows symlinks, so user
files and ``backups/`` survive an uninstall.

Updates are transactional: the new tree is staged and verified first, the
previous managed files are copied to ``backups/<timestamp>/app`` and any error
restores the previous working copy instead of leaving a partially updated one.

Install and update also (re)create the desktop shortcuts and update the Steam
non-Steam shortcut for the selected prefix; uninstall removes only OVLS-owned
shortcuts after the prefix integration is gone. Running
``install(update=True)`` from the installed copy refreshes the prefix components
and shortcuts without copying the package over itself.
"""

import ast
import json
import os
import re
import shutil
import signal
import tempfile
import time
from datetime import datetime
from pathlib import Path

import core
import desktop
import extension_installer
import filesystem
import installer
import layout
import proton
import shortcuts
import steam
import heroic_shortcuts
import steam_shortcuts
import tempfiles
import updater

APP_DIR = Path("ovls")
SUPPORT_TREE = layout.CODE_TREE
EXTENSION_TREE = layout.EXTENSION_TREE
ENTRY_SCRIPT = "install.sh"
README_NAME = "README.md"
ICON_DIRNAME = "assets"
MANIFEST_NAME = "MANIFEST.sha256"
VERSION_NAME = "VERSION"
BACKUP_DIRNAME = "backups"
OLD_MANIFEST = "MANIFEST.sha256.old"
OLD_VERSION = "VERSION.old"
OVLS_PY = layout.OVLS_PY

# Maximum number of backup snapshots to retain. Older backups are removed
# automatically during copy_tree() to prevent unbounded disk usage.
MAX_BACKUP_COUNT = 3

# Regex matching the _stamp() format: YYYY-MM-DD_HHMMSS_ffffff
_BACKUP_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}_\d{6}$")
# Heroic integration snapshots use a compact UTC stamp
# (heroic_shortcuts._backup_dir) instead of the package stamp format.
_HEROIC_BACKUP_STAMP_RE = re.compile(r"^\d{14}$")


def app_root():
    return desktop.data_home() / APP_DIR


def backups_root():
    return app_root() / BACKUP_DIRNAME


def _cleanup_old_backups(root=None):
    """Remove oldest OVLS backup snapshots beyond MAX_BACKUP_COUNT.

    Only directories whose names match the _stamp() format
    (YYYY-MM-DD_HHMMSS_ffffff) are considered. Directories with
    arbitrary names, symlinks, and files are never touched.

    Backup directories are sorted lexicographically by name (which equals
    chronological order for the timestamp format). The newest
    MAX_BACKUP_COUNT directories are kept; the rest are removed.
    """
    root = Path(root) if root is not None else backups_root()
    if not root.is_dir():
        return
    try:
        dirs = sorted(
            (
                d
                for d in root.iterdir()
                if d.is_dir()
                and not d.is_symlink()
                and _BACKUP_STAMP_RE.match(d.name)
            ),
            reverse=True,
        )
    except OSError:
        return
    for old_dir in dirs[MAX_BACKUP_COUNT:]:
        shutil.rmtree(old_dir, ignore_errors=True)


def _cleanup_orphaned_staging_dirs(root=None):
    """Remove staging directories only when their tagged owner process is gone.

    Only directories matching the exact .ovls-stage-<pid>-<random> pattern are
    considered; untagged or active directories are left untouched.
    """
    root = Path(root) if root is not None else (app_root().parent)
    tempfiles.cleanup_orphaned_dirs(root, ".ovls-stage-")


def config_path():
    return desktop.config_home() / "ovls" / "config.json"


def load_prefix():
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    value = data.get("prefix")
    return str(value) if value else None


def load_steam_shortcut_appid():
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data.get("steam_shortcut_appid")


def save_prefix(prefix, steam_shortcut_appid=None):
    path = config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["prefix"] = str(Path(prefix).expanduser().resolve())
    if steam_shortcut_appid is not None:
        data["steam_shortcut_appid"] = steam_shortcut_appid
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    _write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", 0o600)


def remove_config():
    path = config_path()
    try:
        path.unlink()
    except OSError:
        return
    try:
        path.parent.rmdir()
    except OSError:
        pass


def is_prefix(path):
    if steam.is_vortex_prefix(path):
        return True
    # Classic Bottles bottles are plain Wine prefixes (drive_c directly,
    # no pfx/ tree); accept them only when Bottles itself owns the prefix,
    # so the Proton-layout rule for every other source stays unchanged.
    try:
        import bottles
        return bottles.vortex_prefix_info(path) is not None
    except Exception:
        return False


def detect_prefix_candidates(explicit=None, include_generic=True):
    """Return all valid Vortex prefixes in priority order (read-only).

    Order: explicit argument, remembered prefix, known host locations, then a
    generic scan of Steam ``compatdata/*``. Nothing is created or changed here.
    """
    candidates = []
    if explicit:
        candidates.append(explicit)
    remembered = load_prefix()
    if remembered:
        candidates.append(remembered)
    candidates.append(Path.home() / "Windows" / "prefix")
    if include_generic:
        for steam_install in steam.find_all_steam_roots():
            candidates.extend(steam.find_vortex_prefixes(steam_install["root"]))
    if include_generic:
        try:
            import heroic
            candidates.extend(heroic.find_vortex_prefixes())
        except Exception:
            pass
        try:
            import lutris
            candidates.extend(lutris.find_vortex_prefixes())
        except Exception:
            pass
        try:
            import bottles
            candidates.extend(bottles.find_vortex_prefixes())
        except Exception:
            pass
    found = []
    seen = set()
    for candidate in candidates:
        path = Path(candidate).expanduser()
        if not is_prefix(path):
            continue
        try:
            path = path.resolve()
        except OSError:
            pass
        if path not in seen:
            seen.add(path)
            found.append(path)
    return found


def detect_prefix(explicit=None):
    """Return an explicit/saved prefix or the only discovered Vortex prefix.

    The generic ``compatdata/*`` scan is part of Install auto-detection: a
    candidate is accepted only when it contains both ``pfx/drive_c/users/`` and
    ``Vortex.exe``. Several matches stay ambiguous and are resolved by the
    user-facing prefix list, never by taking the first directory blindly.
    """
    candidates = detect_prefix_candidates(explicit)
    if not candidates:
        return None
    for chosen in (explicit, load_prefix()):
        if not chosen:
            continue
        path = Path(chosen).expanduser()
        try:
            path = path.resolve()
        except OSError:
            pass
        if path in candidates:
            return path
    return candidates[0] if len(candidates) == 1 else None


def prefix_search_message(explicit=None):
    """Explain how to proceed when no unique prefix could be selected."""
    candidates = detect_prefix_candidates(explicit)
    if len(candidates) > 1:
        lines = [
            "Proton prefix not found: more than one Vortex prefix was found.",
            "Pass --prefix /path/to/compatdata to choose one:",
        ]
        lines.extend(f"  {path}" for path in candidates)
        return "\n".join(lines)
    return (
        "Proton prefix not found. Vortex not found; add vortex-setup-*.exe as a "
        "non-Steam game in Steam, select a Proton compatibility tool (DW-Proton or "
        "GE-Proton are recommended) and run it once, or pass --prefix /path/to/compatdata."
    )


def _sha256(path):
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_text(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_prefix = f".{path.name}-{os.getpid()}-"
    tempfiles.cleanup_orphaned_files(path.parent, f".{path.name}-")
    descriptor, temp_path = tempfile.mkstemp(
        prefix=temp_prefix, suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(temp_path, mode)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None


def _copy_file(source, destination):
    """Copy one file atomically inside the destination directory."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_prefix = f".{destination.name}-{os.getpid()}-"
    tempfiles.cleanup_orphaned_files(destination.parent, f".{destination.name}-")
    descriptor, temp_path = tempfile.mkstemp(
        prefix=temp_prefix, suffix=".tmp", dir=str(destination.parent)
    )
    os.close(descriptor)
    try:
        shutil.copyfile(source, temp_path)
        os.replace(temp_path, destination)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _standalone_code_dir(root):
    """Return standalone package code dir (ovls/) if this root uses that layout."""
    candidate = Path(root) / layout.PACKAGE_CODE_TREE
    if (candidate / "ovls.py").is_file():
        return candidate
    return None


def _project_support_dir(root):
    """Return project-layout support dir if present."""
    root = Path(root)
    # Try the layout of the running copy first, then known fallbacks.
    for rel in (SUPPORT_TREE, Path("src") / "linux-support", Path("Development") / "Linux_Support"):
        candidate = root / rel
        if (candidate / "ovls.py").is_file():
            return candidate
    return None


def _source_layout_kind(root):
    root = Path(root).expanduser().resolve()
    if _standalone_code_dir(root) is not None:
        return "standalone"
    if _project_support_dir(root) is not None:
        return "project"
    return "unknown"


def _find_extension_dir(root):
    """Locate the OVLS extension directory within a package/installed root."""
    root = Path(root).expanduser().resolve()
    candidates = []
    standalone = _standalone_code_dir(root)
    if standalone is not None:
        candidates.append(standalone / "extension")
    support = _project_support_dir(root)
    if support is not None:
        # Project layouts keep extension as sibling of support (src/extension)
        # or inside the support dir in some layouts.
        candidates.append(support.parent / "extension")
        candidates.append(support / "extension")
    # Generic fallbacks (including installed-copy layouts)
    candidates.extend([
        root / EXTENSION_TREE,
        root / layout.PACKAGE_EXTENSION_TREE,
        root / "src" / "extension",
        root / "Development" / "Phase9_JSON_IPC" / "extension",
        root / "ovls" / "extension",
    ])
    seen = set()
    for candidate in candidates:
        try:
            key = str(candidate)
        except Exception:
            continue
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_dir() and (candidate / "index.js").is_file() and (candidate / "info.json").is_file():
            return candidate
    return None


def _iter_sources(package_root):
    """Yield (installed-relative-path, source-path) for all managed files.

    Supports both project-layout and standalone-layout package roots. In both
    cases relative paths match the layout of the installed/autonomous copy.
    """
    root = Path(package_root).expanduser().resolve()
    kind = _source_layout_kind(root)

    if kind == "standalone":
        code_dir = _standalone_code_dir(root)
        if code_dir is not None and code_dir.is_dir():
            # Include all managed files under ovls/ (py, js, json, assets, etc.)
            for path in sorted(code_dir.rglob("*")):
                if "__pycache__" in path.parts or not path.is_file():
                    continue
                yield path.relative_to(root), path
    elif kind == "project":
        support = _project_support_dir(root)
        if support is not None and support.is_dir():
            for path in sorted(support.rglob("*.py")):
                if "__pycache__" not in path.parts:
                    yield path.relative_to(root), path
            # Include non-Python assets inside support dir (e.g. assets/ovls.png)
            for path in sorted(support.rglob("*")):
                if "__pycache__" in path.parts or not path.is_file():
                    continue
                if path.suffix == ".py":
                    continue
                # Keep only known asset locations inside the support tree.
                try:
                    rel_under_support = path.relative_to(support)
                except ValueError:
                    continue
                if rel_under_support.parts[:1] == (ICON_DIRNAME,):
                    yield path.relative_to(root), path
        extension = _find_extension_dir(root)
        if extension is not None:
            # Preserve the extension path relative to root when possible.
            try:
                ext_rel_base = extension.relative_to(root)
            except ValueError:
                ext_rel_base = EXTENSION_TREE
            for path in sorted(extension.rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts:
                    try:
                        rel = ext_rel_base / path.relative_to(extension)
                    except ValueError:
                        rel = path.relative_to(root)
                    yield rel, path

    # Entry script and README live at the package root in both layouts.
    entry = root / ENTRY_SCRIPT
    if not entry.is_file():
        entry = root / "installer" / ENTRY_SCRIPT
    if entry.is_file():
        yield Path(ENTRY_SCRIPT), entry
    # Release packages must ship the installer guide, not the repository README.
    readme = root / "installer" / README_NAME
    if not readme.is_file():
        readme = root / README_NAME
    if readme.is_file():
        yield Path(README_NAME), readme


def _validate_source_set(sources, package_root):
    """Reject incomplete package sources that would produce a broken install.

    Standalone release packages must include the full runnable code set and
    extension; project-layout/minimal fixtures are accepted when they contain
    the entry module so existing package workflows keep working.
    """
    if not sources:
        raise ValueError(f"package has no files to install: {package_root}")
    rels = {str(Path(rel)).replace("\\", "/") for rel, _ in sources}
    has_ovls_py = any(r == "ovls.py" or r.endswith("/ovls.py") for r in rels)
    py_count = sum(1 for r in rels if r.endswith(".py"))
    has_extension = any(r.endswith("/extension/index.js") or r == "extension/index.js" for r in rels) and \
        any(r.endswith("/extension/info.json") or r == "extension/info.json" for r in rels)

    if not has_ovls_py:
        raise ValueError(
            f"package source is incomplete or unsupported layout: {package_root} "
            f"(ovls.py={has_ovls_py}, py_files={py_count}, extension={has_extension})"
        )

    kind = _source_layout_kind(package_root)
    if kind == "standalone":
        # Standalone release must install a complete, runnable OVLS copy.
        if py_count < 2 or not has_extension:
            raise ValueError(
                f"package source is incomplete or unsupported layout: {package_root} "
                f"(ovls.py={has_ovls_py}, py_files={py_count}, extension={has_extension})"
            )


def _parse_manifest(text):
    entries = {}
    for line in (text or "").splitlines():
        digest, _, relative = line.partition("  ")
        if digest and relative:
            entries[relative.strip()] = digest.strip()
    return entries


def _read_manifest(path=None):
    return _parse_manifest(_read_text(path or app_root() / MANIFEST_NAME))


def installed_entry_point():
    """Return ``ovls.py`` of the installed copy.

    The manifest is the truth: the copy may have been installed from a
    repository checkout (``src/linux-support``) or from the standalone
    package (``ovls/``). Historical ``Development/`` paths are legacy
    fallbacks only, not an active source.
    """
    root = app_root()
    for relative in _read_manifest():
        if relative == "ovls.py" or relative.endswith("/ovls.py"):
            return root / relative
    return root / OVLS_PY


def _manifest_text(entries):
    return "".join(f"{entries[key]}  {key}\n" for key in sorted(entries))


def _safe_target(root, relative):
    """Return the delete/copy target inside ``root`` or ``None``.

    Rejects absolute paths, empty paths and ``..``; also rejects any symlinked
    parent directory so a manifest entry cannot escape through a link.
    """
    root_path = Path(root)
    rel = Path(relative)
    if rel.is_absolute() or not rel.parts or any(part == ".." for part in rel.parts):
        return None
    # Resolving first rejects links whose final destination is outside root.
    try:
        root_real = Path(root_path).resolve(strict=True)
        target_real = (root_path / rel).resolve(strict=False)
        if os.path.commonpath([str(root_real), str(target_real)]) != str(root_real):
            return None
    except (OSError, ValueError):
        return None
    # A parent link must be rejected even when it resolves back inside root:
    # otherwise a manifest entry could reach a different managed file through
    # an internal alias. Check the original components, not the resolved path.
    candidate = root_path
    for part in rel.parts[:-1]:
        candidate = candidate / part
        if candidate.is_symlink():
            return None
    return Path(os.path.abspath(root_path / rel))


def _inside(target, root):
    try:
        target.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _remove_path(target, root):
    # Always verify containment before deletion, including for symlinks.
    if not _inside(target, root):
        return False
    if target.is_symlink():
        target.unlink()
        return True
    if target.is_file():
        target.unlink()
        return True
    return False


def _prune_empty_dirs(directory, root):
    """Remove empty directories from ``directory`` up to, not including, ``root``."""
    directory = Path(directory)
    while directory != root and _inside(directory, root):
        try:
            directory.rmdir()
        except OSError:
            return
        directory = directory.parent


def _version_from_core_text(text):
    """Read a single module-level VERSION string without executing the code."""
    try:
        tree = ast.parse(text or "")
    except SyntaxError:
        return None
    values = set()
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(target, ast.Name) and target.id == "VERSION" for target in node.targets):
            continue
        if not (isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            continue
        value = node.value.value.strip()
        if value:
            values.add(value)
    return next(iter(values)) if len(values) == 1 else None


def _version_from_core_file(path):
    """Read VERSION from an installed/staged core.py without importing it."""
    text = _read_text(path)
    return _version_from_core_text(text) if text is not None else None


def manifest_status():
    root = app_root()
    manifest = root / MANIFEST_NAME
    entries = _read_manifest(manifest)
    missing, modified, unsafe = [], [], []
    for relative, digest in entries.items():
        target = _safe_target(root, relative)
        if target is None:
            unsafe.append(relative)
            continue
        if target.is_symlink() or not target.is_file():
            missing.append(relative)
            continue
        try:
            current = _sha256(target)
        except OSError:
            modified.append(relative)
            continue
        if current != digest:
            modified.append(relative)
    # The installed core.py is the only version source; both project-layout
    # (src/linux-support/core.py) and standalone-layout (ovls/core.py) installs
    # are discovered through the manifest, without a second version constant.
    core_versions = set()
    for relative in sorted(entries):
        if Path(relative).name != "core.py":
            continue
        core_path = _safe_target(root, relative)
        if core_path is not None and core_path.is_file():
            value = _version_from_core_file(core_path)
            if value:
                core_versions.add(value)
    expected_version = next(iter(core_versions)) if len(core_versions) == 1 else None
    version_path = root / VERSION_NAME
    version_text = _read_text(version_path)
    if version_path.is_symlink():
        version_status = "unsafe"
    elif version_text is None:
        version_status = "missing"
    elif not version_text.strip():
        version_status = "empty"
    elif expected_version is None:
        version_status = "unknown"
    elif version_text.strip() == expected_version:
        version_status = "ok"
    else:
        version_status = "outdated"
    ok = bool(entries) and manifest.is_file() and version_status == "ok"
    ok = ok and not missing and not modified and not unsafe
    return {
        "status": "ok" if ok else "attention_required",
        "app": str(root),
        "manifest": str(manifest),
        "files": len(entries),
        "missing": missing,
        "modified": modified,
        "unsafe": unsafe,
        "version": version_text.strip() if version_text is not None else None,
        "expected_version": expected_version,
        "version_status": version_status,
    }


def _stamp():
    return datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")


def _mode(relative):
    return 0o755 if Path(relative).name in ("ovls.py", ENTRY_SCRIPT) else 0o644


def _version_from_staged_tree(staging, sources):
    """Read VERSION from the staged core.py, not from the running process."""
    for relative, _source in sources:
        path = staging / Path(relative)
        if path.name == "core.py" and path.is_file():
            return _version_from_core_file(path)
    return None


def copy_tree(package_root, stamp=None, dry_run=False):
    """Copy the package into ``app_root`` transactionally."""
    package = Path(package_root).expanduser().resolve()
    sources = list(_iter_sources(package))
    _validate_source_set(sources, package)
    root = app_root()
    root.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(
        prefix=f".ovls-stage-{os.getpid()}-", dir=str(root.parent)
    ))
    try:
        staged = {}
        for relative, source in sources:
            relative = Path(relative)
            destination = staging / relative
            _copy_file(source, destination)
            os.chmod(destination, _mode(relative))
            staged[str(relative)] = _sha256(destination)

        old_text = _read_text(root / MANIFEST_NAME)
        old = _parse_manifest(old_text)
        version_path = root / VERSION_NAME
        version_is_symlink = version_path.is_symlink()
        old_version = _read_text(version_path)
        new_version = _version_from_staged_tree(staging, sources)
        if not new_version:
            raise ValueError(
                f"staged package has no readable VERSION in core.py: {package}"
            )
        stale = sorted(set(old) - set(staged))
        changed = sorted(rel for rel in staged if old.get(rel) != staged[rel])
        if (
            not changed
            and not stale
            and old_text is not None
            and not version_is_symlink
            and (old_version or "").strip() == new_version
        ):
            return {
                "status": "unchanged",
                "app": str(root),
                "files": len(staged),
                "backup": None,
                "previous": True,
            }
        if dry_run:
            return {
                "status": "would_update" if old else "would_install",
                "app": str(root),
                "files": len(staged),
                "changed": changed,
                "stale": stale,
                "backup": None,
                "previous": old_text is not None,
            }

        stamp = stamp or _stamp()
        backup = backups_root() / stamp / "app"
        backup.mkdir(parents=True, exist_ok=True)
        _write_text(backup / OLD_MANIFEST, old_text or "")
        # Absence of VERSION.old is the marker that VERSION did not exist;
        # writing an empty string would turn "absent" into "empty" on rollback.
        if old_version is not None:
            _write_text(backup / OLD_VERSION, old_version)
        for relative in sorted(set(old) | set(changed) | set(stale)):
            target = _safe_target(root, relative)
            if target is None or target.is_symlink() or not target.is_file():
                continue
            saved = backup / relative
            saved.parent.mkdir(parents=True, exist_ok=True)
            _copy_file(target, saved)

        try:
            copied_files = []
            for relative in changed + stale:
                if _safe_target(root, relative) is None:
                    raise ValueError(f"unsafe path in manifest or package: {relative}")
            for relative in changed:
                target = _safe_target(root, relative)
                _copy_file(staging / relative, target)
                copied_files.append(relative)
                os.chmod(target, _mode(relative))
            for relative in stale:
                target = _safe_target(root, relative)
                if target is not None:
                    _remove_path(target, root)
                    _prune_empty_dirs(target.parent, root)
            _write_text(root / MANIFEST_NAME, _manifest_text(staged))
            _write_text(root / VERSION_NAME, new_version + "\n")
        except Exception:
            _restore_app(root, backup, copied_files)
            raise
        _cleanup_old_backups()

        return {
            "status": "updated" if old else "installed",
            "app": str(root),
            "files": len(staged),
            "changed": changed,
            "stale": stale,
            "backup": str(backup),
            "previous": bool(old_text),
        }
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _restore_app(root, backup, copied_files=None):
    """Restore the previous managed tree from ``backup`` (best effort)."""
    backup = Path(backup)
    old_text = _read_text(backup / OLD_MANIFEST)
    if not old_text or not old_text.strip():
        for relative in copied_files or []:
            target = _safe_target(root, relative)
            if target is not None:
                _remove_path(target, root)
        remove_copy(root)
        return
    old = _parse_manifest(old_text)
    current = _read_manifest(root / MANIFEST_NAME)
    # First, remove any files that were copied during the failed update
    # but are not in the old manifest (orphan files from failed update).
    if copied_files is not None:
        for relative in copied_files:
            target = _safe_target(root, relative)
            if target is not None:
                _remove_path(target, root)
    for relative in sorted(set(current) - set(old)):
        target = _safe_target(root, relative)
        if target is not None:
            _remove_path(target, root)
    for relative in sorted(old):
        saved = backup / relative
        if not saved.is_file() or saved.is_symlink():
            continue
        target = _safe_target(root, relative)
        if target is None:
            continue
        _copy_file(saved, target)
        os.chmod(target, _mode(relative))
    _write_text(root / MANIFEST_NAME, old_text)
    backup_version = backup / OLD_VERSION
    version_file = root / VERSION_NAME
    if backup_version.is_file():
        _write_text(version_file, _read_text(backup_version) or "")
    elif version_file.exists() or version_file.is_symlink():
        version_file.unlink()


def remove_copy(root=None):
    """Delete only manifest files; keep user files and ``backups/``."""
    root = Path(root) if root is not None else app_root()
    entries = _read_manifest(root / MANIFEST_NAME)
    removed, skipped = [], []
    for relative in sorted(entries):
        target = _safe_target(root, relative)
        if target is None:
            skipped.append(relative)
            continue
        try:
            if _remove_path(target, root):
                removed.append(relative)
            elif target.exists() or target.is_symlink():
                skipped.append(relative)
        except OSError:
            skipped.append(relative)
    for name in (MANIFEST_NAME, VERSION_NAME):
        try:
            (root / name).unlink()
        except OSError:
            pass
    _remove_runtime_artifacts(root)
    if root.is_dir():
        for current, _dirs, _files in os.walk(root, topdown=False, followlinks=False):
            path = Path(current)
            if path == root:
                continue
            try:
                path.rmdir()
            except OSError:
                pass
    return {
        "status": "ok",
        "app": str(root),
        "removed": removed,
        "skipped": skipped,
        "app_removed": not root.exists(),
        "backups_kept": backups_root().is_dir(),
    }


def _remove_empty_dir(root):
    """Remove an OVLS directory only when it is empty (or already gone)."""
    root = Path(root)
    if not root.exists():
        return True
    try:
        root.rmdir()
        return True
    except OSError:
        return False


def _is_log_file(name, base):
    """True for ``base`` itself or one of its rotated copies ``base.1``…``base.N``."""
    if name == base:
        return True
    prefix = base + "."
    if not name.startswith(prefix):
        return False
    number = name[len(prefix):]
    return number.isdigit() and 1 <= int(number) <= proton.LOG_BACKUP_COUNT


def _remove_log_files(directory, base):
    removed = []
    if not directory.is_dir():
        return removed
    for entry in directory.iterdir():
        if not _is_log_file(entry.name, base):
            continue
        if entry.is_file() and not entry.is_symlink():
            try:
                entry.unlink()
                removed.append(str(entry))
            except OSError:
                pass
    return removed


def _remove_pending_nxm_files(prefix=None):
    """Remove OVLS pending NXM handoff files from the current Vortex prefix.

    Only exact pending files in Vortex userData dirs inside ``prefix`` are
    candidates. Never scan other prefixes, other clients, or other locations.
    """
    removed = []
    if not prefix:
        return removed

    candidates = set()
    pending_name = "ovls-pending-nxm.json"
    pending_rel = Path("pfx") / "drive_c" / "users"

    try:
        base = Path(prefix).expanduser()
        prefix_root = base.resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        return removed

    def _collect_from_prefix(prefix_path):
        users_dirs = [prefix_path / pending_rel]
        direct = prefix_path / "drive_c" / "users"
        if direct != users_dirs[0]:
            users_dirs.append(direct)
        for users_dir in users_dirs:
            if users_dir.is_symlink():
                continue
            try:
                resolved_users_dir = users_dir.resolve()
                resolved_users_dir.relative_to(prefix_root)
            except (OSError, RuntimeError, ValueError):
                continue
            if not resolved_users_dir.is_dir():
                continue
            try:
                for user_dir in resolved_users_dir.iterdir():
                    if user_dir.is_symlink() or not user_dir.is_dir():
                        continue
                    candidate = user_dir / "AppData" / "Roaming" / "Vortex" / pending_name
                    candidates.add(candidate)
            except OSError:
                continue

    _collect_from_prefix(base)

    for p in sorted(candidates, key=lambda x: str(x)):
        if p.name != pending_name:
            continue
        # Strict safety: exact file, no symlink, no directory, no recursive delete.
        if p.is_symlink():
            continue
        try:
            resolved_p = p.resolve()
            resolved_p.relative_to(prefix_root)
        except (OSError, RuntimeError, ValueError):
            continue
        if not p.is_file():
            continue

        claim_dir = None
        try:
            claim_dir = Path(tempfile.mkdtemp(
                prefix=".ovls-pending-nxm-remove-",
                dir=str(resolved_p.parent),
            ))
            claimed = claim_dir / pending_name
            os.rename(p, claimed)
        except OSError:
            if claim_dir is not None:
                try:
                    claim_dir.rmdir()
                except OSError:
                    pass
            continue
        try:
            claimed.unlink()
            removed.append(str(p))
        except OSError:
            pass
        try:
            claim_dir.rmdir()
        except OSError:
            pass
    return removed


def _is_owned_watcher_file(name):
    """True for OVLS Heroic watcher logs/locks/temp leftovers."""
    if name == "watcher-launch.log":
        return True
    prefix = "watcher-launch.log."
    if name.startswith(prefix):
        suffix = name[len(prefix):]
        return suffix == "tmp" or (suffix.isdigit() and 1 <= int(suffix) <= proton.LOG_BACKUP_COUNT)
    if name.startswith(".watcher-launch.log.") and name.endswith(".tmp"):
        return True
    for base in (
        "refresh-heroic-discovery-",
        "refresh-lutris-discovery-",
        "refresh-bottles-discovery-",
        "refresh-epic-discovery-",
        "refresh-minigalaxy-discovery-",
    ):
        if name.startswith("." + base) and name.endswith(".tmp"):
            inner = name[len("." + base):-len(".tmp")]
            if inner:
                return True
            continue
        if not name.startswith(base):
            continue
        rest = name[len(base):]
        for suffix in (".log.tmp", ".log", ".lock"):
            if rest.endswith(suffix):
                return len(rest) > len(suffix)
    return False


_WATCHER_TYPES = (
    ("refresh-heroic-discovery-", "refresh-heroic-discovery"),
    ("refresh-lutris-discovery-", "refresh-lutris-discovery"),
    ("refresh-bottles-discovery-", "refresh-bottles-discovery"),
    ("refresh-epic-discovery-", "refresh-epic-discovery"),
    ("refresh-minigalaxy-discovery-", "refresh-minigalaxy-discovery"),
)


def _watcher_command_for_lock(name):
    if not name.endswith(".lock"):
        return None
    for base, command in _WATCHER_TYPES:
        rest = name[len(base):] if name.startswith(base) else ""
        if rest.endswith(".lock") and len(rest) > len(".lock"):
            return command
    return None


def _cmdline_tokens(cmdline):
    if "\0" in cmdline:
        return [token for token in cmdline.split("\0") if token]
    return [token for token in cmdline.strip().split() if token]


def _arg_value(tokens, name):
    prefix = name + "="
    for index, token in enumerate(tokens):
        if token == name and index + 1 < len(tokens):
            return tokens[index + 1]
        if token.startswith(prefix):
            return token[len(prefix):]
    return None


def _has_ovls_entrypoint(tokens):
    for index, token in enumerate(tokens):
        if token in ("ovls", "ovls.py", "ovls.py launcher"):
            return True
        if os.path.basename(token) in ("ovls", "ovls.py"):
            return True
        if token == "-m" and index + 1 < len(tokens) and tokens[index + 1] in ("ovls", "ovls.py"):
            return True
        if token in ("ovls", "ovls.py") and index + 1 < len(tokens) and tokens[index + 1] == "launcher":
            return True
    return False


def _matches_ovls_watcher(pid, command, target, start_time):
    if pid <= 0 or pid == os.getpid() or start_time is None or start_time < 0:
        return False
    try:
        import heroic_watcher
        if heroic_watcher._proc_start_time(pid) != start_time:
            return False
    except Exception:
        return False

    try:
        raw_cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
    except OSError:
        return False
    tokens = _cmdline_tokens(raw_cmdline)
    if not tokens or not _has_ovls_entrypoint(tokens) or command not in tokens or "--watch" not in tokens:
        return False
    prefix_arg = _arg_value(tokens, "--prefix")
    if prefix_arg is None:
        return False
    try:
        prefix_path = Path(prefix_arg).expanduser().resolve()
        target_path = Path(target).expanduser().resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        return False
    return str(prefix_path) == str(target_path)


def _kill_if_matching(pid, sig, command, target, start_time):
    if not _matches_ovls_watcher(pid, command, target, start_time):
        return False
    try:
        os.kill(pid, sig)
    except OSError:
        return False
    return True


def _stop_prefix_watchers(prefix):
    """Stop only verified OVLS discovery watchers for this exact prefix."""
    stopped = []
    state_dir = desktop.state_home() / APP_DIR
    if not state_dir.is_dir():
        return stopped
    try:
        target = str(Path(prefix).expanduser().resolve())
    except (OSError, RuntimeError, TypeError, ValueError):
        return stopped
    try:
        entries = sorted(state_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return stopped
    for entry in entries:
        command = _watcher_command_for_lock(entry.name) if entry.name.endswith(".lock") else None
        if command is None or not _is_owned_watcher_file(entry.name):
            continue
        try:
            lock_fields = entry.read_text(encoding="utf-8").strip().split()
            pid = int(lock_fields[0])
            start_time = int(lock_fields[1]) if len(lock_fields) > 1 else None
        except (OSError, ValueError, IndexError):
            continue
        if pid <= 0 or pid == os.getpid() or start_time is None:
            continue
        if not _kill_if_matching(pid, signal.SIGTERM, command, target, start_time):
            continue
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if not _matches_ovls_watcher(pid, command, target, start_time):
                break
            time.sleep(0.05)
        else:
            _kill_if_matching(pid, signal.SIGKILL, command, target, start_time)
        stopped.append(pid)
    return stopped


def remove_user_logs(prefix=None):
    """Delete OVLS launch/NXM logs and their rotations outside the code copy.

    ``launch.log`` lives in the state home and ``nxm.log`` in the data home.
    Only exact OVLS names are removed; anything else in those directories is kept.
    ``prefix`` is the prefix being uninstalled, used to remove its pending NXM
    handoff file even if launcher metadata is already gone.
    """
    removed = []
    state_dir = desktop.state_home() / APP_DIR
    data_dir = desktop.data_home() / APP_DIR
    removed += _remove_log_files(state_dir, "launch.log")
    removed += _remove_log_files(data_dir, "nxm.log")
    removed += _remove_log_files(data_dir, "nxm-direct.log")
    # Heroic/Lutris watcher: per-prefix logs/locks + temp leftovers (and watcher-launch.log).
    if state_dir.is_dir():
        for entry in sorted(state_dir.iterdir(), key=lambda p: p.name):
            if not _is_owned_watcher_file(entry.name):
                continue
            if entry.is_file() and not entry.is_symlink():
                try:
                    entry.unlink()
                    removed.append(str(entry))
                except OSError:
                    pass
    removed += _remove_pending_nxm_files(prefix)
    for directory in (state_dir, data_dir):
        try:
            directory.rmdir()
        except OSError:
            pass
    return {"removed": removed}


def _remove_runtime_artifacts(root):
    """Delete only OVLS-generated runtime files (logs, pycache) from the copy."""
    root = Path(root)
    for current, _dirs, files in os.walk(root, topdown=False, followlinks=False):
        path = Path(current)
        if path != root and path.name == "__pycache__" and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
            continue
        for name in files:
            if not _is_log_file(name, "ovls.log"):
                continue
            target = path / name
            if target.is_file() and not target.is_symlink():
                try:
                    target.unlink()
                except OSError:
                    pass


def _backup_root(stamp):
    return str(backups_root() / stamp / "extension")


def _baseline_still_needed(path):
    """True when a baseline/pending file still holds data for later restores."""
    path = Path(path)
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True  # unreadable: never delete blindly
    if not isinstance(data, dict):
        return True
    if "entries" in data:
        return bool(data.get("entries"))
    if "items" in data:
        return bool(data.get("items"))
    return False


def remove_backups(root=None, force=False):
    """Delete OVLS backup snapshots and baselines after reporting.

    Recognized OVLS-owned entries: snapshot directories named with the package
    stamp (``_stamp()``), Heroic integration snapshots (compact 14-digit stamp
    containing a ``heroic/`` directory), and the Steam/Heroic/Lutris baseline
    and pending files. A baseline is removed only when nothing is left to
    restore, so backups of other Vortex prefixes are kept. Unknown files in
    ``backups/`` are kept: they are not OVLS-owned. With ``force=True`` (full
    uninstall, where the host copy that could restore from baselines is being
    deleted too) baselines are removed even when they still hold entries.
    """
    root = Path(root) if root is not None else backups_root()
    removed = []
    if not root.is_dir() or root.is_symlink():
        return {"path": str(root), "removed": removed, "exists": root.exists()}
    try:
        entries = list(root.iterdir())
    except OSError:
        return {"path": str(root), "removed": removed, "exists": root.exists()}
    baseline_names = [
        steam_shortcuts.BASELINE_NAME,
        steam_shortcuts.PENDING_NAME,
        heroic_shortcuts.BASELINE_NAME,
    ]
    for module_name in ("lutris_hooks", "lutris_shortcuts", "bottles_artwork", "bottles_hooks", "bottles_env"):
        try:
            module = __import__(module_name)
        except Exception:
            continue
        baseline_names.append(module.BASELINE_NAME)
    media_dir = root / "lutris-media"
    yaml_dir = root / "lutris-yaml"
    for entry in entries:
        if entry.is_symlink():
            continue
        if entry.is_dir():
            if entry == media_dir:
                try:
                    entry.rmdir()  # only when its restore copies are gone
                    removed.append(str(entry))
                except OSError:
                    pass
                continue
            if entry == yaml_dir:
                try:
                    shutil.rmtree(entry)
                    removed.append(str(entry))
                except OSError:
                    pass
                continue
            hero = _HEROIC_BACKUP_STAMP_RE.match(entry.name) and (
                entry / "heroic"
            ).is_dir()
            if not _BACKUP_STAMP_RE.match(entry.name) and not hero:
                continue
        if entry.is_file():
            if entry.name not in baseline_names:
                continue
            if entry.name == steam_shortcuts.PENDING_NAME:
                # A pending restore is only useful while a Steam baseline exists.
                baseline_file = root / steam_shortcuts.BASELINE_NAME
                if not force and _baseline_still_needed(entry) and _baseline_still_needed(baseline_file):
                    continue
            elif not force and _baseline_still_needed(entry):
                continue
        try:
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()
            removed.append(str(entry))
        except OSError:
            pass
    try:
        root.rmdir()
    except OSError:
        pass
    return {"path": str(root), "removed": removed, "exists": root.exists()}


def _remove_update_cache_files():
    """Remove the update cache and its atomic-write leftovers."""
    removed = []
    try:
        updater.invalidate_cache()
    except OSError:
        pass
    cache = updater.cache_path()
    directory = cache.parent
    if not directory.is_dir():
        return removed
    pattern = re.compile(
        r"\.update-check-\d{1,10}-[a-z0-9_]{8}\.tmp\Z"
    )
    try:
        entries = list(directory.iterdir())
    except OSError:
        return removed
    for entry in entries:
        if not pattern.match(entry.name) or entry.is_symlink() or not entry.is_file():
            continue
        try:
            entry.unlink()
            removed.append(str(entry))
        except OSError:
            pass
    return removed


def _remove_owned_temp_files():
    """Remove OVLS-created files in the system temporary directory."""
    removed = []
    directory = Path(tempfile.gettempdir())
    update_dir = re.compile(r"ovls-update-\d{1,10}-[a-z0-9_]{8}\Z")
    help_file = re.compile(r"ovls-help-[a-z0-9_]{8}\.txt\Z")
    try:
        entries = list(directory.iterdir())
    except OSError:
        return removed
    for entry in entries:
        if entry.is_symlink():
            continue
        if entry.is_dir() and update_dir.match(entry.name):
            try:
                shutil.rmtree(entry)
                removed.append(str(entry))
            except OSError:
                pass
        elif entry.is_file() and help_file.match(entry.name):
            try:
                entry.unlink()
                removed.append(str(entry))
            except OSError:
                pass
    return removed


def _remove_owned_probe_files():
    """Remove diagnostic probes proven to belong to OVLS.

    Covers legacy hardcoded probe names (same name/type/content proof as
    before) in OVLS directories and Steam roots, plus unique-named probes
    recorded in the diagnostic registry at creation time (crash leftovers
    in Steam roots and arbitrary ``check-fs`` paths), which are removed
    only when their recorded device/inode still matches.
    """
    removed = []
    directories = [
        app_root(),
        desktop.data_home(),
        desktop.config_home(),
        desktop.state_home(),
    ]
    try:
        for install in steam.find_all_steam_roots():
            root = install.get("root") if isinstance(install, dict) else None
            if root:
                directories.append(Path(root))
    except Exception:
        pass
    for directory in directories:
        directory = Path(directory)
        case_dir = directory / ".ovls_case_test"
        if case_dir.is_dir() and not case_dir.is_symlink():
            try:
                if not any(case_dir.iterdir()):
                    case_dir.rmdir()
                    removed.append(str(case_dir))
            except OSError:
                pass
        for name in (".ovls_hardlink_src", ".ovls_hardlink_dst"):
            path = directory / name
            if not path.is_file() or path.is_symlink():
                continue
            try:
                if path.read_bytes() != b"test":
                    continue
                path.unlink()
                removed.append(str(path))
            except OSError:
                pass
    try:
        removed.extend(filesystem.cleanup_recorded_probes())
    except Exception:
        pass
    return removed


def _remove_refresher_scripts():
    """Remove OVLS refresher scripts from the data bin directory.

    The hooks' own restore removes its script only when its baseline
    empties; a full uninstall deletes the host copy, so leftover scripts
    of other integrations are removed here as OVLS-owned files.
    """
    removed = []
    bin_dir = desktop.data_home() / APP_DIR / "bin"
    names = []
    for module_name, attr in (
        ("heroic_hooks", "REFRESHER_SCRIPT_NAME"),
        ("lutris_hooks", "SCRIPT_NAME"),
        ("bottles_hooks", "SCRIPT_NAME"),
    ):
        try:
            names.append(getattr(__import__(module_name), attr))
        except Exception:
            continue
    for name in names:
        path = bin_dir / name
        if path.is_file() and not path.is_symlink():
            try:
                path.unlink()
                removed.append(str(path))
            except OSError:
                pass
    return removed


def _remove_registry_backups(prefix):
    """Remove only Wine-registry backups and temps created by OVLS."""
    removed = []
    if not prefix:
        return removed
    system_reg = Path(prefix) / "pfx" / "system.reg"
    if not system_reg.is_file():
        # Plain Wine prefixes (classic Bottles bottles) keep system.reg at
        # the prefix root instead of under pfx/.
        direct_reg = Path(prefix) / "system.reg"
        if direct_reg.is_file():
            system_reg = direct_reg
    backup = system_reg.with_name(system_reg.name + ".ovls-backup")
    if backup.is_file() and not backup.is_symlink():
        try:
            backup.unlink()
            removed.append(str(backup))
        except OSError:
            pass
    directory = system_reg.parent
    pattern = re.compile(r"\.system\.reg-\d{1,10}-[a-z0-9_]{8}\.ovls\.tmp\Z")
    if not directory.is_dir():
        return removed
    try:
        entries = list(directory.iterdir())
    except OSError:
        return removed
    for entry in entries:
        if not pattern.match(entry.name) or entry.is_symlink() or not entry.is_file():
            continue
        try:
            entry.unlink()
            removed.append(str(entry))
        except OSError:
            pass
    return removed


def _is_heroic_vortex_prefix(prefix):
    """True when prefix is a Heroic-managed Vortex prefix."""
    if not prefix:
        return False
    try:
        import heroic
        if heroic.vortex_prefix_info(prefix) is not None:
            return True
        info, _err = heroic.find_heroic_vortex_sideload_app(prefix)
        return info is not None
    except Exception:
        return False


def _is_lutris_vortex_prefix(prefix):
    """True when prefix is a Lutris-managed Vortex prefix."""
    if not prefix:
        return False
    try:
        import lutris
        return lutris.vortex_prefix_info(prefix) is not None
    except Exception:
        return False


def _is_bottles_vortex_prefix(prefix):
    """True when prefix is a Bottles-managed Vortex prefix."""
    if not prefix:
        return False
    try:
        import bottles
        return bottles.vortex_prefix_info(prefix) is not None
    except Exception:
        return False


def _prefix_kind(prefix):
    """Classify a Vortex prefix: 'heroic', 'lutris', 'bottles' or 'steam'."""
    if _is_heroic_vortex_prefix(prefix):
        return "heroic"
    if prefix and steam_shortcuts.appid_from_prefix(prefix) is not None:
        # A prefix with a Steam shortcut entry keeps the Steam integration.
        return "steam"
    if _is_lutris_vortex_prefix(prefix):
        return "lutris"
    if _is_bottles_vortex_prefix(prefix):
        return "bottles"
    return "steam"


def _steam_cancel_result(target_prefix):
    """Operation cancelled before any component changed."""
    return {
        "status": "cancelled",
        "reason": "steam_running",
        "message": (
            "Steam was still open after "
            f"{steam_shortcuts.STEAM_WAIT_SECONDS} seconds; "
            "nothing was installed or changed."
        ),
        "prefix": str(target_prefix) if target_prefix else None,
        "prefix_kind": "steam",
        "copy": {"status": "skipped"},
        "installation": {"status": "skipped", "extension": {"status": "skipped"}},
        "nxm_handler": {"status": "skipped"},
        "shortcuts": {"status": "skipped"},
        "steam_shortcut": {
            "status": "skipped",
            "reason": "steam_running",
            "artwork": {"status": "skipped", "reason": "steam_running"},
        },
        "heroic_shortcut": {"status": "skipped", "reason": "not_applicable", "app_name": None},
    }


def _heroic_cancel_result(target_prefix, reason="heroic_running_timeout"):
    """Operation cancelled before any component changed."""
    message = (
        "Heroic was still open after "
        f"{heroic_shortcuts.HEROIC_WAIT_SECONDS} seconds; "
        "nothing was installed or changed."
    )
    if reason == "heroic_state_unknown":
        message = (
            "Heroic running state could not be determined safely; "
            "nothing was installed or changed."
        )
    return {
        "status": "cancelled",
        "reason": reason,
        "message": message,
        "prefix": str(target_prefix) if target_prefix else None,
        "prefix_kind": "heroic",
        "copy": {"status": "skipped"},
        "installation": {"status": "skipped", "extension": {"status": "skipped"}},
        "nxm_handler": {"status": "skipped"},
        "shortcuts": {"status": "skipped"},
        "steam_shortcut": {"status": "skipped", "reason": "not_applicable", "appid": None},
        "heroic_shortcut": {
            "status": "skipped",
            "reason": reason,
            "app_name": None,
        },
    }


def _lutris_cancel_result(target_prefix, reason="lutris_running_timeout"):
    """Operation cancelled before any Lutris-managed value changed."""
    import lutris_wait

    message = (
        "Lutris was still open after "
        f"{lutris_wait.LUTRIS_WAIT_SECONDS} seconds; "
        "nothing was installed or changed."
    )
    if reason == "lutris_state_unknown":
        message = (
            "Lutris running state could not be determined safely; "
            "nothing was installed or changed."
        )
    return {
        "status": "cancelled",
        "reason": reason,
        "message": message,
        "prefix": str(target_prefix) if target_prefix else None,
        "prefix_kind": "lutris",
        "copy": {"status": "skipped"},
        "installation": {"status": "skipped", "extension": {"status": "skipped"}},
        "nxm_handler": {"status": "skipped"},
        "shortcuts": {"status": "skipped"},
        "steam_shortcut": {"status": "skipped", "reason": "managed_by_lutris", "appid": None},
        "heroic_shortcut": {"status": "skipped", "reason": "not_applicable", "app_name": None},
    }


def install(package_root=None, prefix=None, dry_run=False, update=False):
    package = Path(package_root).expanduser().resolve() if package_root else layout.ROOT
    root = app_root()
    try:
        same = root.exists() and package == root.resolve()
    except OSError:
        same = False
    if same and not update:
        raise ValueError(
            "Run install from the package directory, not from the installed copy; "
            "use update to refresh the installed components"
        )
    if update and not (root / MANIFEST_NAME).is_file():
        raise ValueError("OVLS is not installed; run install first")
    target_prefix = detect_prefix(prefix)
    if target_prefix is None:
        raise ValueError(prefix_search_message(prefix))

    prefix_kind = _prefix_kind(target_prefix)
    heroic_prefix = prefix_kind == "heroic"
    lutris_prefix = prefix_kind == "lutris"
    bottles_prefix = prefix_kind == "bottles"
    steam_managed = steam_shortcuts.appid_from_prefix(target_prefix) is not None
    steam_wait = prefix_kind == "steam" and steam_managed
    if not dry_run and steam_wait and not steam_shortcuts.wait_until_closed():
        return _steam_cancel_result(target_prefix)
    if not dry_run and heroic_prefix:
        try:
            heroic_closed = heroic_shortcuts.wait_until_closed()
        except RuntimeError as exc:
            return _heroic_cancel_result(target_prefix, reason=str(exc) or "heroic_state_unknown")
        if not heroic_closed:
            return _heroic_cancel_result(target_prefix)
    if not dry_run and _is_lutris_vortex_prefix(target_prefix):
        try:
            import lutris_wait
            lutris_closed = lutris_wait.wait_until_closed()
        except RuntimeError as exc:
            return _lutris_cancel_result(target_prefix, reason=str(exc) or "lutris_state_unknown")
        if not lutris_closed:
            return _lutris_cancel_result(target_prefix)

    stamp = _stamp()
    if same:
        # Self-refresh from the installed copy: never copy the package over
        # itself and never start staging. Only the prefix integration and the
        # shortcuts are re-applied.
        copy_result = {
            "status": "unchanged",
            "app": str(root),
            "files": len(_read_manifest()),
            "backup": None,
            "previous": True,
            "refresh": True,
        }
        state = manifest_status()
        if state["version_status"] != "ok" and state["expected_version"]:
            if dry_run:
                copy_result["status"] = "would_update"
                copy_result["version_repair"] = {
                    "current": state["version"],
                    "expected": state["expected_version"],
                }
            else:
                _write_text(root / VERSION_NAME, state["expected_version"] + "\n")
    else:
        copy_result = copy_tree(package, stamp=stamp, dry_run=dry_run)
    package_ext = _find_extension_dir(package)
    if package_ext is None:
        package_ext = _find_extension_dir(root) or (package / EXTENSION_TREE)
    if dry_run:
        install_result = installer.install(
            str(target_prefix),
            str(package_ext),
            dry_run=True,
            with_desktop=False,
        )
        handler = desktop.install_handler(
            str(target_prefix),
            str(package),
            dry_run=True,
            ovls_py=str(installed_entry_point() if same else (root / OVLS_PY)),
        )
        if heroic_prefix:
            steam_shortcut = {"status": "skipped", "reason": "not_applicable", "appid": None}
            try:
                heroic_shortcut = heroic_shortcuts.integrate(
                    target_prefix, stamp=stamp, dry_run=True, wait=False,
                )
            except Exception as exc:
                heroic_shortcut = {
                    "status": "attention_required", "reason": str(exc),
                    "app_name": None, "changed": False,
                }
        elif lutris_prefix:
            steam_shortcut = {"status": "skipped", "reason": "managed_by_lutris", "appid": None}
            heroic_shortcut = {"status": "skipped", "reason": "not_applicable", "app_name": None}
        elif bottles_prefix:
            steam_shortcut = {"status": "skipped", "reason": "managed_by_bottles", "appid": None}
            heroic_shortcut = {"status": "skipped", "reason": "not_applicable", "app_name": None}
        else:
            try:
                steam_shortcut = steam_shortcuts.integrate(
                    target_prefix,
                    saved_appid=load_steam_shortcut_appid(),
                    stamp=stamp,
                    dry_run=True,
                    wait=False,
                )
            except Exception as exc:
                steam_shortcut = {
                    "status": "attention_required", "reason": str(exc),
                    "appid": None, "path": None, "backup": None, "changed": False,
                }
            heroic_shortcut = {"status": "skipped", "reason": "not_applicable", "app_name": None}
        return {
            "status": install_result.get("status", "ok"),
            "dry_run": True,
            "prefix": str(target_prefix),
            "prefix_kind": prefix_kind,
            "copy": copy_result,
            "installation": install_result,
            "nxm_handler": handler,
            "shortcuts": shortcuts.install(dry_run=True),
            "steam_shortcut": steam_shortcut,
            "heroic_shortcut": heroic_shortcut,
        }

    if not dry_run:
        try:
            _cleanup_orphaned_staging_dirs(root.parent)
        except Exception:
            pass
    installed_ext = _find_extension_dir(root) or package_ext

    def _rollback_shared_copy():
        """Undo this call's copy_tree; never remove a self-refresh copy."""
        if same:
            return False
        if copy_result.get("backup"):
            _restore_app(root, Path(copy_result["backup"]))
            return True
        if not copy_result.get("previous"):
            remove_copy(root)
            return True
        return False

    try:
        install_result = installer.install(
            str(target_prefix),
            str(installed_ext),
            backup_root=_backup_root(stamp),
            with_desktop=False,
        )
        if install_result.get("status") != "ok":
            # installer.install reports a refused Extension by return value,
            # not by exception. Roll the shared copy back and stop before
            # the handler or any later component changes further state.
            rolled_back = _rollback_shared_copy()
            skipped = {"status": "skipped", "reason": "extension_attention_required"}
            return {
                "status": install_result.get("status", "attention_required"),
                "prefix": str(target_prefix),
                "prefix_kind": prefix_kind,
                "copy": {**copy_result, "rolled_back": rolled_back},
                "installation": install_result,
                "nxm_handler": dict(skipped),
                "shortcuts": {
                    **skipped,
                    "installed_code": str(root / OVLS_PY),
                    "written": [],
                    "would_write": [],
                    "skipped": [],
                    "shortcuts": [],
                },
                "steam_shortcut": {**skipped, "appid": None},
                "heroic_shortcut": {**skipped, "app_name": None},
                "heroic_discovery_snapshot": dict(skipped),
                "lutris_discovery_snapshot": dict(skipped),
                "bottles_discovery_snapshot": dict(skipped),
                "epic_managed_discovery": dict(skipped),
                "minigalaxy_managed_discovery": dict(skipped),
                "lutris_prelaunch": dict(skipped),
                "lutris_shortcut": dict(skipped),
                "bottles_artwork": {**skipped, "entries": []},
                "bottles_prelaunch": dict(skipped),
                "bottles_env": {**skipped, "entries": []},
            }
        handler = desktop.install_handler(
            str(target_prefix),
            str(package),
            ovls_py=str(installed_entry_point()),
        )
        state = manifest_status()
        if state["status"] != "ok":
            raise ValueError(
                "Installed copy failed post-install verification "
                f"({state['status']}, version={state['version']}, "
                f"expected={state['expected_version']}, "
                f"missing={state['missing']}, modified={state['modified']}, "
                f"unsafe={state['unsafe']})"
            )
    except Exception:
        _rollback_shared_copy()
        raise
    try:
        shortcut_result = shortcuts.install()
    except OSError as exc:
        shortcut_result = {
            "status": "attention_required",
            "reason": str(exc),
            "installed_code": str(root / OVLS_PY),
            "written": [],
            "would_write": [],
            "skipped": [],
            "shortcuts": [],
        }
    if heroic_prefix:
        steam_shortcut = {"status": "skipped", "reason": "not_applicable", "appid": None}
        try:
            heroic_shortcut = heroic_shortcuts.integrate(
                target_prefix, stamp=stamp, wait=True,
            )
        except Exception as exc:
            heroic_shortcut = {
                "status": "attention_required", "reason": str(exc),
                "app_name": None, "changed": False,
            }
    elif lutris_prefix:
        steam_shortcut = {"status": "skipped", "reason": "managed_by_lutris", "appid": None}
        heroic_shortcut = {"status": "skipped", "reason": "not_applicable", "app_name": None}
    elif bottles_prefix:
        steam_shortcut = {"status": "skipped", "reason": "managed_by_bottles", "appid": None}
        heroic_shortcut = {"status": "skipped", "reason": "not_applicable", "app_name": None}
    elif steam_managed:
        try:
            steam_shortcut = steam_shortcuts.integrate(
                target_prefix,
                saved_appid=load_steam_shortcut_appid(),
                stamp=stamp,
                wait=True,
            )
        except Exception as exc:
            steam_shortcut = {
                "status": "attention_required", "reason": str(exc),
                "appid": None, "path": None, "backup": None, "changed": False,
            }
        heroic_shortcut = {"status": "skipped", "reason": "not_applicable", "app_name": None}
    else:
        steam_shortcut = {"status": "skipped", "reason": "not_applicable", "appid": None}
        heroic_shortcut = {"status": "skipped", "reason": "not_applicable", "app_name": None}
    save_prefix(target_prefix, steam_shortcut_appid=steam_shortcut.get("appid"))
    heroic_discovery_snapshot = {"status": "skipped", "reason": "not_attempted"}
    try:
        heroic_discovery_snapshot = extension_installer.refresh_heroic_snapshot(
            str(target_prefix)
        )
    except Exception as exc:
        heroic_discovery_snapshot = {"status": "error", "reason": str(exc)}
    lutris_discovery_snapshot = {"status": "skipped", "reason": "not_attempted"}
    try:
        lutris_discovery_snapshot = extension_installer.refresh_lutris_snapshot(
            str(target_prefix)
        )
    except Exception as exc:
        lutris_discovery_snapshot = {"status": "error", "reason": str(exc)}
    bottles_discovery_snapshot = {"status": "skipped", "reason": "not_attempted"}
    try:
        bottles_discovery_snapshot = extension_installer.refresh_bottles_snapshot(
            str(target_prefix)
        )
    except Exception as exc:
        bottles_discovery_snapshot = {"status": "error", "reason": str(exc)}
    epic_managed_discovery = {"status": "skipped", "reason": "not_attempted"}
    try:
        epic_managed_discovery = extension_installer.refresh_epic_managed_games(
            str(target_prefix)
        )
    except Exception as exc:
        epic_managed_discovery = {"status": "error", "reason": str(exc)}
    minigalaxy_managed_discovery = {"status": "skipped", "reason": "not_attempted"}
    try:
        minigalaxy_managed_discovery = extension_installer.refresh_minigalaxy_managed_games(
            str(target_prefix)
        )
    except Exception as exc:
        minigalaxy_managed_discovery = {"status": "error", "reason": str(exc)}
    lutris_prelaunch = {"status": "skipped", "reason": "not_attempted"}
    try:
        import lutris_hooks
        lutris_prelaunch = lutris_hooks.install(prefix=str(target_prefix))
    except Exception as exc:
        lutris_prelaunch = {"status": "attention_required", "reason": str(exc)}
    lutris_shortcut = {"status": "skipped", "reason": "not_attempted"}
    try:
        import lutris_shortcuts
        lutris_shortcut = lutris_shortcuts.integrate(prefix=str(target_prefix))
    except Exception as exc:
        lutris_shortcut = {"status": "attention_required", "reason": str(exc)}
    bottles_artwork = {"status": "skipped", "reason": "not_bottles_prefix", "entries": []}
    if bottles_prefix:
        try:
            import bottles_artwork as _bottles_artwork
            bottles_artwork = _bottles_artwork.sync_vortex_artwork(str(target_prefix))
        except Exception as exc:
            bottles_artwork = {"status": "attention_required", "reason": str(exc), "entries": []}
    bottles_prelaunch = {"status": "skipped", "reason": "not_attempted"}
    try:
        import bottles_hooks
        bottles_prelaunch = bottles_hooks.install(prefix=str(target_prefix))
    except Exception as exc:
        bottles_prelaunch = {"status": "attention_required", "reason": str(exc)}
    bottles_env = {"status": "skipped", "reason": "not_bottles_prefix", "entries": []}
    if bottles_prefix:
        try:
            import bottles_env as _bottles_env
            bottles_env = _bottles_env.install(prefix=str(target_prefix))
        except Exception as exc:
            bottles_env = {"status": "attention_required", "reason": str(exc), "entries": []}
    return {
        "status": install_result.get("status", "ok"),
        "prefix": str(target_prefix),
        "prefix_kind": prefix_kind,
        "copy": copy_result,
        "installation": install_result,
        "nxm_handler": handler,
        "shortcuts": shortcut_result,
        "steam_shortcut": steam_shortcut,
        "heroic_shortcut": heroic_shortcut,
        "heroic_discovery_snapshot": heroic_discovery_snapshot,
        "lutris_discovery_snapshot": lutris_discovery_snapshot,
        "bottles_discovery_snapshot": bottles_discovery_snapshot,
        "epic_managed_discovery": epic_managed_discovery,
        "minigalaxy_managed_discovery": minigalaxy_managed_discovery,
        "lutris_prelaunch": lutris_prelaunch,
        "lutris_shortcut": lutris_shortcut,
        "bottles_artwork": bottles_artwork,
        "bottles_prelaunch": bottles_prelaunch,
        "bottles_env": bottles_env,
    }


def verify(prefix=None):
    target_prefix = detect_prefix(prefix)
    copy_state = manifest_status()
    shortcut_state = shortcuts.status()
    prefix_kind = _prefix_kind(target_prefix) if target_prefix else "steam"
    heroic_prefix = prefix_kind == "heroic"
    lutris_prefix = prefix_kind == "lutris"
    bottles_prefix = prefix_kind == "bottles"
    steam_managed = (
        steam_shortcuts.appid_from_prefix(target_prefix) is not None
        or load_steam_shortcut_appid() is not None
    ) if target_prefix else False

    if heroic_prefix:
        steam_shortcut_state = {"status": "skipped", "reason": "not_applicable", "appid": None}
        try:
            heroic_shortcut_state = heroic_shortcuts.status(target_prefix)
        except Exception as exc:
            heroic_shortcut_state = {"status": "attention_required", "reason": str(exc), "app_name": None}
    elif lutris_prefix:
        steam_shortcut_state = {"status": "skipped", "reason": "managed_by_lutris", "appid": None}
        heroic_shortcut_state = {"status": "skipped", "reason": "not_applicable", "app_name": None}
    elif bottles_prefix:
        steam_shortcut_state = {"status": "skipped", "reason": "managed_by_bottles", "appid": None}
        heroic_shortcut_state = {"status": "skipped", "reason": "not_applicable", "app_name": None}
    elif steam_managed:
        try:
            steam_shortcut_state = steam_shortcuts.status(
                target_prefix, saved_appid=load_steam_shortcut_appid()
            )
        except Exception as exc:
            steam_shortcut_state = {
                "status": "attention_required", "reason": str(exc),
                "appid": None, "path": None,
            }
        heroic_shortcut_state = {"status": "skipped", "reason": "not_applicable", "app_name": None}
    else:
        steam_shortcut_state = {"status": "skipped", "reason": "not_applicable", "appid": None}
        heroic_shortcut_state = {"status": "skipped", "reason": "not_applicable", "app_name": None}

    wrapper = desktop._wrapper_path()
    wrapper_text = _read_text(wrapper) or ""
    autonomous = str(installed_entry_point()) in wrapper_text
    extension_dir = _find_extension_dir(app_root()) or (app_root() / EXTENSION_TREE)
    if target_prefix is None:
        return {
            "status": "attention_required",
            "reason": "prefix_not_found",
            "message": prefix_search_message(prefix),
            "prefix": None,
            "prefix_kind": "unknown",
            "copy": copy_state,
            "shortcuts": shortcut_state,
            "steam_shortcut": {"status": "skipped", "reason": "not_applicable"},
            "heroic_shortcut": {"status": "skipped", "reason": "not_applicable"},
            "nxm_handler": {"wrapper": str(wrapper), "autonomous": autonomous},
        }
    try:
        installed = installer.verify(
            str(target_prefix),
            str(extension_dir),
            with_desktop=True,
        )
    except (OSError, ValueError) as exc:
        return {
            "status": "attention_required",
            "reason": str(exc),
            "prefix": str(target_prefix),
            "prefix_kind": prefix_kind,
            "copy": copy_state,
            "shortcuts": shortcut_state,
            "steam_shortcut": steam_shortcut_state,
            "heroic_shortcut": heroic_shortcut_state,
            "nxm_handler": {"wrapper": str(wrapper), "autonomous": autonomous},
        }

    heroic_discovery_snapshot = {"status": "skipped", "reason": "not_attempted"}
    try:
        heroic_discovery_snapshot = extension_installer.refresh_heroic_snapshot(
            str(target_prefix)
        )
    except Exception as exc:
        heroic_discovery_snapshot = {"status": "error", "reason": str(exc)}
    lutris_discovery_snapshot = {"status": "skipped", "reason": "not_attempted"}
    try:
        lutris_discovery_snapshot = extension_installer.refresh_lutris_snapshot(
            str(target_prefix)
        )
    except Exception as exc:
        lutris_discovery_snapshot = {"status": "error", "reason": str(exc)}
    bottles_discovery_snapshot = {"status": "skipped", "reason": "not_attempted"}
    try:
        bottles_discovery_snapshot = extension_installer.refresh_bottles_snapshot(
            str(target_prefix)
        )
    except Exception as exc:
        bottles_discovery_snapshot = {"status": "error", "reason": str(exc)}
    epic_managed_discovery = {"status": "skipped", "reason": "not_attempted"}
    try:
        epic_managed_discovery = extension_installer.refresh_epic_managed_games(
            str(target_prefix)
        )
    except Exception as exc:
        epic_managed_discovery = {"status": "error", "reason": str(exc)}
    minigalaxy_managed_discovery = {"status": "skipped", "reason": "not_attempted"}
    try:
        minigalaxy_managed_discovery = extension_installer.refresh_minigalaxy_managed_games(
            str(target_prefix)
        )
    except Exception as exc:
        minigalaxy_managed_discovery = {"status": "error", "reason": str(exc)}
    lutris_prelaunch = {"status": "skipped", "reason": "not_attempted"}
    try:
        import lutris_hooks
        lutris_prelaunch = lutris_hooks.status(prefix=str(target_prefix))
    except Exception as exc:
        lutris_prelaunch = {"status": "attention_required", "reason": str(exc)}
    lutris_shortcut = {"status": "skipped", "reason": "not_attempted"}
    try:
        import lutris_shortcuts
        lutris_shortcut = lutris_shortcuts.status(prefix=str(target_prefix))
    except Exception as exc:
        lutris_shortcut = {"status": "attention_required", "reason": str(exc)}
    bottles_artwork = {"status": "skipped", "reason": "not_bottles_prefix", "entries": []}
    if bottles_prefix:
        try:
            import bottles_artwork as _bottles_artwork
            bottles_artwork = _bottles_artwork.status(str(target_prefix))
        except Exception as exc:
            bottles_artwork = {"status": "attention_required", "reason": str(exc), "entries": []}
    bottles_prelaunch = {"status": "skipped", "reason": "not_attempted"}
    try:
        import bottles_hooks
        bottles_prelaunch = bottles_hooks.status(prefix=str(target_prefix))
    except Exception as exc:
        bottles_prelaunch = {"status": "attention_required", "reason": str(exc)}
    bottles_env = {"status": "skipped", "reason": "not_bottles_prefix", "entries": []}
    if bottles_prefix:
        try:
            import bottles_env as _bottles_env
            bottles_env = _bottles_env.status(prefix=str(target_prefix))
        except Exception as exc:
            bottles_env = {"status": "attention_required", "reason": str(exc), "entries": []}

    if heroic_prefix:
        relevant_shortcut_ok = heroic_shortcut_state["status"] != "attention_required"
    elif lutris_prefix:
        relevant_shortcut_ok = (
            lutris_prelaunch.get("status") != "attention_required"
            and lutris_shortcut.get("status") != "attention_required"
        )
    elif bottles_prefix:
        relevant_shortcut_ok = (
            steam_shortcut_state["status"] != "attention_required"
            and bottles_artwork.get("status") != "attention_required"
            and bottles_prelaunch.get("status") != "attention_required"
            and bottles_env.get("status") != "attention_required"
        )
    else:
        relevant_shortcut_ok = steam_shortcut_state["status"] != "attention_required"
    ok = (
        installed["status"] == "ok"
        and copy_state["status"] == "ok"
        and shortcut_state["status"] == "ok"
        and relevant_shortcut_ok
        and autonomous
    )
    return {
        "status": "ok" if ok else "attention_required",
        "prefix": str(target_prefix),
        "prefix_kind": prefix_kind,
        "copy": copy_state,
        "shortcuts": shortcut_state,
        "steam_shortcut": steam_shortcut_state,
        "heroic_shortcut": heroic_shortcut_state,
        "nxm_handler": {"wrapper": str(wrapper), "autonomous": autonomous},
        "installation": installed,
        "heroic_discovery_snapshot": heroic_discovery_snapshot,
        "lutris_discovery_snapshot": lutris_discovery_snapshot,
        "bottles_discovery_snapshot": bottles_discovery_snapshot,
        "epic_managed_discovery": epic_managed_discovery,
        "minigalaxy_managed_discovery": minigalaxy_managed_discovery,
        "lutris_prelaunch": lutris_prelaunch,
        "lutris_shortcut": lutris_shortcut,
        "bottles_artwork": bottles_artwork,
        "bottles_prelaunch": bottles_prelaunch,
        "bottles_env": bottles_env,
    }


def uninstall(prefix=None, keep_shared=False):
    """Uninstall OVLS from one prefix.

    With ``keep_shared=True`` (Manager prefix change) only the old prefix
    integration is restored/removed; the installed copy, saved config,
    backups, desktop shortcuts, logs and NXM handler are kept so the same
    running copy can immediately install into the new prefix or roll back.
    """
    target_prefix = detect_prefix(prefix)
    if target_prefix is None:
        return {
            "status": "blocked",
            "reason": "prefix_not_found",
            "message": (
                prefix_search_message(prefix)
                + " The OVLS code copy and NXM integration were kept."
            ),
            "copy_kept": True,
        }
    if not extension_installer.is_installed(target_prefix):
        return {
            "status": "blocked",
            "reason": "ovls_not_installed",
            "message": (
                "OVLS is not installed in this prefix: "
                f"{target_prefix}. The OVLS code copy, shortcuts, NXM handler "
                "and configuration were kept."
            ),
            "copy_kept": True,
        }
    prefix_kind = _prefix_kind(target_prefix)
    heroic_prefix = prefix_kind == "heroic"
    lutris_prefix = prefix_kind == "lutris"
    bottles_prefix = prefix_kind == "bottles"
    steam_managed = steam_shortcuts.appid_from_prefix(target_prefix) is not None
    # Wait for Lutris whenever its entry may be restored (the restore below
    # runs for any Lutris-managed prefix, even when Steam owns the shortcut).
    if _is_lutris_vortex_prefix(target_prefix):
        try:
            import lutris_wait
            lutris_closed = lutris_wait.wait_until_closed()
            wait_reason = "lutris_running"
        except RuntimeError as exc:
            lutris_closed = False
            wait_reason = str(exc) or "lutris_state_unknown"
        if not lutris_closed:
            if wait_reason == "lutris_state_unknown":
                message = (
                    "Lutris running state could not be determined safely; "
                    "nothing was removed. Resolve the issue and try uninstall again."
                )
            else:
                message = (
                    "Uninstallation failed: Lutris is still running. "
                    "Please close Lutris to complete OVLS removal."
                )
            return {
                "status": "blocked",
                "reason": wait_reason,
                "message": message,
                "prefix": str(target_prefix),
                "prefix_kind": prefix_kind,
                "copy_kept": True,
            }
    lutris_prelaunch_restore = {"status": "skipped", "reason": "not_attempted"}
    try:
        import lutris_hooks
        lutris_prelaunch_restore = lutris_hooks.restore(prefix=str(target_prefix))
    except Exception as exc:
        lutris_prelaunch_restore = {"status": "attention_required", "reason": str(exc)}
    lutris_shortcut_restore = {"status": "skipped", "reason": "not_attempted"}
    try:
        import lutris_shortcuts
        lutris_shortcut_restore = lutris_shortcuts.restore(prefix=str(target_prefix))
    except Exception as exc:
        lutris_shortcut_restore = {"status": "attention_required", "reason": str(exc)}
    bottles_artwork_restore = {"status": "skipped", "reason": "not_attempted"}
    try:
        import bottles_artwork as _bottles_artwork
        bottles_artwork_restore = _bottles_artwork.restore_vortex_artwork(str(target_prefix))
    except Exception as exc:
        bottles_artwork_restore = {"status": "attention_required", "reason": str(exc)}
    bottles_prelaunch_restore = {"status": "skipped", "reason": "not_attempted"}
    try:
        import bottles_hooks
        bottles_prelaunch_restore = bottles_hooks.restore(prefix=str(target_prefix))
    except Exception as exc:
        bottles_prelaunch_restore = {"status": "attention_required", "reason": str(exc)}
    bottles_env_restore = {"status": "skipped", "reason": "not_attempted"}
    try:
        import bottles_env as _bottles_env
        bottles_env_restore = _bottles_env.restore(prefix=str(target_prefix))
    except Exception as exc:
        bottles_env_restore = {"status": "attention_required", "reason": str(exc)}
    if heroic_prefix:
        steam_restore = {"status": "skipped", "reason": "not_applicable", "restored": [], "unrestored": []}
        try:
            heroic_restore = heroic_shortcuts.restore(
                prefix=str(target_prefix),
                wait=True,
                timeout=heroic_shortcuts.HEROIC_WAIT_SECONDS,
            )
        except Exception as exc:
            heroic_restore = {
                "status": "attention_required", "reason": f"restore_error: {exc}",
                "restored": [], "unrestored": [{"element": "heroic_integration", "reason": str(exc)}],
            }
    elif lutris_prefix:
        # Lutris owns the library entry; nothing to restore.
        steam_restore = {"status": "skipped", "reason": "managed_by_lutris", "restored": [], "unrestored": []}
        heroic_restore = {"status": "skipped", "reason": "not_applicable", "restored": [], "unrestored": []}
    elif bottles_prefix:
        # Bottles owns its entries; OVLS writes nothing into Bottles
        # configuration, so there is nothing to restore.
        steam_restore = {"status": "skipped", "reason": "managed_by_bottles", "restored": [], "unrestored": []}
        heroic_restore = {"status": "skipped", "reason": "not_applicable", "restored": [], "unrestored": []}
    else:
        if not steam_managed:
            steam_restore = {"status": "skipped", "reason": "not_applicable", "restored": [], "unrestored": []}
        else:
            try:
                steam_restore = steam_shortcuts.restore(
                    prefix=str(target_prefix),
                    saved_appid=load_steam_shortcut_appid(),
                    timeout=steam_shortcuts.STEAM_WAIT_SECONDS,
                    wait=True,
                )
            except Exception as exc:
                steam_restore = {
                    "status": "attention_required", "reason": f"restore_error: {exc}",
                    "baseline": None, "restored": [],
                    "unrestored": [{"element": "steam_integration", "reason": str(exc)}],
                }
        heroic_restore = {"status": "skipped", "reason": "not_applicable", "restored": [], "unrestored": []}

    steam_message = None
    if steam_restore.get("reason") == "no_baseline":
        steam_message = (
            "Original Steam shortcut/artwork state is unknown (no baseline); "
            "automatic restoration was not possible."
        )
    unrestored = list(steam_restore.get("unrestored") or [])
    unrestored.extend(heroic_restore.get("unrestored") or [])

    lutris_restore_problem = None
    if lutris_prefix:
        for label, lutris_restore in (
            ("lutris_prelaunch_restore", lutris_prelaunch_restore),
            ("lutris_shortcut_restore", lutris_shortcut_restore),
        ):
            if lutris_restore.get("status") == "attention_required":
                lutris_restore_problem = lutris_restore.get("reason") or "restore_failed"
                unrestored.append({"element": label, "reason": lutris_restore_problem})

    if heroic_prefix:
        active_restore = heroic_restore
        active_label = "Heroic"
    elif lutris_prefix:
        active_restore = (
            {"status": "attention_required", "reason": lutris_restore_problem}
            if lutris_restore_problem
            else {"status": "ok", "reason": None}
        )
        active_label = "Lutris"
    elif bottles_prefix:
        bottles_problems = [
            restore
            for restore in (
                bottles_artwork_restore,
                bottles_prelaunch_restore,
                bottles_env_restore,
            )
            if restore.get("status") == "attention_required"
        ]
        if bottles_problems:
            active_restore = {
                "status": "attention_required",
                "reason": bottles_problems[0].get("reason") or "restore_failed",
            }
        else:
            active_restore = {"status": "ok", "reason": None}
        active_label = "Bottles"
    else:
        active_restore = steam_restore
        active_label = "Steam"
    if active_restore.get("status") == "attention_required":
        reason = active_restore.get("reason") or "restore_failed"
        if reason == "heroic_running_timeout":
            message = (
                "Uninstallation failed: Heroic is still running. "
                "Please close Heroic to complete OVLS removal."
            )
        elif reason == "steam_running":
            message = (
                "Uninstallation failed: Steam is still running. "
                "Please close Steam to complete OVLS removal."
            )
        elif reason == "heroic_state_unknown":
            message = (
                "Heroic running state could not be determined safely; "
                "nothing was removed. Resolve the issue and try uninstall again."
            )
        else:
            message = (
                f"{active_label} integration could not be restored safely; "
                "nothing was removed. Resolve the issue and try uninstall again."
            )
        return {
            "status": "blocked",
            "reason": reason,
            "message": message,
            "prefix": str(target_prefix),
            "prefix_kind": prefix_kind,
            "steam_restore": steam_restore,
            "steam_restore_message": steam_message,
            "heroic_restore": heroic_restore,
            "unrestored": unrestored,
            "copy_kept": True,
        }

    # Build the report before deleting any backup: every element that could not
    # be restored must already be listed when its recovery copy is removed.
    result = {
        "status": "ok",
        "prefix": str(target_prefix),
        "prefix_kind": prefix_kind,
        "steam_restore": steam_restore,
        "steam_restore_message": steam_message,
        "heroic_restore": heroic_restore,
        "lutris_prelaunch_restore": lutris_prelaunch_restore,
        "lutris_shortcut_restore": lutris_shortcut_restore,
        "bottles_artwork_restore": bottles_artwork_restore,
        "bottles_prelaunch_restore": bottles_prelaunch_restore,
        "bottles_env_restore": bottles_env_restore,
        "unrestored": unrestored,
        "watchers_stopped": [],
    }
    result["watchers_stopped"] = _stop_prefix_watchers(target_prefix)
    try:
        installed = installer.uninstall(
            str(target_prefix), with_desktop=not keep_shared
        )
    except (OSError, ValueError) as exc:
        result.update(
            status="blocked",
            reason="uninstall_failed",
            message=str(exc),
            copy_kept=True,
        )
        return result
    if keep_shared:
        result.update(
            installation=installed,
            shortcuts={"status": "skipped", "reason": "keep_shared"},
            copy={"status": "kept", "app": str(app_root())},
            logs={"status": "skipped", "reason": "keep_shared"},
            cleanup={"status": "skipped", "reason": "keep_shared"},
        )
        return result
    result.update(
        installation=installed,
        shortcuts=shortcuts.remove(),
        copy=remove_copy(),
        logs=remove_user_logs(target_prefix),
    )
    remove_config()
    result["cleanup"] = {
        "mime_backups": desktop.remove_mimeapps_backups(),
        "update_cache_files": _remove_update_cache_files(),
        "temp_files": _remove_owned_temp_files(),
        "steam_temp_files": steam_shortcuts.cleanup_orphaned_temps(),
        "heroic_temp_files": heroic_shortcuts.cleanup_orphaned_temps(),
        "libraryfolders_temp_files": tempfiles.cleanup_orphaned_files(
            installer._steam_config(target_prefix).parent, ".libraryfolders-"
        ),
        "probe_files": _remove_owned_probe_files(),
        "registry_backups": _remove_registry_backups(target_prefix),
        "backups": remove_backups(force=True),
        "refresher_scripts": _remove_refresher_scripts(),
    }
    # Best-effort: remove empty OVLS bin dir (refresher scripts were
    # removed in the cleanup above; the dir itself is not in manifest).
    _remove_empty_dir(desktop.data_home() / APP_DIR / "bin")
    result["empty_dirs_removed"] = {
        "data": _remove_empty_dir(desktop.data_home() / APP_DIR),
        "state": _remove_empty_dir(desktop.state_home() / APP_DIR),
    }
    return result
