"""Autonomous OVLS installer for Desktop Mode.

Started by ``bash install.sh`` without arguments from the unpacked package. It
is a thin ``kdialog`` menu (``zenity`` fallback) over the same ``package`` API
used by the CLI and by OVLS Manager, so there is no second copy of the
installer logic and no second manifest:

  * Install / Update — ``package.install`` from this package; when OVLS is
    already installed the same call is made with ``update=True``, which copies
    the new package tree over the installed copy;
  * Verify           — ``package.verify`` (copy, prefix integration, shortcuts);
  * Help             — shows the packaged ``README.md`` in a text viewer;
  * Uninstall        — ``package.uninstall``; a blocked removal keeps everything.

The prefix is taken from the OVLS configuration or the known host locations; if
none is found the user picks a directory. Changing the prefix stays in OVLS
Manager. Vortex, the prefix contents, games, mods and user settings are never
modified by this window.
"""

import os
import re
import sys
import tempfile
from pathlib import Path

import installer
import launcher
import layout
import package
import steam
import steam_shortcuts
import updater

TITLE = "OVLS"

ACTIONS = [
    ("install", "🔄 Install / Update"),
    ("verify", "🩺 Verify"),
    ("help", "❓ Help"),
    ("uninstall", "🗑️ Uninstall"),
]


def _zenity(tool):
    return os.path.basename(tool).startswith("zenity")


def _is_lutris_vortex_prefix(prefix):
    return package._is_lutris_vortex_prefix(prefix)


def _is_bottles_vortex_prefix(prefix):
    return package._is_bottles_vortex_prefix(prefix)


def _lutris_runner_label(prefix):
    try:
        import lutris as _lutris
        return _lutris.runner_display_name(prefix)
    except Exception:
        return "Wine/Proton"


def _bottles_runner_label(prefix):
    try:
        import bottles as _bottles
        return _bottles.runner_display_name(prefix)
    except Exception:
        return "Wine/Proton"


def _prefix_display_label(candidate, steam_root=None):
    kind = package._prefix_kind(candidate)
    if kind == "heroic":
        try:
            import heroic
            info = heroic.vortex_prefix_info(candidate)
        except Exception:
            info = None
        runners = (info or {}).get("runners") or []
        runner = runners[0] if runners else "Wine/Proton"
        location = package.steam.prefix_location(candidate, steam_root)
        return f"Heroic ({runner}) — {location}"
    if kind == "lutris":
        location = package.steam.prefix_location(candidate, steam_root)
        return f"Lutris ({_lutris_runner_label(candidate)}) - {location}"
    if kind == "bottles":
        location = package.steam.prefix_location(candidate, steam_root)
        return f"Bottles ({_bottles_runner_label(candidate)}) - {location}"
    return package.steam.prefix_display_label(candidate, steam_root)


def choose_prefix(candidates, steam_root=None):
    """Ask the user to pick one of several discovered Vortex prefixes.

    The path remains the unique value returned by the dialog. The visible text
    is a compact label, so long system paths and appids are not the primary
    choice text.
    """
    tool = launcher._dialog_tool()
    if tool is None:
        return None
    root = steam_root
    if root is None:
        try:
            root = package.steam.find_steam_root()
        except Exception:
            root = None
    labels = [_prefix_display_label(candidate, root) for candidate in candidates]
    question = "Several Vortex prefixes were found. Choose one:"
    if _zenity(tool):
        arguments = [
            "--list",
            f"--title={TITLE}",
            "--hide-column=1",
            "--column=Prefix",
            "--column=Location",
            f"--text={question}",
            "--print-column=1",
        ]
        for candidate, label in zip(candidates, labels):
            arguments.extend([str(candidate), label])
    else:
        arguments = ["--title", TITLE, "--menu", question]
        for candidate, label in zip(candidates, labels):
            arguments.extend([str(candidate), label])
    result = launcher._run_dialog(tool, arguments)
    if result is None or result.returncode != 0:
        return None
    chosen = result.stdout.strip()
    return Path(chosen).expanduser().resolve() if chosen else None


