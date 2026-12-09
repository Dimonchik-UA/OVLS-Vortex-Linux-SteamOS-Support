"""Bottles Vortex entry artwork integration for OVLS (managed fields only).

Analogous to the Lutris entry integration: OVLS keeps the *existing*
Bottles library entry of Vortex presentable. It gives that entry the same
visible name as the Steam/Heroic/Lutris integrations (``Vortex (OVLS)``)
and an OVLS cover thumbnail, records the original ``name``/``thumbnail``
values in a baseline, and restores them on uninstall only when the user
did not change them afterwards.

Only the two managed fields of the one matched library entry are changed,
by targeted line edits of ``library.yml`` (never a whole-file YAML
rewrite, never ``bottle.yml``/``game.yml``). Cover files are new
uuid-named files (``umu/covers/`` for UMU games, ``<bottle>/grids/`` for
classic programs); the user's original cover file is never overwritten.
When no Vortex entry exists in Bottles, everything here is a no-op:
OVLS never creates Bottles games, programs or library entries.

``library.yml`` is rewritten by Bottles from its in-memory copy whenever
the GUI saves, so every write here first waits for Bottles to close
(``bottles_wait``); on timeout or unknown state nothing is written.
"""

import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path

import baselines
import bottles
import bottles_wait
import desktop

BASELINE_NAME = "bottles-entry-baseline.json"
SHORTCUT_TITLE = "Vortex (OVLS)"
COVER_SOURCES = ("steam-artwork/library_grid_600x900.png", "ovls.png")

_SAFE_YAML_SCALAR_RE = re.compile(r"^[A-Za-z0-9_./~+@=\-]+$")
_YAML_AMBIGUOUS_RE = re.compile(
    r"^(?:true|false|yes|no|on|off|null|~|[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)$",
    re.IGNORECASE,
)
_YAML_AMBIGUOUS_EXTRA_RE = re.compile(
    r"^(?:[-+]?0x[0-9a-fA-F_]+|[-+]?0o[0-7_]+|[-+]?[0-9][0-9_]*|\d{4}-\d{2}-\d{2}(?:[Tt ].*)?)$"
)


def _ovls_dir():
    return desktop.data_home() / "ovls"


def baseline_path():
    return _ovls_dir() / "backups" / BASELINE_NAME


def _assets_dir():
    return Path(__file__).resolve().parent / "assets"


def _cover_source():
    for name in COVER_SOURCES:
        candidate = _assets_dir() / name
        if candidate.is_file():
            return candidate
    return None


