"""Managed globalization env var for the Bottles Vortex entry.

Vortex's FOMOD installer check needs a working .NET Desktop Runtime.
In classic Bottles bottles the Wine ``icu.dll`` cannot resolve
``u_charsToUChars`` from the host ``libicuuc`` (soda builds against an
older ICU symbol shape), so the .NET host fails its globalization init
and Vortex reports the runtime as missing even when it is installed.
``DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1`` bypasses ICU entirely.

OVLS writes that single variable into the target classic bottle's
``Environment_Variables``, with the original value kept in an OVLS
baseline and restored on uninstall only when the user did not change
it afterwards. Writes wait for Bottles to close first: Bottles
rewrites its YAML configs from memory when the GUI saves
(``bottles_wait``).

UMU prefixes are intentionally not touched: GE-Proton there does not
hit the libicuuc symbol problem and Vortex works without the
invariant-globalization workaround.
"""

from pathlib import Path

import baselines
import bottles
import bottles_wait
import desktop

ENV_VAR = "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT"
ENV_VALUE = "1"
BASELINE_NAME = "bottles-env-baseline.json"


def _ovls_dir():
    return desktop.data_home() / "ovls"


def baseline_path():
    """OVLS baseline of the original env var values."""
    return _ovls_dir() / "backups" / BASELINE_NAME


def _write_atomic(path, data, mode=None):
    return baselines.write_atomic(path, data, mode=mode)


def _load_baseline():
    return baselines.load_baseline(baseline_path())


def _save_baseline(baseline):
    baselines.save_baseline(baseline_path(), baseline)


def _resolved(value):
    try:
        return str(Path(value).expanduser().resolve())
    except (OSError, RuntimeError):
        return str(Path(value).expanduser())


def _targets(base_dir=None):
    """Classic bottle configs (bottle.yml) holding Vortex."""
    targets = []
    for install in bottles.find_all_bottles_installs(base_dir):
        for bottle in bottles.list_bottles(install):
            if bottles._vortex_wine_prefix(bottle["bottle_path"]) is None:
                continue
            targets.append(
                {
                    "kind": "classic",
                    "config_path": bottle["config_path"],
                    "top_key": "Environment_Variables",
                    "prefix": bottle["bottle_path"],
                    "title": bottle.get("name"),
                }
            )
    return targets


def _matches(item, target):
    if target is None:
        return True
    candidates = {_resolved(item.get("prefix"))}
    wine_root = bottles._vortex_wine_prefix(item.get("prefix"))
    if wine_root is not None:
        candidates.add(_resolved(wine_root))
    return target in candidates


def _current_value(config_path, top_key):
    """{"present": bool, "value": str|None} for ENV_VAR in one config."""
    data = bottles._read_yaml(Path(config_path))
    section = data.get(top_key)
    if not isinstance(section, dict) or ENV_VAR not in section:
        return {"present": False, "value": None}
    value = section.get(ENV_VAR)
    if value is None:
        return {"present": True, "value": None}
    if isinstance(value, bool):
        return {"present": True, "value": "true" if value else "false"}
    text = str(value).strip()
    return {"present": True, "value": text or None}


def _quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _set_env_var(config_path, top_key, value):
    """Set ``value`` (str) or remove (None) ENV_VAR under ``top_key``.

    Targeted line edit: only the header/entry lines of that one mapping
    change, everything else stays byte-identical. An emptied mapping is
    written back as flow ``{}`` the way Bottles itself writes it.
    Returns True when the file was changed.
    """
    path = Path(config_path)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    header_index = None
    for index, line in enumerate(lines):
        if line.strip() == "%s:" % (top_key,) or line.strip().startswith("%s:" % (top_key,)):
            if len(line) - len(line.lstrip(" ")) == 0:
                header_index = index
                break
    if header_index is None:
        return False
    header_rest = lines[header_index].strip()[len(top_key) + 1:].strip()
    flow_empty = header_rest in ("", "{}", "null")
    entry_indent = 4 if top_key == "Environment_Variables" else 2
    block_end = header_index + 1
    entry_index = None
    entry_after = None
    while block_end < len(lines):
        line = lines[block_end]
        if not line.strip():
            block_end += 1
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            break
        entry_indent = indent
        if entry_index is None and line.strip().split(":", 1)[0].strip() == ENV_VAR:
            entry_index = block_end
            after = block_end + 1
            while after < len(lines) and lines[after].strip() and (
                len(lines[after]) - len(lines[after].lstrip(" ")) > indent
            ):
                after += 1
            entry_after = after
            block_end = after
            continue
        block_end += 1

    rendered = "%s: %s" % (ENV_VAR, _quote(value)) if value is not None else None
    changed = False
    if value is None:
        if entry_index is None:
            return False
        del lines[entry_index:entry_after]
        # Mapping became empty: restore the flow-empty header form.
        has_entries = False
        for line in lines[header_index + 1:]:
            if not line.strip():
                continue
            if len(line) - len(line.lstrip(" ")) == 0:
                break
            has_entries = True
            break
        if not has_entries:
            lines[header_index] = "%s: {}" % (top_key,)
        return _write_lines(path, lines)

    entry_text = " " * entry_indent + rendered
    if entry_index is not None:
        if lines[entry_index].strip() != rendered:
            lines[entry_index] = entry_text
            changed = True
        if entry_after > entry_index + 1:
            del lines[entry_index + 1:entry_after]
            changed = True
    elif flow_empty:
        lines[header_index] = "%s:" % (top_key,)
        lines.insert(header_index + 1, entry_text)
        changed = True
    else:
        insert_at = block_end
        while insert_at > header_index + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        lines.insert(insert_at, entry_text)
        changed = True
    if not changed:
        return False
    return _write_lines(path, lines)