def choose_action():
    tool = launcher._dialog_tool()
    if tool is None:
        return None
    if _zenity(tool):
        arguments = [
            "--list",
            f"--title={TITLE}",
            "--column=ID",
            "--column=Action",
            "--hide-column=1",
            "--print-column=1",
        ]
        for key, label in ACTIONS:
            arguments.extend([key, label])
    else:
        arguments = ["--title", TITLE, "--menu", "OVLS Linux Support"]
        for key, label in ACTIONS:
            arguments.extend([key, label])
    result = launcher._run_dialog(tool, arguments)
    if result is None or result.returncode != 0:
        return None
    return result.stdout.strip()


def _installed():
    return (package.app_root() / package.MANIFEST_NAME).is_file()


def readme_path():
    """README next to this package (same relative place in the installed copy)."""
    return layout.ROOT / package.README_NAME


_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_DIVIDER_CELL_RE = re.compile(r"^:?-{3,}:?$")
_MD_EMPHASIS_RE = re.compile(r"\*\*(.*?)\*\*|`(.*?)`")


def _table_cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _plain_cell(cell):
    return _MD_EMPHASIS_RE.sub(lambda match: match.group(1) or match.group(2), cell)


def _is_table_divider(line):
    return bool(_table_cells(line)) and all(
        _TABLE_DIVIDER_CELL_RE.match(cell) for cell in _table_cells(line)
    )


def readable_markdown(text):
    """Turn Markdown tables into labelled records for plain-text viewers.

    GitHub keeps the original Markdown; only the text sent to kdialog/zenity is
    converted.  Labels replace pipes and divider rows, so the result stays
    readable even when the dialog uses a proportional font.
    """
    lines = text.splitlines()
    output = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not (_TABLE_ROW_RE.match(line) and index + 1 < len(lines)
                and _TABLE_ROW_RE.match(lines[index + 1])
                and _is_table_divider(lines[index + 1])):
            output.append(line)
            index += 1
            continue
        headers = [_plain_cell(cell) for cell in _table_cells(line)]
        index += 2  # header and Markdown divider row
        records = []
        while index < len(lines) and _TABLE_ROW_RE.match(lines[index]):
            cells = [_plain_cell(cell) for cell in _table_cells(lines[index])]
            entries = [
                f"{header}: {cell}"
                for header, cell in zip(headers, cells)
                if cell
            ]
            if entries:
                records.append("\n".join(entries))
            index += 1
        if not records:
            continue
        if output and output[-1] != "":
            output.append("")
        for position, record in enumerate(records):
            if position:
                output.append("")
            output.append(record)
        if index < len(lines) and lines[index].strip():
            output.append("")
    return "\n".join(output) + "\n"


def action_help():
    source = readme_path()
    if not source.is_file():
        launcher.show_text_file(source)  # preserves the existing error dialog
        return
    rendered = readable_markdown(source.read_text(encoding="utf-8"))
    descriptor, temp_name = tempfile.mkstemp(prefix="ovls-help-", suffix=".txt")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(rendered)
        launcher.show_text_file(Path(temp_name))
    finally:
        Path(temp_name).unlink(missing_ok=True)


def _require_prefix(save=True):
    prefix = package.detect_prefix()
    if prefix:
        if save:
            try:
                package.save_prefix(prefix)
            except OSError as exc:
                launcher.show_message(f"Could not save the prefix setting:\n{exc}")
                return None
        return prefix
    candidates = package.detect_prefix_candidates()
    if len(candidates) > 1:
        prefix = choose_prefix(candidates)
        if not prefix:
            return None
        if save:
            try:
                package.save_prefix(prefix)
            except OSError as exc:
                launcher.show_message(f"Could not save the prefix setting:\n{exc}")
                return None
        return prefix
    launcher.show_message(
        "Vortex not found. Add vortex-setup-*.exe as a non-Steam game in Steam, "
        "select a Proton compatibility tool (DW-Proton or GE-Proton are recommended) "
        "and run it once, or pass --prefix /path/to/compatdata."
    )
    chosen = launcher.choose_directory()
    if not chosen:
        return None
    if not package.is_prefix(chosen):
        launcher.show_message(
            "This is not a valid Vortex prefix. It must contain "
            "pfx/drive_c/users/ and pfx/drive_c/Program Files/Vortex/Vortex.exe:\n"
            f"{chosen}"
        )
        return None
    if save:
        try:
            package.save_prefix(chosen)
        except OSError as exc:
            launcher.show_message(f"Could not save the prefix setting:\n{exc}")
            return None
    return Path(chosen).expanduser().resolve()


