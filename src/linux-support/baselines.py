"""Shared OVLS baseline persistence for managed-field integrations.

A baseline records the original values of client-owned fields that
OVLS manages, so uninstall can restore them only when the user did
not change them afterwards. The JSON form (``{"version": 1,
"entries": {...}}``) and atomic publishing are identical across the
Bottles integrations; this module is the single implementation.
"""

import json
import os
import tempfile
from pathlib import Path


def write_atomic(path, data, mode=None):
    """Write ``data`` to ``path`` atomically (temp file + os.replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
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


def load_baseline(path):
    """Load a baseline file; missing -> empty, invalid -> None."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "entries": {}}
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return None
    return data


def save_baseline(path, baseline):
    """Persist a baseline atomically with owner-only permissions."""
    payload = (json.dumps(baseline, indent=2, sort_keys=True) + "\n").encode("utf-8")
    write_atomic(path, payload, mode=0o600)
