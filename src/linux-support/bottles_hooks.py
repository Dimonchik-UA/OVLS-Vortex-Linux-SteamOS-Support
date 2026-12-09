"""Bottles pre-launch hook for the classic Vortex program entry.

Bottles runs a program's ``pre_script`` through the host shell before
the Wine command (``sh <pre_script> <args> ; <wine ...>``). For the
classic-bottle program that is the installed Vortex, OVLS sets
``pre_script`` to a managed refresher script so a direct launch from
the Bottles GUI also refreshes ``bottles-discovery.json`` first.

Only the ``pre_script``/``pre_script_args`` fields of that one
External_Programs entry in ``bottle.yml`` are managed, by targeted
line edits. Original values are kept in an OVLS baseline and restored
on uninstall only when the user did not change them in the meantime.
Bottles rewrites ``bottle.yml`` from its in-memory copy when the GUI
saves, so every write first waits for Bottles to close
(``bottles_wait``); on timeout or unknown state nothing is written.

UMU games have no ``pre_script`` support in Bottles (the UMU executor
never reads it), so UMU Vortex prefixes get no hook: direct launches
from the Bottles GUI there use the snapshot from the last OVLS
install/launch. That limitation is intentional and documented.
"""

import json
import re
import shlex
from pathlib import Path

import baselines
import bottles
import bottles_wait
import desktop

SCRIPT_NAME = "refresh-bottles-discovery.sh"
BASELINE_NAME = "bottles-prelaunch-baseline.json"

_MANAGED_FIELDS = ("pre_script", "pre_script_args")
_SAFE_SCALAR_RE = re.compile(r"^[A-Za-z0-9_./~+@=\-]+$")


def _ovls_dir():
    return desktop.data_home() / "ovls"


def prelaunch_script_path():
    """Stable OVLS-managed path of the pre-launch script."""
    return _ovls_dir() / "bin" / SCRIPT_NAME


def baseline_path():
    """OVLS baseline of the original ``pre_script`` values."""
    return _ovls_dir() / "backups" / BASELINE_NAME


def _write_atomic(path, data, mode=None):
    return baselines.write_atomic(path, data, mode=mode)


def _load_baseline():
    return baselines.load_baseline(baseline_path())


def _save_baseline(baseline):
    baselines.save_baseline(baseline_path(), baseline)


def write_prelaunch_script():
    """Write the managed pre-launch script (idempotent, executable)."""
    try:
        import package as _package

        ovls_py = str(_package.installed_entry_point())
    except Exception:
        ovls_py = str(Path(__file__).resolve().with_name("ovls.py"))

    ovls_py_q = shlex.quote(ovls_py)
    body = f"""#!/bin/sh
# Managed by OVLS - do not edit.
# Bottles pre_script for the Vortex program: refresh the Bottles discovery
# snapshot once before Vortex starts (direct launch from the Bottles GUI).
PREFIX=""
while [ $# -gt 0 ]; do
  case "$1" in
    --prefix) PREFIX="$2"; shift 2 ;;
    *) shift ;;
  esac
done
if [ -z "$PREFIX" ]; then
  CONFIG="${{XDG_CONFIG_HOME:-$HOME/.config}}/ovls/config.json"
  if [ -f "$CONFIG" ]; then
    PREFIX="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("prefix",""))' "$CONFIG" 2>/dev/null || true)"
  fi
fi
[ -n "$PREFIX" ] || exit 0
PY="${{OVLS_PYTHON:-python3}}"
OVLS_PY={ovls_py_q}
if [ ! -f "$OVLS_PY" ]; then
  OVLS_PY="$(dirname "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")")/src/linux-support/ovls.py"
fi
[ -f "$OVLS_PY" ] || exit 0
"$PY" "$OVLS_PY" refresh-bottles-discovery --prefix "$PREFIX" >/dev/null 2>&1 || true
exit 0
"""
    try:
        _write_atomic(prelaunch_script_path(), body.encode("utf-8"), mode=0o755)
        return True
    except OSError:
        return False