def _shortcut_notes(shortcut_result):
    """Human-readable explanation for shortcut conflicts or failures."""
    lines = []
    skipped = shortcut_result.get("skipped") or []
    if skipped:
        lines.append("Shortcuts were not overwritten (the file already exists and is not owned by OVLS):")
        lines.extend(f"  {item['path']}" for item in skipped)
    if shortcut_result.get("status") != "ok" and not skipped:
        reason = shortcut_result.get("reason") or "could not create all shortcuts"
        lines.append(f"Shortcuts: {reason}")
    return lines


def _is_heroic_vortex_prefix(prefix):
    return package._is_heroic_vortex_prefix(prefix)


def warn_steam_running(prefix=None):
    if prefix and _is_heroic_vortex_prefix(prefix):
        return
    if prefix and _is_lutris_vortex_prefix(prefix):
        return
    if prefix and steam_shortcuts.appid_from_prefix(prefix) is None:
        return
    if steam_shortcuts._steam_running():
        launcher.show_info(
            "Steam is running. Close it to continue.\n"
            "OVLS will wait up to five minutes before cancelling."
        )


def warn_heroic_running(prefix=None):
    if prefix and not _is_heroic_vortex_prefix(prefix):
        return
    try:
        import heroic_shortcuts
        running = heroic_shortcuts.heroic_running()
    except Exception:
        running = False
    if running:
        launcher.show_info(
            "Heroic is running. Close it to continue.\n"
            "OVLS will wait up to five minutes before changing Heroic shortcut configuration."
        )


def warn_lutris_running(prefix=None):
    if prefix and not _is_lutris_vortex_prefix(prefix):
        return
    try:
        import lutris_wait
        running = lutris_wait.lutris_running()
    except Exception:
        running = False
    if running:
        launcher.show_info(
            "Lutris is running. Close it to continue.\n"
            "OVLS will wait up to five minutes before changing Lutris entry settings."
        )


def warn_bottles_running(prefix=None):
    if prefix and not _is_bottles_vortex_prefix(prefix):
        return
    try:
        import bottles_wait
        running = bottles_wait.bottles_running()
    except Exception:
        running = False
    if running:
        launcher.show_info(
            "Bottles is running. Close it to continue.\n"
            "OVLS will wait up to five minutes before changing Bottles library entries."
        )


def _prefix_kind_flags(result, prefix):
    heroic_prefix = result.get("prefix_kind") == "heroic" or _is_heroic_vortex_prefix(prefix)
    lutris_prefix = result.get("prefix_kind") == "lutris" or _is_lutris_vortex_prefix(prefix)
    bottles_prefix = result.get("prefix_kind") == "bottles" or _is_bottles_vortex_prefix(prefix)
    return heroic_prefix, lutris_prefix, bottles_prefix


def _copy_status(result):
    copy_info = result.get("copy") or {}
    status = copy_info.get("status")
    if status:
        return status
    app = copy_info.get("app")
    if isinstance(app, dict):
        return app.get("status", "unknown")
    return "unknown"