def _sha256(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _write_atomic(path, data):
    return baselines.write_atomic(path, data)


def _yaml_scalar(value):
    text = str(value)
    if (
        _SAFE_YAML_SCALAR_RE.match(text)
        and not _YAML_AMBIGUOUS_RE.match(text)
        and not _YAML_AMBIGUOUS_EXTRA_RE.match(text)
        and text[:1] not in ("@", "`", "%")
        and text not in ("-", "=", "?")
    ):
        return text
    return "'" + text.replace("'", "''") + "'"


def _load_baseline():
    return baselines.load_baseline(baseline_path())


def _save_baseline(baseline):
    baselines.save_baseline(baseline_path(), baseline)


def _resolved(value):
    try:
        return str(Path(value).expanduser().resolve())
    except (OSError, RuntimeError):
        return str(Path(value).expanduser())


def _vortex_targets(base_dir=None):
    """Existing Bottles library entries that are the installed Vortex.

    Read-only. A target exists only when the user already registered
    Vortex in Bottles (UMU game or classic program) *and* added it to the
    library; OVLS creates nothing here.
    """
    targets = []
    for install in bottles.find_all_bottles_installs(base_dir):
        library = bottles.list_library_entries(install)
        by_id = {entry["id"]: entry for entry in library if entry.get("id")}

        for game in bottles.list_umu_games(install):
            prefix = game.get("prefix_path")
            if not prefix:
                continue
            try:
                wine_prefix = bottles._vortex_wine_prefix(prefix)
            except OSError:
                continue
            if wine_prefix is None:
                continue
            # The entry must be the game whose own executable is the
            # canonical Vortex.exe of this prefix - a different game
            # sharing a custom prefix is not the Vortex entry.
            exe_raw = game.get("executable") or ""
            canonical = {
                _resolved(Path(prefix) / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"),
                _resolved(Path(prefix) / "pfx" / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"),
            }
            if not exe_raw or _resolved(exe_raw) not in canonical:
                continue
            entry = by_id.get("umu:%s" % (game["id"],))
            if entry is None:
                continue
            if entry.get("source_id") not in (None, game["id"]):
                continue
            targets.append(
                {
                    "kind": "umu",
                    "install": install,
                    "library_path": install["library_path"],
                    "library_uuid": entry["library_id"],
                    "entry": entry,
                    "prefix_path": prefix,
                    "wine_prefix": str(wine_prefix),
                    "cover_dir": Path(install["base_dir"]) / "umu" / "covers",
                    "thumbnail_prefix": "umu-grid:",
                }
            )

        for bottle in bottles.list_bottles(install):
            try:
                wine_prefix = bottles._vortex_wine_prefix(bottle["bottle_path"])
            except OSError:
                continue
            if wine_prefix is None:
                continue
            for program in bottle["programs"]:
                exe = program.get("executable_path") or ""
                canonical = {
                    _resolved(Path(bottle["bottle_path"]) / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"),
                    _resolved(Path(bottle["bottle_path"]) / "pfx" / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"),
                }
                if not exe or _resolved(exe) not in canonical:
                    continue
                entry = by_id.get(program["id"])
                if entry is None:
                    continue
                bottle_ref = entry.get("bottle") or {}
                if bottle_ref.get("name") not in (None, bottle["name"]):
                    continue
                targets.append(
                    {
                        "kind": "classic",
                        "install": install,
                        "library_path": install["library_path"],
                        "library_uuid": entry["library_id"],
                        "entry": entry,
                        "prefix_path": bottle["bottle_path"],
                        "wine_prefix": str(wine_prefix),
                        "cover_dir": Path(bottle["bottle_path"]) / "grids",
                        "thumbnail_prefix": "grid:",
                    }
                )
    return targets


def _matches(target, resolved_prefix):
    if resolved_prefix is None:
        return True
    return resolved_prefix in (
        _resolved(target["prefix_path"]),
        _resolved(target["wine_prefix"]),
    )


def _entry_matches(entry, resolved_prefix):
    if resolved_prefix is None:
        return True
    return resolved_prefix in (
        _resolved(entry.get("prefix_path")),
        _resolved(entry.get("wine_prefix")),
    )


def _managed_cover(target, source):
    """Return (filename, sha, dest path) for the OVLS cover of one target.

    Reuses an identical file already present in the cover directory
    (Bottles' own import_thumbnail dedupe behavior); otherwise a fresh
    uuid filename is chosen - existing files are never overwritten.
    """
    managed_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    cover_dir = target["cover_dir"]
    if cover_dir.is_dir():
        for candidate in sorted(cover_dir.iterdir(), key=lambda item: item.name):
            if candidate.is_file() and _sha256(candidate) == managed_sha:
                return candidate.name, managed_sha, candidate
    filename = "%s%s" % (uuid.uuid4(), source.suffix or ".png")
    return filename, managed_sha, cover_dir / filename


def _library_block(lines, library_uuid):
    """Return (start, end) line indexes of one library.yml entry block."""
    start = None
    for index, line in enumerate(lines):
        if line.rstrip() == "%s:" % (library_uuid,) and not line[:1].isspace():
            start = index
            break
    if start is None:
        return None, None
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.strip() and not line[:1].isspace():
            end = index
            break
    return start, end


def _edit_library_entry(library_path, library_uuid, updates):
    """Set/remove ``name``/``thumbnail`` lines of one entry only.

    ``updates`` maps a field to its new scalar value, or None to remove
    the field line. All other lines (including other entries) are kept
    byte-identical. Returns True on success.
    """
    path = Path(library_path)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    for field, value in updates.items():
        start, end = _library_block(lines, library_uuid)
        if start is None:
            return False
        # Fields of this entry live at one indent level (usually 2);
        # deeper lines belong to nested maps (e.g. a classic entry's
        # ``bottle:`` block has its own ``name:``) and must not match.
        field_indent = 2
        for index in range(start + 1, end):
            if lines[index].strip():
                field_indent = len(lines[index]) - len(lines[index].lstrip(" "))
                break
        found = None
        for index in range(start + 1, end):
            line = lines[index]
            if len(line) - len(line.lstrip(" ")) != field_indent:
                continue
            if line.lstrip().startswith("%s:" % (field,)):
                found = index
                break
        def _field_end(index):
            # A folded plain/quoted scalar continues on deeper-indented
            # lines; replacing or removing the field must take those
            # continuation lines with it or they orphan and corrupt YAML.
            end_index = index + 1
            while end_index < len(lines):
                cont = lines[end_index]
                if cont.strip() and len(cont) - len(cont.lstrip(" ")) <= field_indent:
                    break
                if cont.strip():
                    end_index += 1
                else:
                    break
            return end_index

        if value is None:
            if found is not None:
                del lines[found : _field_end(found)]
            continue
        rendered = "%s: %s" % (field, _yaml_scalar(value))
        if found is not None:
            indent = lines[found][: len(lines[found]) - len(lines[found].lstrip(" "))]
            lines[found] = indent + rendered
            del lines[found + 1 : _field_end(found)]
        elif field == "name":
            lines.insert(start + 1, " " * field_indent + rendered)
        else:
            insert_at = start + 1
            for index in range(start + 1, end):
                line = lines[index]
                if (
                    len(line) - len(line.lstrip(" ")) == field_indent
                    and line.lstrip().startswith("name:")
                ):
                    insert_at = _field_end(index)
                    break
            lines.insert(insert_at, " " * field_indent + rendered)
    try:
        _write_atomic(path, ("\n".join(lines) + "\n").encode("utf-8"))
    except OSError:
        return False
    return True


def _baseline_key(target):
    return "%s#%s" % (target["library_path"], target["library_uuid"])


def _plan_entry(target, baseline_entry, source):
    """Decide name/thumbnail actions for one target (read-only)."""
    entry = target["entry"]
    current_name = entry.get("name")
    current_thumbnail = entry.get("thumbnail")

    name_info = (baseline_entry or {}).get("name") or {}
    if current_name == SHORTCUT_TITLE:
        name_action = "unchanged"
    elif (
        name_info.get("managed")
        and current_name not in (None, "")
        and current_name != name_info["managed"]
    ):
        name_action = "skipped:user_modified"
    else:
        name_action = "update"

    thumbnail_info = (baseline_entry or {}).get("thumbnail") or {}
    cover = None
    if source is not None:
        filename, managed_sha, dest = _managed_cover(target, source)
        cover = {
            "filename": filename,
            "sha": managed_sha,
            "path": str(dest),
            "value": "%s%s" % (target["thumbnail_prefix"], filename),
        }
    if cover is None:
        thumbnail_action = "not_applicable"
    elif current_thumbnail == cover["value"]:
        thumbnail_action = "unchanged"
    elif (
        thumbnail_info.get("managed")
        and current_thumbnail not in (None, "")
        and current_thumbnail != thumbnail_info["managed"]
    ):
        thumbnail_action = "skipped:user_modified"
    else:
        thumbnail_action = "update"

    return {
        "name_action": name_action,
        "thumbnail_action": thumbnail_action,
        "cover": cover,
        "current_name": current_name,
        "current_thumbnail": current_thumbnail,
    }


def _wait_or_none(timeout):
    """Return None when Bottles is closed, else the failure reason."""
    try:
        closed = bottles_wait.wait_until_closed(timeout=timeout)
    except RuntimeError:
        return "bottles_state_unknown"
    return None if closed else "bottles_running_timeout"


def sync_vortex_artwork(prefix=None, base_dir=None, timeout=None):
    """Synchronize the existing Bottles Vortex library entry (managed fields only)."""
    if timeout is None:
        timeout = bottles_wait.BOTTLES_WAIT_SECONDS
    target_resolved = _resolved(prefix) if prefix else None
    targets = [t for t in _vortex_targets(base_dir) if _matches(t, target_resolved)]
    if not targets:
        return {"status": "not_applicable", "reason": "no_bottles_vortex_entry", "entries": []}
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "entries": []}
    source = _cover_source()

    plans = []
    for target in targets:
        key = _baseline_key(target)
        plans.append((key, target, _plan_entry(target, baseline["entries"].get(key), source)))

    needs_write = any(
        plan["name_action"] == "update" or plan["thumbnail_action"] == "update"
        for _key, _target, plan in plans
    )
    if needs_write:
        failure = _wait_or_none(timeout)
        if failure is not None:
            return {"status": "attention_required", "reason": failure, "entries": []}

    # Persist originals (and planned managed values) BEFORE any cover or
    # library write, so a crash mid-sync cannot lose the baseline. The
    # post-write save below only adds final owned flags.
    for key, target, plan in plans:
        entry = baseline["entries"].get(key)
        if entry is None:
            entry = {
                "library_path": target["library_path"],
                "library_uuid": target["library_uuid"],
                "kind": target["kind"],
                "prefix_path": target["prefix_path"],
                "wine_prefix": target["wine_prefix"],
                "name": {"original": plan["current_name"], "managed": None},
                "thumbnail": {"original": plan["current_thumbnail"], "managed": None, "managed_sha": None, "path": None, "owned": False},
            }
        if plan["name_action"] in ("update", "unchanged"):
            entry["name"]["managed"] = SHORTCUT_TITLE
        cover = plan["cover"]
        if cover is not None and plan["thumbnail_action"] in ("update", "unchanged"):
            thumb = entry.setdefault(
                "thumbnail",
                {"original": plan["current_thumbnail"], "managed": None, "managed_sha": None, "path": None, "owned": False},
            )
            plan["preowned"] = bool(thumb.get("owned")) and thumb.get("path") == cover["path"]
            thumb.update(
                {
                    "managed": cover["value"],
                    "managed_sha": cover["sha"],
                    "path": cover["path"],
                    "owned": plan["preowned"],
                }
            )
        baseline["entries"][key] = entry
    try:
        _save_baseline(baseline)
    except OSError as exc:
        return {
            "status": "attention_required",
            "reason": "baseline_write_failed:%s" % (exc,),
            "entries": [],
        }

    results = []
    for key, target, plan in plans:
        entry = baseline["entries"].get(key)
        if entry is None:
            entry = {
                "library_path": target["library_path"],
                "library_uuid": target["library_uuid"],
                "kind": target["kind"],
                "prefix_path": target["prefix_path"],
                "wine_prefix": target["wine_prefix"],
                "name": {"original": plan["current_name"], "managed": None},
                "thumbnail": {"original": plan["current_thumbnail"], "managed": None, "managed_sha": None, "path": None},
            }

        updates = {}
        if plan["name_action"] == "update":
            updates["name"] = SHORTCUT_TITLE
        cover = plan["cover"]
        if plan["thumbnail_action"] == "update" and cover is not None:
            dest = Path(cover["path"])
            plan["created_cover"] = _sha256(dest) != cover["sha"]
            if plan["created_cover"]:
                try:
                    _write_atomic(dest, source.read_bytes())
                except OSError:
                    results.append(
                        {
                            "library": target["library_uuid"],
                            "kind": target["kind"],
                            "status": "attention_required",
                            "name": plan["name_action"],
                            "thumbnail": "failed",
                            "cover": cover["path"],
                        }
                    )
                    continue
            updates["thumbnail"] = cover["value"]

        written = True
        if updates and not _edit_library_entry(
            target["library_path"], target["library_uuid"], updates
        ):
            written = False
            results.append(
                {
                    "library": target["library_uuid"],
                    "kind": target["kind"],
                    "status": "attention_required",
                    "name": plan["name_action"],
                    "thumbnail": plan["thumbnail_action"],
                    "cover": cover["path"] if cover else None,
                    "reason": "library_write_failed",
                }
            )
            continue

        if "name" in updates:
            entry["name"]["managed"] = SHORTCUT_TITLE
            name_status = "updated"
        else:
            name_status = plan["name_action"]
        if cover is not None and plan["thumbnail_action"] in ("update", "unchanged"):
            entry["thumbnail"].update(
                {
                    "managed": cover["value"],
                    "managed_sha": cover["sha"],
                    "path": cover["path"],
                    "owned": bool(plan.get("created_cover")) or bool(plan.get("preowned")),
                }
            )
            thumbnail_status = "updated" if plan["thumbnail_action"] == "update" else "unchanged"
        else:
            thumbnail_status = plan["thumbnail_action"]
        baseline["entries"][key] = entry
        if not written:
            continue
        results.append(
            {
                "library": target["library_uuid"],
                "kind": target["kind"],
                "status": "ok",
                "name": name_status,
                "thumbnail": thumbnail_status,
                "cover": cover["path"] if cover else None,
            }
        )

    try:
        _save_baseline(baseline)
    except OSError as exc:
        return {
            "status": "attention_required",
            "reason": "baseline_write_failed:%s" % (exc,),
            "entries": results,
        }
    overall = (
        "attention_required"
        if any(item.get("status") != "ok" for item in results)
        else "ok"
    )
    return {"status": overall, "entries": results}


def status(prefix=None, base_dir=None):
    """Report the managed Bottles entry state for ``prefix`` (read-only)."""
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "entries": []}
    target_resolved = _resolved(prefix) if prefix else None
    entries = []
    for key, entry in sorted(baseline["entries"].items()):
        if not _entry_matches(entry, target_resolved):
            continue
        library_entries = bottles.list_library_entries(
            {"library_path": entry.get("library_path")}
        )
        current = next(
            (item for item in library_entries if item["library_id"] == entry.get("library_uuid")),
            None,
        )
        name_info = entry.get("name") or {}
        if not name_info.get("managed"):
            name_state = "not_applicable"
        elif current is not None and current.get("name") == name_info["managed"]:
            name_state = "ok"
        else:
            name_state = "user_modified"
        thumbnail_info = entry.get("thumbnail") or {}
        if not thumbnail_info.get("managed"):
            thumbnail_state = "not_applicable"
        elif (
            current is not None
            and current.get("thumbnail") == thumbnail_info["managed"]
            and thumbnail_info.get("path")
            and _sha256(thumbnail_info["path"]) == thumbnail_info.get("managed_sha")
        ):
            thumbnail_state = "ok"
        else:
            thumbnail_state = "user_modified"
        entries.append(
            {
                "library": entry.get("library_uuid"),
                "kind": entry.get("kind"),
                "name": name_state,
                "thumbnail": thumbnail_state,
            }
        )
    if not entries:
        return {"status": "not_applicable", "reason": "no_entry", "entries": []}
    ok = all(
        item["name"] in ("ok", "not_applicable")
        and item["thumbnail"] in ("ok", "not_applicable")
        for item in entries
    )
    return {"status": "ok" if ok else "attention_required", "entries": entries}


def restore_vortex_artwork(prefix=None, base_dir=None, timeout=None):
    """Restore original Bottles entry values; delete only OVLS cover files."""
    if timeout is None:
        timeout = bottles_wait.BOTTLES_WAIT_SECONDS
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "restored": [], "skipped": []}
    target_resolved = _resolved(prefix) if prefix else None
    keys = [
        key
        for key in sorted(baseline["entries"])
        if _entry_matches(baseline["entries"][key], target_resolved)
    ]
    if not keys:
        return {"status": "ok", "restored": [], "skipped": []}

    # Plan everything read-only first: nothing is written or deleted
    # unless Bottles is closed.
    plans = []
    for key in keys:
        entry = baseline["entries"][key]
        install = {"library_path": entry.get("library_path")}
        current_entries = bottles.list_library_entries(install)
        current = next(
            (item for item in current_entries if item["library_id"] == entry.get("library_uuid")),
            None,
        )
        updates = {}
        name_info = entry.get("name") or {}
        if name_info.get("managed") and current is not None and current.get("name") == name_info["managed"]:
            updates["name"] = name_info.get("original")
        thumbnail_info = entry.get("thumbnail") or {}
        cover_path = thumbnail_info.get("path")
        delete_cover = False
        if thumbnail_info.get("managed"):
            if current is not None and current.get("thumbnail") == thumbnail_info["managed"]:
                updates["thumbnail"] = thumbnail_info.get("original")
            # Delete our cover only when OVLS created it (owned), its
            # content is still the managed bytes, it is not the original
            # thumbnail value, and no surviving entry references it.
            if (
                thumbnail_info.get("owned")
                and thumbnail_info.get("original") != thumbnail_info.get("managed")
                and cover_path
                and Path(cover_path).is_file()
                and _sha256(cover_path) == thumbnail_info.get("managed_sha")
            ):
                shared = any(
                    item["library_id"] != entry.get("library_uuid")
                    and item.get("thumbnail") == thumbnail_info["managed"]
                    for item in current_entries
                )
                if not shared and (
                    current is None or current.get("thumbnail") == thumbnail_info["managed"]
                ):
                    delete_cover = True
        plans.append((key, entry, current, updates, cover_path if delete_cover else None))

    if any(updates or cover for _k, _e, _c, updates, cover in plans):
        failure = _wait_or_none(timeout)
        if failure is not None:
            return {"status": "attention_required", "reason": failure, "restored": [], "skipped": []}

    restored = []
    skipped = []
    for key, entry, current, updates, cover_path in plans:
        if current is None:
            skipped.append({"library": key, "reason": "library_entry_missing"})
        else:
            name_info = entry.get("name") or {}
            if name_info.get("managed") and current.get("name") != name_info["managed"]:
                skipped.append({"library": key, "reason": "user_modified_name"})
            thumbnail_info = entry.get("thumbnail") or {}
            if thumbnail_info.get("managed") and current.get("thumbnail") != thumbnail_info["managed"]:
                skipped.append({"library": key, "reason": "user_modified_thumbnail"})
        if updates and not _edit_library_entry(
            entry.get("library_path"), entry.get("library_uuid"), updates
        ):
            skipped.append({"library": key, "reason": "library_write_failed"})
            continue
        if cover_path:
            try:
                Path(cover_path).unlink()
            except OSError:
                pass
        restored.append({"library": key})
        del baseline["entries"][key]

    try:
        if baseline["entries"]:
            _save_baseline(baseline)
        else:
            baseline_path().unlink(missing_ok=True)
    except OSError:
        pass
    return {"status": "ok", "restored": restored, "skipped": skipped}