def remove_prelaunch_script():
    """Remove the managed script unless the user replaced it."""
    target = prelaunch_script_path()
    try:
        if not target.exists():
            return True
        head = target.read_text(encoding="utf-8", errors="replace")[:64]
        if "Managed by OVLS" not in head:
            return True
        target.unlink()
        return True
    except OSError:
        return False


def _yaml_scalar(value):
    text = str(value)
    if _SAFE_SCALAR_RE.match(text):
        return text
    return "'" + text.replace("'", "''") + "'"


def _resolved(value):
    try:
        return str(Path(value).expanduser().resolve())
    except (OSError, RuntimeError):
        return str(Path(value).expanduser())


def _vortex_programs(base_dir=None):
    """Classic-bottle programs whose executable is the canonical Vortex.exe."""
    programs = []
    for install in bottles.find_all_bottles_installs(base_dir):
        for bottle in bottles.list_bottles(install):
            canonical = _resolved(
                Path(bottle["bottle_path"])
                / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
            )
            for program in bottle.get("programs") or []:
                exe = program.get("executable_path") or ""
                if not exe or _resolved(exe) != canonical:
                    continue
                item = dict(program)
                item["config_path"] = bottle.get("config_path")
                item["bottle_path"] = bottle["bottle_path"]
                programs.append(item)
    return programs


def _program_matches(program, target):
    if target is None:
        return True
    return target in (
        _resolved(program.get("bottle_path")),
        _resolved(program.get("prefix_path")),
    )


def _read_program_fields(config_path, program_id):
    """Return {field: raw value or None} plus present flags for one program."""
    config = bottles._read_yaml(Path(config_path))
    programs = config.get("External_Programs")
    raw = programs.get(program_id) if isinstance(programs, dict) else None
    if not isinstance(raw, dict):
        return None
    fields = {}
    for field in _MANAGED_FIELDS:
        if field not in raw:
            fields[field] = {"present": False, "value": None}
        else:
            value = raw.get(field)
            fields[field] = {
                "present": True,
                "value": value if isinstance(value, str) and value.strip() else None,
            }
    return fields


def _find_program_block(lines, program_id):
    """Return (start, end) line indexes of one External_Programs entry."""
    in_programs = False
    start = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0 and stripped == "External_Programs:":
            in_programs = True
            continue
        if indent == 0 and stripped:
            if start is not None:
                return start, index
            in_programs = False
        if in_programs and start is None and indent == 4 and stripped == "%s:" % (program_id,):
            start = index
        elif in_programs and start is not None and indent <= 4 and stripped:
            return start, index
    return start, len(lines)


def _field_line_range(lines, start, end, field):
    """Return (line_index, after_index, indent) for a field inside a block."""
    field_indent = None
    for index in range(start + 1, end):
        line = lines[index]
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        if field_indent is None:
            field_indent = indent
        if indent != field_indent:
            continue
        key = line.strip().split(":", 1)[0].strip()
        if key == field:
            after = index + 1
            while after < end and lines[after].strip() and (
                len(lines[after]) - len(lines[after].lstrip(" ")) > field_indent
            ):
                after += 1
            return index, after, field_indent
    return None, None, field_indent


def _set_program_fields(config_path, program_id, values):
    """Set/remove managed fields of one program entry, preserving other lines.

    ``values`` maps field name to a new string value, ``"null"`` for an
    explicit YAML null, or None to remove the field line. Returns True
    when the file was changed.
    """
    path = Path(config_path)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    start, end = _find_program_block(lines, program_id)
    if start is None:
        return False
    changed = False
    # Apply fields from last to first so earlier indexes stay valid.
    for field in reversed(_MANAGED_FIELDS):
        if field not in values:
            continue
        value = values[field]
        line_index, after, field_indent = _field_line_range(lines, start, end, field)
        if field_indent is None:
            field_indent = 8
        indent_text = " " * field_indent
        if value is None:
            if line_index is not None:
                del lines[line_index:after]
                end -= after - line_index
                changed = True
            continue
        rendered = (
            "%s: null" % (field,)
            if value == "null"
            else "%s: %s" % (field, _yaml_scalar(value))
        )
        if line_index is not None:
            if lines[line_index].strip() != rendered:
                lines[line_index] = indent_text + rendered
                changed = True
            if after > line_index + 1:
                del lines[line_index + 1:after]
                end -= after - line_index - 1
                changed = True
        else:
            insert_at = end
            while insert_at > start + 1 and not lines[insert_at - 1].strip():
                insert_at -= 1
            lines.insert(insert_at, indent_text + rendered)
            end += 1
            changed = True
    if not changed:
        return False
    try:
        _write_atomic(path, ("\n".join(lines) + "\n").encode("utf-8"))
    except OSError:
        return False
    return True