def format_install_result(result, prefix, *, update=False, github_version=None, cache_warning=None):
    """Shared Install/Update result text for the Installer and the Manager.

    Both tools format and show the result identically; each tool still calls
    its own notification (``launcher.show_info``/``show_message``) for its own
    operation. Returns ``(text, ok)`` where ``ok`` selects the info dialog.
    """
    shortcuts = result.get("shortcuts") or {}
    ext_status = ((result.get("installation") or {}).get("extension") or {}).get("status", "unknown")
    extension_ok = ext_status in ("installed", "unchanged", "would_install")
    if not extension_ok:
        heading = f"Extension needs attention ({ext_status})."
    elif github_version:
        heading = f"OVLS update installed ({github_version})."
    elif update:
        heading = "Update completed."
    else:
        heading = "Installation completed."
    heroic_shortcut = result.get("heroic_shortcut") or {}
    steam = result.get("steam_shortcut") or {}
    artwork = steam.get("artwork") or {}
    heroic_prefix, lutris_prefix, bottles_prefix = _prefix_kind_flags(result, prefix)
    lines = [
        heading,
        "",
        f"Prefix: {result.get('prefix') or prefix}",
        f"Installed copy: {_copy_status(result)}",
        f"Extension: {ext_status}",
        f"NXM: {(result.get('nxm_handler') or {}).get('status', 'unknown')}",
        f"Shortcuts: {shortcuts.get('status', 'unknown')}",
    ]
    if heroic_prefix:
        lines.append(f"Heroic shortcut: {heroic_shortcut.get('status', 'unknown')}")
    elif lutris_prefix:
        lines.append(f"Lutris shortcut: {(result.get('lutris_shortcut') or {}).get('status', 'unknown')}")
    elif bottles_prefix:
        lines.append(f"Bottles discovery snapshot: {(result.get('bottles_discovery_snapshot') or {}).get('status', 'unknown')}")
        lines.append(f"Bottles pre-launch hook: {(result.get('bottles_prelaunch') or {}).get('status', 'unknown')}")
        lines.append(f"Bottles globalization env: {(result.get('bottles_env') or {}).get('status', 'unknown')}")
    else:
        lines.append(f"Steam shortcut: {steam.get('status', 'unknown')}")
        lines.append(f"Steam artwork: {artwork.get('status', 'unknown')}")
    notes = _shortcut_notes(shortcuts)
    benign_reasons = {"not_applicable", "already_integrated"}
    if heroic_prefix:
        reason = heroic_shortcut.get("reason")
        if reason and reason not in benign_reasons:
            notes.append(f"Heroic shortcut: {reason}")
    elif not lutris_prefix and not bottles_prefix:
        steam_reason = steam.get("reason")
        if steam_reason and steam_reason not in benign_reasons:
            notes.append(f"Steam shortcut: {steam_reason}")
        if artwork.get("reason") and artwork.get("reason") not in benign_reasons:
            notes.append(f"Steam artwork: {artwork['reason']}")
        if steam.get("baseline"):
            notes.append(f"Steam baseline: {steam['baseline'].get('status', 'unknown')}")
        if steam.get("pending"):
            notes.append(f"Steam restore pending: {steam['pending'].get('reason', 'unknown')}")
    filtered_notes = []
    seen = set()
    for n in notes:
        if n not in seen:
            filtered_notes.append(n)
            seen.add(n)
    if filtered_notes:
        lines.extend(filtered_notes)
    if cache_warning:
        lines.extend(["", cache_warning])
    steam_branch = not (heroic_prefix or lutris_prefix or bottles_prefix)
    steam_ok = (steam.get("status") not in ("attention_required", "skipped")) or not steam_branch
    artwork_ok = artwork.get("status") != "attention_required" or not steam_branch
    heroic_ok = (heroic_shortcut.get("status") != "attention_required") or (not heroic_prefix)
    ok = (
        extension_ok
        and result.get("status") == "ok"
        and shortcuts.get("status") == "ok"
        and steam_ok
        and artwork_ok
        and heroic_ok
    )
    return "\n".join(lines), ok


def _verify_proton_label(prefix, heroic_prefix, lutris_prefix, bottles_prefix):
    proton_label = steam.proton_display_name(steam.selected_proton_name(prefix))
    if heroic_prefix:
        try:
            import heroic as _heroic
            info = _heroic.vortex_prefix_info(prefix)
            runners = (info or {}).get("runners") or []
            if runners:
                proton_label = runners[0]
        except Exception:
            pass
    elif lutris_prefix:
        proton_label = _lutris_runner_label(prefix)
    elif bottles_prefix:
        proton_label = _bottles_runner_label(prefix)
    return proton_label


