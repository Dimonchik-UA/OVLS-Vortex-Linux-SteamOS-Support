"""Desktop-mode launcher for the official Vortex.

Owns exactly three things:

  * ``$XDG_CONFIG_HOME/ovls/config.json`` — the remembered Proton prefix;
  * the prefix search order, shared with the main OVLS component
    (configured path, ``~/Windows/prefix``, generic Steam ``compatdata/*``);
  * a detached launch with a log at ``$XDG_STATE_HOME/ovls/launch.log``.

Dialog windows use ``kdialog`` and fall back to ``zenity``; neither is a new
dependency on SteamOS. ``OVLS_NO_GUI=1`` disables dialogs (used by tests and by
terminal runs). Vortex files, the prefix and Vortex settings are never changed.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import desktop
import extension_installer
import package
import proton
import steam
import tempfiles
import heroic_shortcuts
import heroic_watcher

CONFIG_FILE = "config.json"
VORTEX_EXE_REL = Path("pfx") / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
TITLE = "OVLS"


def config_path():
    return desktop.config_home() / "ovls" / CONFIG_FILE


def load_config():
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_config(data):
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tempfiles.cleanup_orphaned_files(path.parent, f".{path.name}-")
    descriptor, temp_path = tempfile.mkstemp(
        prefix=f".{path.name}-{os.getpid()}-", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def is_prefix(path):
    return package.is_prefix(path)


def vortex_exe(prefix):
    candidate = Path(prefix).expanduser() / VORTEX_EXE_REL
    if candidate.is_file():
        return candidate
    direct = (
        Path(prefix).expanduser()
        / "drive_c"
        / "Program Files"
        / "Vortex"
        / "Vortex.exe"
    )
    return direct if direct.is_file() else candidate


def find_prefix(config=None):
    """Use the main OVLS detection; return None when the choice is ambiguous."""
    return package.detect_prefix(explicit=(config or {}).get("prefix"))


def _gui_disabled():
    return os.environ.get("OVLS_NO_GUI", "") not in ("", "0")


def _dialog_tool():
    if _gui_disabled():
        return None
    explicit = os.environ.get("OVLS_DIALOG")
    if explicit:
        return explicit
    for name in ("kdialog", "zenity"):
        if shutil.which(name):
            return name
    return None


def _run_dialog(tool, arguments):
    try:
        return subprocess.run(
            [tool, *arguments], capture_output=True, text=True, timeout=300, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None


def show_message(message, kind="error"):
    tool = _dialog_tool()
    if tool is None:
        print(message, file=sys.stderr)
        return
    if os.path.basename(tool).startswith("zenity"):
        _run_dialog(tool, [f"--{kind}", f"--title={TITLE}", f"--text={message}"])
    else:
        _run_dialog(tool, ["--title", TITLE, f"--{kind}", message])


def show_info(message):
    tool = _dialog_tool()
    if tool is None:
        print(message)
        return
    if os.path.basename(tool).startswith("zenity"):
        _run_dialog(tool, ["--info", f"--title={TITLE}", f"--text={message}"])
    else:
        _run_dialog(tool, ["--title", TITLE, "--msgbox", message])


def show_text_file(path):
    """Show a text file in the dialog tool's read-only viewer."""
    source = Path(path)
    if not source.is_file():
        show_message(f"File not found:\n{source}")
        return
    tool = _dialog_tool()
    if tool is None:
        print(source.read_text(encoding="utf-8"))
        return
    if os.path.basename(tool).startswith("zenity"):
        _run_dialog(
            tool,
            [
                "--text-info",
                f"--title={TITLE}",
                f"--filename={source}",
                "--width=900",
                "--height=700",
            ],
        )
    else:
        _run_dialog(tool, ["--title", TITLE, "--textbox", str(source), "900", "700"])


def confirm(message):
    tool = _dialog_tool()
    if tool is None:
        print(message, file=sys.stderr)
        return True
    if os.path.basename(tool).startswith("zenity"):
        result = _run_dialog(tool, ["--question", f"--title={TITLE}", f"--text={message}"])
    else:
        result = _run_dialog(tool, ["--title", TITLE, "--warningyesno", message])
    return bool(result is not None and result.returncode == 0)