def _managed_values(program):
    return {
        "pre_script": str(prelaunch_script_path()),
        "pre_script_args": "--prefix %s" % (shlex.quote(str(program.get("bottle_path"))),),
    }


def _wait_or_none(timeout):
    try:
        closed = bottles_wait.wait_until_closed(timeout=timeout)
    except RuntimeError:
        return "bottles_state_unknown"
    return None if closed else "bottles_running_timeout"


def _baseline_key(config_path, program_id):
    return "%s#%s" % (config_path, program_id)


def install(prefix=None, base_dir=None, timeout=None):
    """Install the managed pre-launch hook for the classic Vortex program.

    UMU games have no ``pre_script`` support in Bottles, so a UMU-only
    Vortex prefix returns ``not_applicable`` here. Returns a status dict.
    """
    target = _resolved(prefix) if prefix else None
    programs = [
        program
        for program in _vortex_programs(base_dir)
        if _program_matches(program, target)
    ]
    if not programs:
        return {"status": "not_applicable", "reason": "no_classic_bottles_vortex_program", "programs": []}

    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "programs": []}

    # Plan read-only first: the Bottles GUI rewrites bottle.yml from
    # memory on save, so writes wait for it to close (only when needed).
    plans = []
    needs_write = False
    for program in programs:
        config_path = program.get("config_path")
        if not config_path or not Path(config_path).is_file():
            plans.append((program, None, "skipped"))
            continue
        key = _baseline_key(config_path, program["id"])
        entry = baseline["entries"].get(key)
        current = _read_program_fields(config_path, program["id"])
        if current is None:
            plans.append((program, None, "skipped"))
            continue
        managed = _managed_values(program)
        if entry is not None and entry.get("managed") and any(
            current[f]["value"] not in (None, "")
            and current[f]["value"] != entry["managed"].get(f)
            for f in _MANAGED_FIELDS
        ):
            # A field was changed by the user after OVLS set it: never overwrite.
            plans.append((program, entry, "skipped"))
            continue
        current_values = {f: current[f]["value"] for f in _MANAGED_FIELDS}
        if current_values != managed:
            needs_write = True
        plans.append((program, entry, "plan"))

    if needs_write:
        failure = _wait_or_none(timeout if timeout is not None else bottles_wait.BOTTLES_WAIT_SECONDS)
        if failure is not None:
            return {"status": "attention_required", "reason": failure, "programs": []}
        if not write_prelaunch_script():
            return {"status": "attention_required", "reason": "script_write_failed", "programs": []}

    results = []
    for program, entry, action in plans:
        config_path = program.get("config_path")
        if action == "skipped":
            results.append(
                {"config": str(config_path), "status": "skipped", "reason": "user_modified_or_missing"}
            )
            continue
        key = _baseline_key(config_path, program["id"])
        current = _read_program_fields(config_path, program["id"])
        managed = _managed_values(program)
        if entry is None:
            entry = {
                "config_path": str(config_path),
                "program_id": program["id"],
                "prefix": program.get("bottle_path"),
                "title": program.get("name"),
                "original": current,
                "managed": None,
            }
        entry["managed"] = managed
        baseline["entries"][key] = entry
        try:
            _save_baseline(baseline)
        except OSError as exc:
            return {
                "status": "attention_required",
                "reason": "baseline_write_failed:%s" % (exc,),
                "programs": results,
            }
        changed = _set_program_fields(config_path, program["id"], managed)
        after = _read_program_fields(config_path, program["id"]) or {}
        after_values = {f: after.get(f, {}).get("value") for f in _MANAGED_FIELDS}
        if changed:
            status = "installed"
        else:
            status = "unchanged" if after_values == managed else "failed"
        results.append(
            {"config": str(config_path), "status": status, "title": program.get("name")}
        )

    try:
        _save_baseline(baseline)
    except OSError as exc:
        return {
            "status": "attention_required",
            "reason": "baseline_write_failed:%s" % (exc,),
            "programs": results,
        }
    return {"status": "ok", "script": str(prelaunch_script_path()), "programs": results}