def format_verify_result(result, prefix):
    """Shared Verify result text for the Installer and the Manager.

    Returns ``(text, ok)``; each tool shows its own notification with the
    identical text.
    """
    ok = result["status"] == "ok"
    heroic_prefix, lutris_prefix, bottles_prefix = _prefix_kind_flags(result, prefix)
    proton_label = _verify_proton_label(prefix, heroic_prefix, lutris_prefix, bottles_prefix)
    lines = [
        "Verification completed: " + ("OK" if ok else "needs attention"),
        "",
        f"Prefix: {result.get('prefix') or prefix}",
        f"Proton: {proton_label}",
        f"OVLS version: {updater.current_local_version() or 'unknown'}",
        f"Code copy: {result['copy']['status']}",
        f"Shortcuts: {result['shortcuts']['status']}",
    ]
    if heroic_prefix:
        lines.append(f"Heroic shortcut: {(result.get('heroic_shortcut') or {}).get('status', 'unknown')}")
    elif lutris_prefix:
        lines.append(f"Lutris shortcut: {(result.get('lutris_shortcut') or {}).get('status', 'unknown')}")
        lines.append(f"Lutris pre-launch hook: {(result.get('lutris_prelaunch') or {}).get('status', 'unknown')}")
    elif bottles_prefix:
        lines.append(f"Bottles discovery snapshot: {(result.get('bottles_discovery_snapshot') or {}).get('status', 'unknown')}")
        lines.append(f"Bottles pre-launch hook: {(result.get('bottles_prelaunch') or {}).get('status', 'unknown')}")
        lines.append(f"Bottles globalization env: {(result.get('bottles_env') or {}).get('status', 'unknown')}")
    else:
        lines.append(f"Steam shortcut: {(result.get('steam_shortcut') or {}).get('status', 'unknown')}")
        lines.append(f"Steam artwork: {(((result.get('steam_shortcut') or {}).get('artwork') or {}).get('status', 'unknown'))}")
    installed = result.get("installation")
    if installed:
        lines.extend(
            [
                f"Extension: {installed['extension']['status']}",
                f"Vortex uninstall key: {installed['vortex_registry']['status']}",
                f"NXM handler: {installed['nxm_handler']['status']}",
            ]
        )
    elif result.get("reason"):
        lines.append(f"Reason: {result['reason']}")
    for key, item in result["shortcuts"]["files"].items():
        if item["status"] != "ok":
            lines.append(f"  {key}: {item['status']} — {item['path']}")
    benign_reasons = {"not_applicable", "already_integrated"}
    if heroic_prefix:
        heroic_info = result.get("heroic_shortcut") or {}
        heroic_reason = heroic_info.get("reason")
        if heroic_reason and heroic_reason not in benign_reasons:
            lines.append(f"Heroic shortcut reason: {heroic_reason}")
    elif not lutris_prefix and not bottles_prefix:
        steam_info = result.get("steam_shortcut") or {}
        steam_reason = steam_info.get("reason")
        if steam_reason and steam_reason not in benign_reasons:
            lines.append(f"Steam shortcut reason: {steam_reason}")
        artwork_reason = (steam_info.get("artwork") or {}).get("reason")
        if artwork_reason and artwork_reason not in benign_reasons:
            lines.append(f"Steam artwork reason: {artwork_reason}")
    return "\n".join(lines), ok


def format_uninstall_result(result, prefix, closing_lines):
    """Shared Uninstall result text for the Installer and the Manager.

    ``closing_lines`` is the tool-specific tail (the Installer can stay open;
    the Manager closes because its installed copy is gone). Returns
    ``(text, restore_problem)``; each tool shows its own notification.
    """
    shortcuts = result.get("shortcuts") or {}
    installation = result.get("installation") or {}
    nxm = installation.get("nxm_handler") or {}
    heroic_prefix, lutris_prefix, bottles_prefix = _prefix_kind_flags(result, prefix)
    steam_restore = result.get("steam_restore") or {}
    heroic_restore = result.get("heroic_restore") or {}
    lines = [
        "Components removed.",
        "",
        f"Extension: {(installation.get('extension') or {}).get('status', 'unknown')}",
        f"NXM: {nxm.get('status', 'unknown')}",
        f"Shortcut files removed: {len(shortcuts.get('removed', []))}",
    ]
    if heroic_prefix:
        lines.append(f"Heroic shortcut restore: {heroic_restore.get('status', 'unknown')}")
    elif lutris_prefix:
        lines.append("Lutris library entry: left unchanged")
        lines.append(f"Lutris shortcut restore: {(result.get('lutris_shortcut_restore') or {}).get('status', 'unknown')}")
        lines.append(f"Lutris pre-launch hook restore: {(result.get('lutris_prelaunch_restore') or {}).get('status', 'unknown')}")
    elif bottles_prefix:
        lines.append("Bottles entries: left unchanged")
    else:
        lines.append(f"Steam shortcut restore: {steam_restore.get('status', 'unknown')}")
    lines.append(f"NXM portal: {nxm.get('portal', 'not_applicable')}")
    restore_problem = False
    if heroic_prefix:
        for item in heroic_restore.get("unrestored") or []:
            lines.append(f"  Not restored: {item.get('element', 'heroic')} — {item.get('reason')}")
        restore_problem = bool(heroic_restore.get("unrestored"))
    elif lutris_prefix:
        restore_problem = (
            (result.get("lutris_shortcut_restore") or {}).get("status") == "attention_required"
            or (result.get("lutris_prelaunch_restore") or {}).get("status") == "attention_required"
        )
    elif bottles_prefix:
        restore_problem = False
    else:
        if result.get("steam_restore_message"):
            lines.append(result["steam_restore_message"])
        for item in steam_restore.get("unrestored") or []:
            lines.append(f"  Not restored: {item.get('element')} — {item.get('reason')}")
        restore_problem = bool(steam_restore.get("unrestored") or result.get("steam_restore_message"))
    lines.extend(["", "Vortex and prefix were not changed.", "", *closing_lines])
    return "\n".join(lines), restore_problem


