import json
import os
import stat
import tempfile
from pathlib import Path


def wine_root(prefix_path):
    """Wine tree root for a prefix: ``pfx/`` for Proton/UMU prefixes, the
    prefix itself for plain Wine prefixes (classic Bottles bottles keep
    ``drive_c`` directly at the root). Falls back to ``prefix/pfx`` when
    neither layout exists yet."""
    prefix = Path(prefix_path).expanduser()
    if (prefix / "pfx" / "drive_c").is_dir():
        return prefix / "pfx"
    if (prefix / "drive_c").is_dir():
        return prefix
    return prefix / "pfx"


def wine_z_root(prefix_path):
    """Host directory mapped to the prefix ``z:`` drive, or None.

    Returns None on any error (missing prefix, broken symlink, permission).
    Never raises exceptions from path resolution.
    """
    try:
        prefix = Path(prefix_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None
    # compatdata-like prefixes keep the Wine tree under pfx/; a Lutris
    # WINEPREFIX has drive_c/dosdevices directly.
    for base in (prefix / "pfx", prefix):
        z_link = base / "dosdevices" / "z:"
        try:
            if not z_link.is_symlink():
                continue
            z_target = Path(os.readlink(z_link))
            if not z_target.is_absolute():
                z_target = z_link.parent / z_target
            return z_target.resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def wine_path_from_host(host_path, z_root):
    """Return the Windows view of ``host_path`` through ``z_root``, or None.

    Returns a Windows path like ``Z:\\path\\to\\dir`` or None if the path
    is not under the z: drive mapping.
    """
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


_CASE_PROBE_PREFIX = ".ovls_case_test_"
_HARDLINK_SRC_PREFIX = ".ovls_hardlink_src_"
_HARDLINK_DST_PREFIX = ".ovls_hardlink_dst_"
_PROBE_KINDS = ("case_dir", "hardlink_src", "hardlink_dst")


def diagnostic_probe_registry_path():
    """Registry of diagnostic probe objects created by this OVLS install.

    Entries let a later full uninstall remove probes left behind by a
    crashed check in directories OVLS does not otherwise scan (Steam
    roots, arbitrary ``check-fs`` paths), without treating a name match
    alone as proof of ownership: cleanup re-verifies the device/inode
    recorded at creation time (and the probe payload for files).
    """
    state_home = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return state_home / "ovls" / "diagnostic-probes.jsonl"


def _record_probes(entries):
    try:
        registry = diagnostic_probe_registry_path()
        registry.parent.mkdir(parents=True, exist_ok=True)
        payload = "".join(json.dumps(entry) + "\n" for entry in entries)
        fd = os.open(registry, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, payload.encode("utf-8"))
        finally:
            os.close(fd)
    except OSError:
        pass


def _forget_probes(token, kinds):
    try:
        registry = diagnostic_probe_registry_path()
        if not registry.is_file():
            return
        kept = []
        for line in registry.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("token") == token and entry.get("kind") in kinds:
                continue
            kept.append(line)
        if kept:
            registry.write_text("\n".join(kept) + "\n", encoding="utf-8")
        else:
            registry.unlink()
    except OSError:
        pass


def cleanup_recorded_probes():
    """Remove recorded probe leftovers whose identity still matches.

    An entry is acted on only when lstat shows the same device/inode
    recorded at creation (file content must also still be the probe
    payload, and a case directory must still be empty). Anything replaced
    or modified since creation belongs to someone else now and is kept.
    The registry itself is OVLS-owned and is removed afterwards.
    """
    removed = []
    registry = diagnostic_probe_registry_path()
    try:
        lines = registry.read_text(encoding="utf-8").splitlines()
    except OSError:
        return removed
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        kind = entry.get("kind")
        path = entry.get("path")
        if kind not in _PROBE_KINDS or not isinstance(path, str) or not path:
            continue
        try:
            dev, ino = int(entry["dev"]), int(entry["ino"])
        except (KeyError, TypeError, ValueError):
            continue
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if (info.st_dev, info.st_ino) != (dev, ino):
            continue
        try:
            if kind == "case_dir":
                if not stat.S_ISDIR(info.st_mode) or os.listdir(path):
                    continue
                os.rmdir(path)
            else:
                if not stat.S_ISREG(info.st_mode) or info.st_size != 4:
                    continue
                if Path(path).read_bytes() != b"test":
                    continue
                os.unlink(path)
        except OSError:
            continue
        removed.append(path)
    try:
        registry.unlink()
    except OSError:
        pass
    return removed


def _create_case_probe(path):
    test_dir = tempfile.mkdtemp(prefix=_CASE_PROBE_PREFIX, dir=path)
    try:
        info = os.stat(test_dir)
    except OSError:
        try:
            os.rmdir(test_dir)
        except OSError:
            pass
        raise
    token = os.path.basename(test_dir)
    _record_probes([{
        "token": token, "kind": "case_dir",
        "path": os.path.abspath(test_dir),
        "dev": info.st_dev, "ino": info.st_ino,
    }])
    return test_dir, token


def _create_hardlink_probes(path):
    fd, src = tempfile.mkstemp(prefix=_HARDLINK_SRC_PREFIX, dir=path)
    try:
        info = os.fstat(fd)
        with os.fdopen(fd, "wb") as handle:
            handle.write(b"test")
    except OSError:
        try:
            os.unlink(src)
        except OSError:
            pass
        raise
    token = os.path.basename(src)[len(_HARDLINK_SRC_PREFIX):]
    dst = os.path.join(path, _HARDLINK_DST_PREFIX + token)
    _record_probes([
        {
            "token": token, "kind": "hardlink_src",
            "path": os.path.abspath(src),
            "dev": info.st_dev, "ino": info.st_ino,
        },
        {
            "token": token, "kind": "hardlink_dst",
            "path": os.path.abspath(dst),
            "dev": info.st_dev, "ino": info.st_ino,
        },
    ])
    return src, dst, token


def check_case_sensitivity(path):
    result = {"path": path, "exists": os.path.exists(path), "case_sensitive": None}
    if not result["exists"]:
        return result
    test_dir = None
    token = None
    removed = False
    try:
        test_dir, token = _create_case_probe(path)
        upper = os.path.join(path, os.path.basename(test_dir).upper())
        result["case_sensitive"] = not os.path.exists(upper)
        os.rmdir(test_dir)
        removed = True
    except OSError:
        result["case_sensitive"] = None
    finally:
        if test_dir is not None and not removed:
            try:
                os.rmdir(test_dir)
                removed = True
            except OSError:
                pass
        if removed and token is not None:
            _forget_probes(token, {"case_dir"})
    return result


def check_hardlink(path):
    result = {"path": path, "supported": False}
    if not os.path.isdir(path):
        return result
    src = dst = None
    token = None
    src_created = False
    dst_created = False
    try:
        src, dst, token = _create_hardlink_probes(path)
        src_created = True
        os.link(src, dst)
        dst_created = True
        result["supported"] = True
    except OSError:
        pass
    finally:
        forgotten = set()
        if src_created:
            try:
                os.remove(src)
                forgotten.add("hardlink_src")
            except OSError:
                pass
        if dst_created:
            try:
                os.remove(dst)
                forgotten.add("hardlink_dst")
            except OSError:
                pass
        if token is not None:
            if not dst_created:
                # os.link is atomic: a failed link created no destination,
                # so its planned registry entry can be forgotten too.
                forgotten.add("hardlink_dst")
            if forgotten:
                _forget_probes(token, forgotten)
    return result


def check_writable(path):
    return {"path": path, "writable": os.access(path, os.W_OK) if os.path.exists(path) else False}