def _start_watcher(prefix, command="refresh-heroic-discovery"):
    """Start a discovery watcher in background (best-effort).

    The watcher is a separate process that exits when Vortex closes. We do not
    wait for it. Duplicate prevention is handled by the watcher's own lock.
    """
    cmd = [
        sys.executable,
        str(Path(__file__).resolve().parent / "ovls.py"),
        command,
        "--prefix",
        str(prefix),
        "--watch",
    ]
    log_dir = desktop.state_home() / "ovls"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    out_path = log_dir / "watcher-launch.log"
    tmp = out_path.with_name(f".{out_path.name}.tmp")
    try:
        if out_path.is_file() and out_path.stat().st_size > 512 * 1024:
            tail = out_path.read_bytes()[-128 * 1024:]
            tmp.write_bytes(tail)
            os.replace(tmp, out_path)
    except OSError:
        try:
            if tmp.is_file():
                tmp.unlink()
        except Exception:
            pass
    try:
        out = out_path.open("ab")
    except OSError:
        out = subprocess.DEVNULL
    try:
        subprocess.Popen(
            cmd,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    except Exception:
        if out is not subprocess.DEVNULL:
            try:
                out.close()
            except Exception:
                pass
        return False
    if out is not subprocess.DEVNULL:
        try:
            out.close()
        except Exception:
            pass
    return True


def choose_directory(
    start=None,
    prompt="Select the Vortex prefix directory (with pfx/drive_c/users/ and Vortex.exe)",
):
    tool = _dialog_tool()
    if tool is None:
        return None
    start_text = str(start or Path.home())
    if os.path.basename(tool).startswith("zenity"):
        result = _run_dialog(
            tool,
            ["--file-selection", "--directory", f"--title={prompt}", f"--filename={start_text}/"],
        )
    else:
        result = _run_dialog(tool, ["--getexistingdirectory", start_text, "--title", prompt])
    if result is None or result.returncode != 0:
        return None
    value = result.stdout.strip()
    return Path(value) if value else None


def _select_proton(prefix=None):
    selected = proton.selected_proton(prefix)
    if selected:
        return selected
    try:
        path = proton.default_proton(prefix)
    except ValueError as exc:
        show_message(f"OVLS: {exc}")
        return None
    # Recommendation only: never refuse to launch a user-selected Proton.
    if not proton.is_recommended_proton(os.path.dirname(path)):
        show_info(
            "For best compatibility, DW-Proton or Proton-GE is recommended. "
            "You can continue with your current Proton version."
        )
    return path


def run(argv=None):
    """Launcher entry point: return an exit code, never raise on user input."""
    config = load_config()
    prefix = find_prefix(config)
    if prefix is None:
        prefix = choose_directory()
    if prefix is None:
        show_message(
            "Vortex not found.\n\n"
            "Could not determine a single Vortex prefix. Specify a directory with "
            "pfx/drive_c/users/ and pfx/drive_c/Program Files/Vortex/Vortex.exe."
        )
        return 2

    prefix = Path(prefix).expanduser().resolve()
    if not is_prefix(prefix):
        show_message(f"This is not a Vortex prefix (pfx/drive_c/users/ and Vortex.exe are required):\n{prefix}")
        return 2

    vortex = vortex_exe(prefix)
    if not vortex.is_file():
        show_message(f"Vortex.exe not found in prefix:\n{vortex}")
        return 2

    if str(prefix) != config.get("prefix"):
        try:
            config["prefix"] = str(prefix)
            save_config(config)
        except OSError as exc:
            print(f"OVLS: cannot save config: {exc}", file=sys.stderr)

    # Architecture C stage 1: refresh Heroic discovery snapshot on launch.
    try:
        snap = extension_installer.refresh_heroic_snapshot(str(prefix))
        if snap.get("status") not in ("unchanged", "not_installed"):
            print(f"OVLS: heroic discovery snapshot: {snap.get('status')}", file=sys.stderr)
    except Exception as exc:
        print(f"OVLS: heroic discovery snapshot refresh failed: {exc}", file=sys.stderr)

    # Architecture C stage 2: start watcher after successful spawn below.

    # Default Electron args for better Wine performance; can be overridden via OVLS_VORTEX_ARGS
    if os.environ.get("OVLS_VORTEX_ARGS"):
        extra_vortex_args = os.environ["OVLS_VORTEX_ARGS"].split()
    else:
        extra_vortex_args = ["--disable-gpu"]

    try:
        import ovls as _ovls
        heroic_prefix = _ovls._is_heroic_vortex_prefix(prefix)
        lutris_prefix = _ovls._is_lutris_vortex_prefix(prefix)
        bottles_prefix = _ovls._is_bottles_vortex_prefix(prefix)
    except Exception:
        _ovls = None
        heroic_prefix = False
        lutris_prefix = False
        bottles_prefix = False

    # Same rule as the Heroic snapshot above: discovery data belongs to the
    # prefix, not to the launcher that happens to own it.
    try:
        snap = extension_installer.refresh_lutris_snapshot(str(prefix))
        if snap.get("status") not in ("unchanged", "not_installed"):
            print(f"OVLS: lutris discovery snapshot: {snap.get('status')}", file=sys.stderr)
    except Exception as exc:
        print(f"OVLS: lutris discovery snapshot refresh failed: {exc}", file=sys.stderr)

    try:
        snap = extension_installer.refresh_bottles_snapshot(str(prefix))
        if snap.get("status") not in ("unchanged", "not_installed"):
            print(f"OVLS: bottles discovery snapshot: {snap.get('status')}", file=sys.stderr)
    except Exception as exc:
        print(f"OVLS: bottles discovery snapshot refresh failed: {exc}", file=sys.stderr)

    # Standalone Epic managed manifests are Steam-environment only; the
    # refresh itself gates on the prefix kind and stays silent otherwise.
    try:
        epic_snap = extension_installer.refresh_epic_managed_games(str(prefix))
        if epic_snap.get("status") == "error":
            print(f"OVLS: epic managed refresh failed: {epic_snap.get('reason')}", file=sys.stderr)
    except Exception as exc:
        print(f"OVLS: epic managed refresh failed: {exc}", file=sys.stderr)

    # Standalone Minigalaxy managed entries are Steam-environment only;
    # the refresh itself gates on the prefix kind and stays silent otherwise.
    try:
        mini_snap = extension_installer.refresh_minigalaxy_managed_games(str(prefix))
        if mini_snap.get("status") == "error":
            print(f"OVLS: minigalaxy managed refresh failed: {mini_snap.get('reason')}", file=sys.stderr)
    except Exception as exc:
        print(f"OVLS: minigalaxy managed refresh failed: {exc}", file=sys.stderr)

    # Host-side staging folders for games already pointed at a volume
    # target: the Extension-side creation happens inside the Wine
    # sandbox view and may never land on the host filesystem.
    try:
        staging_folders = extension_installer.ensure_staging_folders(str(prefix))
        if staging_folders.get("created"):
            print(
                f"OVLS: staging folders created: {', '.join(staging_folders['created'])}",
                file=sys.stderr,
            )
    except Exception as exc:
        print(f"OVLS: staging folders ensure failed: {exc}", file=sys.stderr)

    if heroic_prefix:
        proton_path = None
        try:
            result = _ovls._spawn_heroic_vortex(
                str(prefix),
                vortex_args=extra_vortex_args,
                log_path=str(desktop.state_home() / "ovls" / "launch.log"),
                vortex_exe=str(vortex),
            )
        except (OSError, ValueError) as exc:
            show_message(f"Could not start Vortex:\n{exc}")
            return 2
    elif lutris_prefix:
        proton_path = None
        try:
            result = _ovls._spawn_lutris_vortex(
                str(prefix),
                vortex_args=extra_vortex_args,
                log_path=str(desktop.state_home() / "ovls" / "launch.log"),
                vortex_exe=str(vortex),
            )
        except (OSError, ValueError) as exc:
            show_message(f"Could not start Vortex:\n{exc}")
            return 2
    elif bottles_prefix:
        proton_path = None
        try:
            result = _ovls._spawn_bottles_vortex(
                str(prefix),
                vortex_args=extra_vortex_args,
                log_path=str(desktop.state_home() / "ovls" / "launch.log"),
                vortex_exe=str(vortex),
            )
        except (OSError, ValueError) as exc:
            show_message(f"Could not start Vortex:\n{exc}")
            return 2
    else:
        proton_path = _select_proton(prefix)
        if not proton_path:
            return 1
        try:
            result = proton.spawn_vortex(
                proton_path,
                str(vortex),
                str(prefix),
                log_path=str(desktop.state_home() / "ovls" / "launch.log"),
                vortex_args=extra_vortex_args,
            )
        except (OSError, ValueError) as exc:
            show_message(f"Could not start Vortex:\n{exc}")
            return 2

    # Keep the snapshot in sync while Vortex runs. Start only after a
    # successful spawn to avoid orphan watchers on launch failure.
    if heroic_shortcuts.refresher_hook_active_for_prefix(prefix):
        try:
            _start_watcher(str(prefix))
        except Exception as exc:
            print(f"OVLS: watcher start failed: {exc}", file=sys.stderr)
    if lutris_prefix:
        try:
            _start_watcher(str(prefix), "refresh-lutris-discovery")
        except Exception as exc:
            print(f"OVLS: lutris watcher start failed: {exc}", file=sys.stderr)
    if bottles_prefix:
        try:
            _start_watcher(str(prefix), "refresh-bottles-discovery")
        except Exception as exc:
            print(f"OVLS: bottles watcher start failed: {exc}", file=sys.stderr)
    if not heroic_prefix and not lutris_prefix and not bottles_prefix:
        # Default/Steam kind: keep standalone Epic/Minigalaxy in sync.
        try:
            _start_watcher(str(prefix), "refresh-epic-discovery")
        except Exception as exc:
            print(f"OVLS: epic watcher start failed: {exc}", file=sys.stderr)
        try:
            _start_watcher(str(prefix), "refresh-minigalaxy-discovery")
        except Exception as exc:
            print(f"OVLS: minigalaxy watcher start failed: {exc}", file=sys.stderr)

    payload = {
        "status": "launched",
        "prefix": str(prefix),
        "vortex": str(vortex),
        **result,
    }
    if proton_path:
        payload["proton"] = proton_path
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0