def action_install():
    prefix = _require_prefix(save=False)
    if not prefix:
        return
    if not launcher.vortex_exe(prefix).is_file():
        launcher.show_message(f"Vortex.exe not found in prefix:\n{launcher.vortex_exe(prefix)}")
        return
    info = installer.detect(str(prefix))
    if info["running_vortex"]:
        launcher.show_message("Vortex is running. Close it and try again.")
        return
    warn_steam_running(prefix)
    warn_heroic_running(prefix)
    warn_lutris_running(prefix)
    warn_bottles_running(prefix)
    update = _installed()
    try:
        result = package.install(prefix=str(prefix), update=update)
    except (OSError, ValueError) as exc:
        launcher.show_message(f"Installation failed:\n{exc}")
        return
    if result.get("status") == "cancelled":
        launcher.show_message(
            result.get("message") or "Operation cancelled; nothing was changed."
        )
        return
    try:
        package.save_prefix(prefix)
    except OSError as exc:
        launcher.show_message(f"Could not save the prefix setting:\n{exc}")
    text, ok = format_install_result(result, prefix, update=update)
    if ok:
        launcher.show_info(text)
    else:
        launcher.show_message(text)



def action_verify():
    if not _installed():
        launcher.show_message("OVLS is not installed.")
        return
    prefix = _require_prefix(save=False)
    if not prefix:
        return
    try:
        result = package.verify(prefix=str(prefix))
    except (OSError, ValueError) as exc:
        launcher.show_message(f"Verification failed:\n{exc}")
        return
    text, ok = format_verify_result(result, prefix)
    if ok:
        launcher.show_info(text)
    else:
        launcher.show_message(text)



def action_uninstall():
    if not _installed():
        launcher.show_message("OVLS is not installed: nothing to remove.")
        return
    prefix = _require_prefix()
    if not prefix:
        return
    if not launcher.confirm(
        "Remove OVLS components (Extension, NXM, shortcuts)?\n\n"
        "Vortex, mods, settings and prefix will remain unchanged."
    ):
        return
    # After consent: the warnings describe the wait that follows.
    warn_steam_running(prefix)
    warn_heroic_running(prefix)
    warn_lutris_running(prefix)
    warn_bottles_running(prefix)
    try:
        result = package.uninstall(prefix=str(prefix))
    except (OSError, ValueError) as exc:
        launcher.show_message(f"Removal failed:\n{exc}")
        return
    if result.get("status") == "blocked":
        launcher.show_message(
            result.get("message")
            or "Removal blocked. Components, shortcuts and settings were kept."
        )
        return
    text, restore_problem = format_uninstall_result(
        result,
        prefix,
        [
            "The installed OVLS copy was removed. You can leave this window open "
            "to install the components again."
        ],
    )
    show = launcher.show_message if restore_problem else launcher.show_info
    show(text)



def run(argv=None):
    if launcher._dialog_tool() is None:
        print(
            "OVLS Installer: no dialog tool available (kdialog/zenity).",
            file=sys.stderr,
        )
        print("Use: bash install.sh install|update|verify|uninstall", file=sys.stderr)
        return 2
    while True:
        action = choose_action()
        if action is None:
            return 0
        if action == "install":
            action_install()
        elif action == "verify":
            action_verify()
        elif action == "help":
            action_help()
        elif action == "uninstall":
            action_uninstall()