def _write_lines(path, lines):
    try:
        _write_atomic(path, ("\n".join(lines) + "\n").encode("utf-8"))
    except OSError:
        return False
    return True


def _wait_or_none(timeout):
    try:
        closed = bottles_wait.wait_until_closed(timeout=timeout)
    except RuntimeError:
        return "bottles_state_unknown"
    return None if closed else "bottles_running_timeout"


def _baseline_key(config_path):
    return str(config_path)


def install(prefix=None, base_dir=None, timeout=None):
    """Set ENV_VAR=1 in the target Bottles config (classic or UMU)."""
    target = _resolved(prefix) if prefix else None
    targets = [item for item in _targets(base_dir) if _matches(item, target)]
    if not targets:
        return {"status": "not_applicable", "reason": "no_bottles_vortex_prefix", "entries": []}

    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "entries": []}

    plans = []
    needs_write = False
    for item in targets:
        config_path = item.get("config_path")
        if not config_path or not Path(config_path).is_file():
            plans.append((item, None, "skipped"))
            continue
        key = _baseline_key(config_path)
        entry = baseline["entries"].get(key)
        current = _current_value(config_path, item["top_key"])
        if (
            entry is not None
            and entry.get("managed") is not None
            and current["value"] not in (None, "")
            and current["value"] != entry.get("managed")
        ):
            plans.append((item, entry, "skipped"))
            continue
        if current["value"] != ENV_VALUE:
            needs_write = True
        plans.append((item, entry, "plan"))

    if needs_write:
        failure = _wait_or_none(
            timeout if timeout is not None else bottles_wait.BOTTLES_WAIT_SECONDS
        )
        if failure is not None:
            return {"status": "attention_required", "reason": failure, "entries": []}

    results = []
    for item, entry, action in plans:
        config_path = item.get("config_path")
        if action == "skipped":
            results.append(
                {"config": str(config_path), "status": "skipped", "reason": "user_modified_or_missing"}
            )
            continue
        key = _baseline_key(config_path)
        if entry is None:
            entry = {
                "config_path": str(config_path),
                "kind": item["kind"],
                "prefix": item.get("prefix"),
                "title": item.get("title"),
                "original": _current_value(config_path, item["top_key"]),
                "managed": ENV_VALUE,
            }
        entry["managed"] = ENV_VALUE
        baseline["entries"][key] = entry
        try:
            _save_baseline(baseline)
        except OSError as exc:
            return {
                "status": "attention_required",
                "reason": "baseline_write_failed:%s" % (exc,),
                "entries": results,
            }
        changed = _set_env_var(config_path, item["top_key"], ENV_VALUE)
        after = _current_value(config_path, item["top_key"])
        if changed:
            status = "installed"
        else:
            status = "unchanged" if after["value"] == ENV_VALUE else "failed"
        results.append({"config": str(config_path), "status": status, "title": item.get("title")})

    try:
        _save_baseline(baseline)
    except OSError as exc:
        return {
            "status": "attention_required",
            "reason": "baseline_write_failed:%s" % (exc,),
            "entries": results,
        }
    return {"status": "ok", "entries": results}


def status(prefix=None, base_dir=None):
    """Report the env var state for ``prefix`` (read-only)."""
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "entries": []}
    target = _resolved(prefix) if prefix else None
    entries = []
    for key, entry in sorted(baseline["entries"].items()):
        item = {
            "config_path": entry.get("config_path"),
            "top_key": (
                "Environment_Variables" if entry.get("kind") == "classic" else "environment"
            ),
            "prefix": entry.get("prefix"),
        }
        if target is not None and not _matches(item, target):
            continue
        config_path = Path(entry.get("config_path") or "")
        current = _current_value(config_path, item["top_key"]) if config_path.is_file() else {"value": None}
        if current["value"] == entry.get("managed"):
            state = "ok"
        elif current["value"] in (None, ""):
            state = "missing"
        else:
            state = "user_modified"
        entries.append(
            {"config": str(config_path), "status": state, "title": entry.get("title")}
        )
    if not entries:
        return {"status": "not_applicable", "reason": "no_env_baseline", "entries": []}
    ok = all(entry["status"] == "ok" for entry in entries)
    return {"status": "ok" if ok else "attention_required", "entries": entries}


def restore(prefix=None, base_dir=None, timeout=None):
    """Restore the original env var value for ``prefix``."""
    baseline = _load_baseline()
    if baseline is None:
        return {"status": "attention_required", "reason": "invalid_baseline", "restored": [], "skipped": []}
    target = _resolved(prefix) if prefix else None

    plans = []
    needs_write = False
    for key in sorted(baseline["entries"]):
        entry = baseline["entries"][key]
        item = {
            "config_path": entry.get("config_path"),
            "top_key": (
                "Environment_Variables" if entry.get("kind") == "classic" else "environment"
            ),
            "prefix": entry.get("prefix"),
        }
        if target is not None and not _matches(item, target):
            continue
        config_path = Path(entry.get("config_path") or "")
        current = _current_value(config_path, item["top_key"]) if config_path.is_file() else {"value": None}
        if (
            entry.get("managed") is not None
            and current["value"] not in (None, "")
            and current["value"] != entry.get("managed")
        ):
            plans.append((key, entry, "skipped"))
            continue
        plans.append((key, entry, "restore"))
        needs_write = True

    if needs_write:
        failure = _wait_or_none(
            timeout if timeout is not None else bottles_wait.BOTTLES_WAIT_SECONDS
        )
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
            top_key = (
                "Environment_Variables" if entry.get("kind") == "classic" else "environment"
            )
            original = entry.get("original") or {}
            _set_env_var(
                config_path,
                top_key,
                original.get("value") if original.get("present") else None,
            )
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
    return {"status": "ok", "restored": restored, "skipped": skipped}
