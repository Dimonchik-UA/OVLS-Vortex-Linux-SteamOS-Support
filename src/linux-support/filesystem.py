import os
from pathlib import Path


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


def check_case_sensitivity(path):
    result = {"path": path, "exists": os.path.exists(path), "case_sensitive": None}
    if not result["exists"]:
        return result
    try:
        test_dir = os.path.join(path, ".ovls_case_test")
        os.makedirs(test_dir, exist_ok=True)
        upper = os.path.join(path, ".OVLS_CASE_TEST")
        result["case_sensitive"] = not os.path.exists(upper)
        os.rmdir(test_dir)
    except OSError:
        result["case_sensitive"] = None
    return result


def check_hardlink(path):
    result = {"path": path, "supported": False}
    if not os.path.isdir(path):
        return result
    try:
        src = os.path.join(path, ".ovls_hardlink_src")
        dst = os.path.join(path, ".ovls_hardlink_dst")
        with open(src, "w") as f:
            f.write("test")
        os.link(src, dst)
        result["supported"] = True
        os.remove(src)
        os.remove(dst)
    except OSError:
        for p in (src, dst):
            try:
                os.remove(p)
            except OSError:
                pass
    return result


def check_writable(path):
    return {"path": path, "writable": os.access(path, os.W_OK) if os.path.exists(path) else False}