def status(prefix=None, base_dir=None):
    """Report the pre-launch hook state for ``prefix`` (read-only)."""
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "entries": []}
    target = _resolved(prefix) if prefix else None
    entries = []
    for key, entry in sorted(baseline["entries"].items()):
        if target is not None and target not in (
            _resolved(entry.get("prefix")),
        ):
            continue
        config_path = Path(entry.get("config_path") or "")
        current = _read_program_fields(config_path, entry.get("program_id")) if config_path.is_file() else None
        managed = entry.get("managed") or {}
        if current is None:
            state = "missing"
        elif all(current[f]["value"] == managed.get(f) for f in _MANAGED_FIELDS):
            state = "ok"
        elif all(current[f]["value"] in (None, "") for f in _MANAGED_FIELDS):
            state = "missing"
        else:
            state = "user_modified"
        entries.append(
            {"config": str(config_path), "status": state, "title": entry.get("title")}
        )
    if not entries:
        return {"status": "not_applicable", "reason": "no_hook", "entries": []}
    ok = all(entry["status"] == "ok" for entry in entries)
    return {"status": "ok" if ok else "attention_required", "entries": entries}


def restore(prefix=None, base_dir=None, timeout=None):
    """Restore the original ``pre_script`` values for ``prefix``.

    A field changed by the user after OVLS set it is left untouched. The
    managed script is removed only when every baseline entry was restored.
    """
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "restored": [], "skipped": []}
    target = _resolved(prefix) if prefix else None

    plans = []
    needs_write = False
    for key in sorted(baseline["entries"]):
        entry = baseline["entries"][key]
        if target is not None and target not in (_resolved(entry.get("prefix")),):
            continue
        config_path = Path(entry.get("config_path") or "")
        current = _read_program_fields(config_path, entry.get("program_id")) if config_path.is_file() else None
        managed = entry.get("managed") or {}
        if managed and current is not None and any(
            current[f]["value"] != managed.get(f) for f in _MANAGED_FIELDS
        ):
            plans.append((key, entry, "skipped"))
            continue
        plans.append((key, entry, "restore"))
        needs_write = True

    if needs_write:
        failure = _wait_or_none(timeout if timeout is not None else bottles_wait.BOTTLES_WAIT_SECONDS)
        if failure is not None:
            return {"status": "attention_required", "reason": failure, "restored": [], "skipped": []}

    restored = []
    skipped = []
    for key, entry, action in plans:
        if action == "skipped":
            skipped.append({"config": key, "reason": "user_modified"})
            continue
        config_path = Path(entry.get("config_path") or "")
        if config_path.is_file():
            original = entry.get("original") or {}
            values = {}
            for field in _MANAGED_FIELDS:
                info = original.get(field) or {}
                if not info.get("present"):
                    values[field] = None
                elif info.get("value") is None:
                    values[field] = "null"
                else:
                    values[field] = info["value"]
            _set_program_fields(config_path, entry.get("program_id"), values)
        restored.append({"config": key})
        del baseline["entries"][key]

    if baseline["entries"]:
        try:
            _save_baseline(baseline)
        except OSError:
            pass
    else:
        try:
            baseline_path().unlink()
        except OSError:
            pass
        if not skipped:
            remove_prelaunch_script()
    return {"status": "ok", "restored": restored, "skipped": skipped}
