#!/usr/bin/env python3
import argparse
import json
import os
import sys
from pathlib import Path

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import core
import layout
import steam
import proton
import filesystem
import diagnostics
import extension_installer
import installer
import desktop
import package
import launcher
import manager
import setup_ui
import shortcuts
import heroic_watcher
import lutris_watcher
import bottles_watcher
import epic_watcher
import minigalaxy_watcher

DEFAULT_EXTENSION = str(layout.ROOT / layout.EXTENSION_TREE)

LOG_PATH = os.path.join(BASE_DIR, "ovls.log")
core.setup_logging(LOG_PATH)

def cmd_status(args):
    steam_root = steam.find_steam_root()
    info = {
        "app": core.APP_NAME,
        "version": core.VERSION,
        "steam_root": steam_root,
        "proton_versions": proton.find_proton_versions() if steam_root else [],
    }
    core.print_status(info)


def cmd_discover(args):
    steam_root = steam.find_steam_root()
    if not steam_root:
        print("Steam not found")
        return 1
    games = steam.discover_games(steam_root)
    print(json.dumps({"steam_root": steam_root, "games": games}, indent=2, ensure_ascii=False))
    return 0


def cmd_inspect_prefix(args):
    result = proton.inspect_prefix(args.prefix)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_launch(args):
    try:
        # Default Electron args for better Wine performance; can be overridden via OVLS_VORTEX_ARGS
        if os.environ.get("OVLS_VORTEX_ARGS"):
            extra_args = os.environ["OVLS_VORTEX_ARGS"].split()
        else:
            extra_args = ["--disable-gpu"]
        if args.vortex_args:
            extra_args.extend(args.vortex_args)

        if _is_heroic_vortex_prefix(args.prefix):
            return _run_heroic_vortex(args.prefix, args.vortex, vortex_args=extra_args)
        if _is_lutris_vortex_prefix(args.prefix):
            return _run_lutris_vortex(args.prefix, args.vortex, vortex_args=extra_args)
        if _is_bottles_vortex_prefix(args.prefix):
            return _run_bottles_vortex(args.prefix, args.vortex, vortex_args=extra_args)

        return proton.launch_vortex(
            args.proton or _default_proton(args.prefix),
            args.vortex,
            args.prefix,
            steam_client_path=args.steam_client,
            vortex_args=extra_args,
        )
    except (OSError, ValueError) as exc:
        print(f"Launch failed: {exc}", file=sys.stderr)
        return 2


def _default_proton(prefix=None):
    return proton.default_proton(prefix)


def _is_heroic_vortex_prefix(prefix):
    # One detector for install, UI, launch and NXM.
    return package._is_heroic_vortex_prefix(prefix)


def _is_lutris_vortex_prefix(prefix):
    return package._is_lutris_vortex_prefix(prefix)


def _is_bottles_vortex_prefix(prefix):
    return package._is_bottles_vortex_prefix(prefix)


def _heroic_nxm_launch_url(app_name, uri):
    from urllib.parse import quote
    return (
        "heroic://launch?"
        f"appName={quote(str(app_name), safe='')}"
        "&runner=sideload"
        f"&arg={quote('-d', safe='')}"
        f"&arg={quote(str(uri), safe='')}"
    )


def _open_heroic_protocol(url):
    import shutil
    import subprocess
    opener = shutil.which("xdg-open") or shutil.which("gio")
    if not opener:
        raise ValueError("No system opener found for heroic:// protocol (xdg-open/gio missing)")
    cmd = [opener]
    if os.path.basename(opener) == "gio":
        cmd.append("open")
    cmd.append(url)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return {"pid": proc.pid, "opener": opener}


def _vortex_running_in_prefix(prefix):
    """Best-effort check: is Vortex.exe running in this Wine prefix?

    Used only to avoid Heroic full game relaunch when Vortex is already open.
    A false negative falls back to heroic://launch; a false positive causes a
    direct -d delivery attempt instead of a relaunch.

    Detection is prefix-aware: a Vortex.exe process counts only when its
    environment links it to the target prefix (STEAM_COMPAT_DATA_PATH == prefix,
    WINEPREFIX == <prefix>/pfx for Steam/Heroic, or WINEPREFIX == prefix for
    Lutris). If /proc is unavailable or process data cannot be read, returns
    False (no unjustified positive).
    """
    try:
        prefix_path = Path(prefix).expanduser()
        target_prefix = os.path.realpath(str(prefix_path))
        target_pfx = os.path.realpath(str(prefix_path / "pfx"))
    except Exception:
        return False

    proc_root = "/proc"
    try:
        if not os.path.isdir(proc_root):
            return False
        pids = os.listdir(proc_root)
    except Exception:
        return False

    for pid in pids:
        if not pid.isdigit():
            continue
        proc_dir = os.path.join(proc_root, pid)
        try:
            with open(os.path.join(proc_dir, "cmdline"), "rb") as f:
                cmdline_raw = f.read()
        except Exception:
            continue
        if not cmdline_raw:
            continue
        cmdline_args = [a.decode("utf-8", errors="replace") for a in cmdline_raw.split(b"\0") if a]
        if not any("Vortex.exe" in arg for arg in cmdline_args):
            continue

        try:
            with open(os.path.join(proc_dir, "environ"), "rb") as f:
                environ_raw = f.read()
        except Exception:
            continue
        if not environ_raw:
            continue

        env = {}
        for entry in environ_raw.split(b"\0"):
            if not entry or b"=" not in entry:
                continue
            key, value = entry.split(b"=", 1)
            try:
                env[key.decode("utf-8", errors="replace")] = value.decode("utf-8", errors="replace")
            except Exception:
                continue

        try:
            compat = env.get("STEAM_COMPAT_DATA_PATH")
            if compat and os.path.realpath(str(Path(compat).expanduser())) == target_prefix:
                return True
            wineprefix = env.get("WINEPREFIX")
            if wineprefix:
                wineprefix_real = os.path.realpath(str(Path(wineprefix).expanduser()))
                # Steam/Heroic use <prefix>/pfx.
                if wineprefix_real == target_pfx:
                    return True
                # Lutris uses the prefix itself; only relevant when there is
                # no pfx entry (with pfx -> . both paths already match above).
                # Bottles uses the prefix itself as WINEPREFIX too: classic
                # bottles have no pfx/, UMU prefixes keep pfx/ inside but
                # are Bottles-owned.
                if wineprefix_real == target_prefix and (
                    not os.path.exists(str(prefix_path / "pfx"))
                    or _is_bottles_vortex_prefix(prefix_path)
                ):
                    return True
        except Exception:
            continue

    return False


def _heroic_runner_command(prefix, vortex_exe, uri=None, vortex_args=None):
    """Build Heroic-configured runner command for Vortex.

    Autonomous Heroic path: no Steam Proton discovery, no Steam compatdata lookup,
    no steam.find_steam_root(). Used for Heroic NXM direct delivery and for normal
    Heroic launch when OVLS launcher/cmd_launch runs Vortex.
    """
    import heroic
    info = heroic.vortex_prefix_info(prefix) or {}
    wine_version = None
    for game in info.get("games") or []:
        wv = game.get("wine_version")
        if isinstance(wv, dict) and wv.get("bin"):
            wine_version = wv
            break
    if not wine_version:
        raise ValueError("Heroic runner not found in GamesConfig for prefix")

    bin_path = str(Path(str(wine_version.get("bin"))).expanduser())
    wtype = str(wine_version.get("type") or "").lower()
    name = str(wine_version.get("name") or "").lower()
    is_proton = wtype == "proton" or "proton" in name or os.path.basename(bin_path) == "proton"
    if not os.path.isfile(bin_path):
        raise ValueError(f"Heroic runner binary not found: {bin_path}")

    prefix = Path(prefix).expanduser()
    compat = str(prefix)
    wineprefix = str(prefix / "pfx")
    env = os.environ.copy()
    env["WINEPREFIX"] = wineprefix
    env["STEAM_COMPAT_DATA_PATH"] = compat
    # Proton runtime requires this var; keep existing value if present,
    # otherwise use a neutral fallback (not Steam root discovery/compatdata).
    if not env.get("STEAM_COMPAT_CLIENT_INSTALL_PATH"):
        env["STEAM_COMPAT_CLIENT_INSTALL_PATH"] = compat
    # Protonfixes expects UMU_ID/SteamAppId/SteamGameId or digits in
    # STEAM_COMPAT_DATA_PATH; Heroic prefixes have no app-id digits in path.
    env.setdefault("UMU_ID", "umu-default")
    env.setdefault("GAMEID", "umu-default")

    args = [str(a) for a in (vortex_args or []) if str(a)]
    if args and args[0] == "--":
        args = args[1:]
    if uri:
        # -d URI must be present; avoid duplicating if caller already included it.
        has_d = any(a == "-d" for a in args)
        if not has_d:
            args = ["-d", str(uri)] + args
        elif str(uri) not in args:
            args = args + [str(uri)]

    if is_proton:
        cmd = [bin_path, "waitforexitandrun", str(vortex_exe), *args]
    else:
        cmd = [bin_path, str(vortex_exe), *args]
    return cmd, env


def _find_vortex_userdata_dirs(prefix):
    prefix = Path(prefix).expanduser()
    users_dirs = [prefix / "pfx" / "drive_c" / "users"]
    direct = prefix / "drive_c" / "users"
    if direct != users_dirs[0]:
        # Lutris prefixes are Wine prefixes themselves (no pfx wrapper);
        # pfx stays first so Steam/Heroic behavior is unchanged.
        users_dirs.append(direct)
    found = []
    seen = set()
    for users_dir in users_dirs:
        if not users_dir.is_dir():
            continue
        try:
            for user_dir in users_dir.iterdir():
                if not user_dir.is_dir():
                    continue
                candidate = user_dir / "AppData" / "Roaming" / "Vortex"
                if not candidate.is_dir():
                    continue
                try:
                    key = str(candidate.resolve())
                except OSError:
                    key = str(candidate)
                if key in seen:
                    continue
                seen.add(key)
                found.append(candidate)
        except OSError:
            continue
    # Prefer steamuser if present for determinism.
    found.sort(key=lambda p: (0 if p.parts[-4] == "steamuser" else 1, str(p)))
    return found


def _write_pending_nxm(prefix, uri):
    """Write NXM handoff file for the running Vortex OVLS extension.

    Overwrites a single file (no accumulation). Extension consumes and deletes it.
    """
    import json, time, tempfile
    dirs = _find_vortex_userdata_dirs(prefix)
    if not dirs:
        raise ValueError("Vortex userData directory not found in prefix")
    payload = {"url": uri, "ts": int(time.time()), "pid": os.getpid()}
    last_err = None
    for d in dirs:
        target = d / "ovls-pending-nxm.json"
        try:
            fd, tmp = tempfile.mkstemp(prefix=".ovls-nxm-", dir=str(d))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, target)
            finally:
                try:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
                except OSError:
                    pass
            return {"path": str(target)}
        except OSError as exc:
            last_err = exc
    raise ValueError(f"Could not write pending NXM file: {last_err}")


def _spawn_detached(cmd, env, log_path=None):
    """Start a detached process and capture its output in one diagnostic log."""
    import subprocess
    resolved_log = str(Path(log_path).expanduser()) if log_path else None
    log_f = None
    if resolved_log:
        try:
            Path(resolved_log).parent.mkdir(parents=True, exist_ok=True)
            # Overwrite: keep only last diagnostic, no unbounded growth.
            log_f = open(resolved_log, "wb")
        except Exception:
            log_f = None
            resolved_log = None
    try:
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_f if log_f is not None else subprocess.DEVNULL,
            stderr=log_f if log_f is not None else subprocess.DEVNULL,
            start_new_session=True,
            cwd=os.path.expanduser("~"),
        )
    finally:
        if log_f is not None:
            try:
                log_f.close()
            except Exception:
                pass
    result = {"pid": proc.pid, "command": cmd[0]}
    if resolved_log:
        result["log"] = resolved_log
    return result


def _spawn_heroic_vortex(prefix, vortex_args=None, log_path=None, vortex_exe=None, uri=None):
    """Detached Heroic launch. Autonomous: no Steam discovery/client path."""
    prefix = Path(prefix).expanduser()
    exe = Path(vortex_exe).expanduser() if vortex_exe else (
        prefix / "pfx" / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
    )
    if not exe.is_file():
        raise ValueError(f"Vortex.exe not found: {exe}")
    cmd, env = _heroic_runner_command(prefix, exe, uri=uri, vortex_args=vortex_args)
    return _spawn_detached(cmd, env, log_path)


def _spawn_lutris_vortex(prefix, vortex_args=None, log_path=None, vortex_exe=None, uri=None):
    """Detached Lutris launch. Uses the runner configured for the prefix."""
    import lutris
    prefix = Path(prefix).expanduser()
    if vortex_exe:
        exe = Path(vortex_exe).expanduser()
    else:
        wine_prefix = lutris._vortex_wine_prefix(prefix) or prefix
        exe = wine_prefix / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
    if not exe.is_file():
        raise ValueError(f"Vortex.exe not found: {exe}")
    args = [str(a) for a in (vortex_args or []) if str(a)]
    if uri:
        # -d URI must be present; keep the URI next to -d and never duplicate it.
        if "-d" not in args:
            args = ["-d", str(uri)] + args
        elif str(uri) not in args:
            index = args.index("-d")
            args = args[: index + 1] + [str(uri)] + args[index + 1:]
    cmd, env = lutris.runner_command(prefix, exe, arguments=args)
    return _spawn_detached(cmd, env, log_path)


def _spawn_heroic_nxm_direct(prefix, uri):
    """Fallback direct NXM launch (diagnostics/fallback)."""
    return _spawn_heroic_vortex(
        prefix,
        vortex_args=["-d", uri],
        log_path=str(desktop.data_home() / "ovls" / "nxm-direct.log"),
        uri=uri,
    )


def _run_heroic_vortex(prefix, vortex_exe, vortex_args=None):
    """Foreground Heroic launch for cmd_launch. Autonomous: no Steam dependency."""
    import subprocess
    prefix = Path(prefix).expanduser()
    exe = Path(vortex_exe).expanduser()
    if not exe.is_file():
        raise ValueError(f"Vortex.exe not found: {exe}")
    cmd, env = _heroic_runner_command(prefix, exe, uri=None, vortex_args=vortex_args)
    return subprocess.run(cmd, env=env, check=False).returncode


def _run_lutris_vortex(prefix, vortex_exe, vortex_args=None):
    """Foreground Lutris launch for cmd_launch.

    Uses the runner configured for the Lutris game that owns the prefix
    (Wine build or umu/Proton), without any Steam dependency.
    """
    import subprocess
    prefix = Path(prefix).expanduser()
    exe = Path(vortex_exe).expanduser()
    if not exe.is_file():
        raise ValueError(f"Vortex.exe not found: {exe}")
    import lutris
    cmd, env = lutris.runner_command(prefix, exe, arguments=vortex_args)
    return subprocess.run(cmd, env=env, check=False).returncode


def _spawn_bottles_vortex(prefix, vortex_args=None, log_path=None, vortex_exe=None, uri=None):
    """Detached Bottles launch. Uses bottles-cli for the owning entry."""
    import bottles
    prefix = Path(prefix).expanduser()
    args = [str(a) for a in (vortex_args or []) if str(a)]
    if uri:
        if "-d" not in args:
            args = ["-d", str(uri)] + args
        elif str(uri) not in args:
            index = args.index("-d")
            args = args[: index + 1] + [str(uri)] + args[index + 1:]
    cmd, env = bottles.runner_command(prefix, executable=vortex_exe, arguments=args)
    return _spawn_detached(cmd, env, log_path)


def _run_bottles_vortex(prefix, vortex_exe, vortex_args=None):
    """Foreground Bottles launch for cmd_launch.

    Runs Vortex through the Bottles entry that owns the prefix
    (``bottles-cli run`` for a classic bottle, ``bottles-cli umu run``
    for a UMU game), without any Steam dependency.
    """
    import subprocess
    import bottles
    prefix = Path(prefix).expanduser()
    exe = Path(vortex_exe).expanduser() if vortex_exe else None
    if exe is not None and not exe.is_file():
        raise ValueError(f"Vortex.exe not found: {exe}")
    cmd, env = bottles.runner_command(prefix, executable=str(exe) if exe else None, arguments=vortex_args)
    return subprocess.run(cmd, env=env, check=False).returncode


def cmd_nxm(args):
    uri = (args.uri or "").strip()
    if not uri.lower().startswith("nxm://"):
        print("NXM handler: expected an nxm:// URL", file=sys.stderr)
        return 2
    prefix = Path(args.prefix).expanduser()

    if _is_heroic_vortex_prefix(prefix):
        try:
            import heroic
            app, err = heroic.find_heroic_vortex_sideload_app(prefix)
            if err or not app:
                raise ValueError(
                    f"Heroic Vortex sideload app not found for prefix: {err or 'unknown'}"
                )
            if _vortex_running_in_prefix(prefix):
                try:
                    result = _write_pending_nxm(prefix, uri)
                    result.update({
                        "status": "queued",
                        "uri": uri,
                        "handler": "heroic_extension_handoff",
                        "app_name": app["app_name"],
                        "prefix": str(prefix),
                    })
                except Exception as handoff_exc:
                    # Fallback: direct launch (may hit single-instance/DB lock race).
                    result = _spawn_heroic_nxm_direct(prefix, uri)
                    result.update({
                        "status": "launched",
                        "uri": uri,
                        "handler": "heroic_direct_running",
                        "app_name": app["app_name"],
                        "prefix": str(prefix),
                        "handoff_error": str(handoff_exc),
                    })
            else:
                launch_url = _heroic_nxm_launch_url(app["app_name"], uri)
                result = _open_heroic_protocol(launch_url)
                result.update({
                    "status": "launched",
                    "uri": uri,
                    "handler": "heroic_protocol",
                    "app_name": app["app_name"],
                    "prefix": str(prefix),
                })
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except (OSError, ValueError) as exc:
            print(f"NXM handler failed: {exc}", file=sys.stderr)
            return 2

    if _is_lutris_vortex_prefix(prefix):
        try:
            if _vortex_running_in_prefix(prefix):
                try:
                    result = _write_pending_nxm(prefix, uri)
                    result.update({
                        "status": "queued",
                        "uri": uri,
                        "handler": "lutris_extension_handoff",
                        "prefix": str(prefix),
                    })
                except Exception as handoff_exc:
                    # Fallback: direct launch (may hit single-instance race).
                    result = _spawn_lutris_vortex(
                        prefix,
                        vortex_args=["-d", uri],
                        log_path=str(desktop.data_home() / "ovls" / "nxm-direct.log"),
                        uri=uri,
                    )
                    result.update({
                        "status": "launched",
                        "uri": uri,
                        "handler": "lutris_direct_running",
                        "prefix": str(prefix),
                        "handoff_error": str(handoff_exc),
                    })
            else:
                result = _spawn_lutris_vortex(
                    prefix,
                    vortex_args=["-d", uri],
                    log_path=str(desktop.data_home() / "ovls" / "nxm-direct.log"),
                    uri=uri,
                )
                result.update({
                    "status": "launched",
                    "uri": uri,
                    "handler": "lutris_direct",
                    "prefix": str(prefix),
                })
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except (OSError, ValueError) as exc:
            print(f"NXM handler failed: {exc}", file=sys.stderr)
            return 2

    if _is_bottles_vortex_prefix(prefix):
        try:
            if _vortex_running_in_prefix(prefix):
                try:
                    result = _write_pending_nxm(prefix, uri)
                    result.update({
                        "status": "queued",
                        "uri": uri,
                        "handler": "bottles_extension_handoff",
                        "prefix": str(prefix),
                    })
                except Exception as handoff_exc:
                    # Fallback: direct launch (may hit single-instance race).
                    result = _spawn_bottles_vortex(
                        prefix,
                        vortex_args=["-d", uri],
                        log_path=str(desktop.data_home() / "ovls" / "nxm-direct.log"),
                        uri=uri,
                    )
                    result.update({
                        "status": "launched",
                        "uri": uri,
                        "handler": "bottles_direct_running",
                        "prefix": str(prefix),
                        "handoff_error": str(handoff_exc),
                    })
            else:
                result = _spawn_bottles_vortex(
                    prefix,
                    vortex_args=["-d", uri],
                    log_path=str(desktop.data_home() / "ovls" / "nxm-direct.log"),
                    uri=uri,
                )
                result.update({
                    "status": "launched",
                    "uri": uri,
                    "handler": "bottles_direct",
                    "prefix": str(prefix),
                })
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except (OSError, ValueError) as exc:
            print(f"NXM handler failed: {exc}", file=sys.stderr)
            return 2

    vortex = args.vortex or str(
        prefix / "pfx" / "drive_c" / "Program Files" / "Vortex" / "Vortex.exe"
    )
    try:
        proton_path = args.proton or _default_proton(prefix)
        # Default Electron args for better Wine performance; can be overridden via OVLS_VORTEX_ARGS
        if os.environ.get("OVLS_VORTEX_ARGS"):
            extra_args = ["-d", uri] + os.environ["OVLS_VORTEX_ARGS"].split()
        else:
            extra_args = ["-d", uri, "--disable-gpu"]
        result = proton.spawn_vortex(
            proton_path,
            vortex,
            str(prefix),
            steam_client_path=args.steam_client,
            vortex_args=extra_args,
            log_path=str(desktop.data_home() / "ovls" / "nxm.log"),
        )
    except (OSError, ValueError) as exc:
        print(f"NXM handler failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"status": "launched", "uri": uri, **result}, indent=2, ensure_ascii=False))
    return 0


def cmd_launcher(args):
    return launcher.run()


def cmd_manager(args):
    return manager.run()


def cmd_shortcuts(args):
    try:
        if args.shortcuts_command == "install":
            result = shortcuts.install(
                dry_run=args.dry_run,
                applications=args.apps_dir,
                desktop_path=args.desktop_dir,
            )
        elif args.shortcuts_command == "remove":
            result = shortcuts.remove(
                applications=args.apps_dir,
                desktop_path=args.desktop_dir,
            )
        else:
            result = shortcuts.status(
                applications=args.apps_dir,
                desktop_path=args.desktop_dir,
            )
    except OSError as exc:
        print(f"Shortcuts failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("status") == "ok" else 1


def cmd_install_extension(args):
    try:
        result = extension_installer.install_extension(args.source, args.prefix)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get("status") in ("installed", "unchanged") else 1
    except (OSError, ValueError) as exc:
        print(f"Extension installation failed: {exc}", file=sys.stderr)
        return 2


def cmd_remove_extension(args):
    try:
        result = extension_installer.remove_extension(args.prefix)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(f"Extension removal failed: {exc}", file=sys.stderr)
        return 2


def cmd_install(args):
    backup_root = None
    if args.backup:
        stamp = package._stamp()
        backup_root = os.path.join(args.backup_root, stamp, "extension")
    try:
        result = installer.install(
            args.prefix,
            args.source,
            fix_steam_library=not args.no_steam_library,
            backup_root=backup_root,
            dry_run=args.dry_run,
            force=args.force,
            with_desktop=not args.no_desktop,
            applications_dir=args.desktop_dir,
        )
        heroic_discovery_snapshot = {"status": "skipped", "reason": "dry_run" if args.dry_run else "not_attempted"}
        if not args.dry_run:
            try:
                heroic_discovery_snapshot = extension_installer.refresh_heroic_snapshot(args.prefix)
            except Exception as exc:
                heroic_discovery_snapshot = {"status": "error", "reason": str(exc)}
        result["heroic_discovery_snapshot"] = heroic_discovery_snapshot
        lutris_discovery_snapshot = {"status": "skipped", "reason": "dry_run" if args.dry_run else "not_attempted"}
        if not args.dry_run:
            try:
                lutris_discovery_snapshot = extension_installer.refresh_lutris_snapshot(args.prefix)
            except Exception as exc:
                lutris_discovery_snapshot = {"status": "error", "reason": str(exc)}
        result["lutris_discovery_snapshot"] = lutris_discovery_snapshot
        bottles_discovery_snapshot = {"status": "skipped", "reason": "dry_run" if args.dry_run else "not_attempted"}
        if not args.dry_run:
            try:
                bottles_discovery_snapshot = extension_installer.refresh_bottles_snapshot(args.prefix)
            except Exception as exc:
                bottles_discovery_snapshot = {"status": "error", "reason": str(exc)}
        result["bottles_discovery_snapshot"] = bottles_discovery_snapshot
        print(json.dumps(result, indent=2, ensure_ascii=False))
        if backup_root is not None and result.get("status") == "ok":
            package._cleanup_old_backups(args.backup_root)
        registry_state = result.get("vortex_registry", {})
        print(
            f"Vortex uninstall key: {registry_state.get('action', 'unknown')}"
            + (f" (backup: {registry_state['backup']})" if registry_state.get("backup") else ""),
            file=sys.stderr,
        )
        handler = result.get("nxm_handler", {})
        print(f"NXM handler: {handler.get('status', 'unknown')}", file=sys.stderr)
        return 0 if result.get("status") == "ok" else 1
    except (OSError, ValueError) as exc:
        print(f"Installation failed: {exc}", file=sys.stderr)
        return 2


def cmd_verify(args):
    try:
        result = installer.verify(
            args.prefix,
            args.source,
            with_desktop=not args.no_desktop,
            applications_dir=args.desktop_dir,
        )
        heroic_discovery_snapshot = {"status": "skipped", "reason": "not_attempted"}
        try:
            heroic_discovery_snapshot = extension_installer.refresh_heroic_snapshot(args.prefix)
        except Exception as exc:
            heroic_discovery_snapshot = {"status": "error", "reason": str(exc)}
        result["heroic_discovery_snapshot"] = heroic_discovery_snapshot
        lutris_discovery_snapshot = {"status": "skipped", "reason": "not_attempted"}
        try:
            lutris_discovery_snapshot = extension_installer.refresh_lutris_snapshot(args.prefix)
        except Exception as exc:
            lutris_discovery_snapshot = {"status": "error", "reason": str(exc)}
        result["lutris_discovery_snapshot"] = lutris_discovery_snapshot
        bottles_discovery_snapshot = {"status": "skipped", "reason": "not_attempted"}
        try:
            bottles_discovery_snapshot = extension_installer.refresh_bottles_snapshot(args.prefix)
        except Exception as exc:
            bottles_discovery_snapshot = {"status": "error", "reason": str(exc)}
        result["bottles_discovery_snapshot"] = bottles_discovery_snapshot
        print(json.dumps(result, indent=2, ensure_ascii=False))
        registry_state = result.get("vortex_registry", {})
        print(
            f"Vortex uninstall key: {registry_state.get('status', 'unknown')}",
            file=sys.stderr,
        )
        handler = result.get("nxm_handler", {})
        print(f"NXM handler: {handler.get('status', 'unknown')}", file=sys.stderr)
        return 0 if result["status"] == "ok" else 1
    except (OSError, ValueError) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 2


def cmd_uninstall(args):
    """Uninstall through the same full scenario as ``package uninstall``."""
    return cmd_package(
        argparse.Namespace(package_command="uninstall", prefix=args.prefix, dry_run=False)
    )


def cmd_package(args):
    if args.package_command == "ui":
        return setup_ui.run()
    try:
        if args.package_command in ("install", "update"):
            result = package.install(
                prefix=args.prefix,
                dry_run=args.dry_run,
                update=args.package_command == "update",
            )
        elif args.package_command == "verify":
            result = package.verify(prefix=args.prefix)
        else:
            result = package.uninstall(prefix=args.prefix)
    except (OSError, ValueError) as exc:
        print(f"Package {args.package_command} failed: {exc}", file=sys.stderr)
        return 2
    if not args.prefix and result.get("reason") == "prefix_not_found":
        print(result.get("message", ""), file=sys.stderr)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("status") in (
        "ok", "unchanged", "would_install", "would_update"
    ) else 1


def cmd_check_fs(args):
    path = args.path
    result = {
        "case_sensitivity": filesystem.check_case_sensitivity(path),
        "hardlink": filesystem.check_hardlink(path),
        "writable": filesystem.check_writable(path),
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_refresh_heroic_discovery(args):
    """Refresh the managed Heroic discovery snapshot, optionally watching."""
    try:
        prefix = Path(args.prefix).expanduser().resolve()
    except OSError as exc:
        print(f"Invalid prefix: {exc}", file=sys.stderr)
        return 2

    if args.watch:
        result = heroic_watcher.watch(
            prefix,
            interval=args.interval,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get("status") in ("stopped", "already_running") else 1

    result = extension_installer.refresh_heroic_snapshot(str(prefix))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("status") in ("written", "unchanged") else 1


def cmd_refresh_lutris_discovery(args):
    """Refresh the managed Lutris discovery snapshot, optionally watching."""
    try:
        prefix = Path(args.prefix).expanduser().resolve()
    except OSError as exc:
        print(f"Invalid prefix: {exc}", file=sys.stderr)
        return 2

    if args.watch:
        result = lutris_watcher.watch(
            prefix,
            interval=args.interval,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get("status") in ("stopped", "already_running") else 1

    result = extension_installer.refresh_lutris_snapshot(str(prefix))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("status") in ("written", "unchanged") else 1


def cmd_refresh_bottles_discovery(args):
    """Refresh the managed Bottles discovery snapshot, optionally watching."""
    try:
        prefix = Path(args.prefix).expanduser().resolve()
    except OSError as exc:
        print(f"Invalid prefix: {exc}", file=sys.stderr)
        return 2

    if args.watch:
        result = bottles_watcher.watch(
            prefix,
            interval=args.interval,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get("status") in ("stopped", "already_running") else 1

    result = extension_installer.refresh_bottles_snapshot(str(prefix))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("status") in ("written", "unchanged") else 1


def cmd_refresh_epic_discovery(args):
    """Refresh standalone Epic managed manifests (Steam only), optionally watching."""
    try:
        prefix = Path(args.prefix).expanduser().resolve()
    except OSError as exc:
        print(f"Invalid prefix: {exc}", file=sys.stderr)
        return 2

    if args.watch:
        result = epic_watcher.watch(
            prefix,
            interval=args.interval,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get("status") in ("stopped", "already_running") else 1

    result = extension_installer.refresh_epic_managed_games(str(prefix))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("status") in ("written", "unchanged") else 1


def cmd_refresh_minigalaxy_discovery(args):
    """Refresh standalone Minigalaxy managed entries (Steam only), optionally watching."""
    try:
        prefix = Path(args.prefix).expanduser().resolve()
    except OSError as exc:
        print(f"Invalid prefix: {exc}", file=sys.stderr)
        return 2

    if args.watch:
        result = minigalaxy_watcher.watch(
            prefix,
            interval=args.interval,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get("status") in ("stopped", "already_running") else 1

    result = extension_installer.refresh_minigalaxy_managed_games(str(prefix))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("status") in ("written", "unchanged") else 1


def cmd_diagnostics(args):
    steam_root = steam.find_steam_root()
    prefix = args.prefix
    result = diagnostics.collect_all(steam_root, prefix)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def main():
    parser = argparse.ArgumentParser(description=core.APP_NAME)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status")
    sub.add_parser("discover")

    p = sub.add_parser("inspect-prefix")
    p.add_argument("prefix")

    p = sub.add_parser("launch", help="Launch Vortex through Proton")
    p.add_argument(
        "--proton",
        default=None,
        help="Path to the Proton executable (defaults to the Proton selected in Steam when available)",
    )
    p.add_argument("--vortex", required=True, help="Path to Vortex.exe inside the prefix")
    p.add_argument("--prefix", required=True, help="Proton compatdata directory containing pfx/")
    p.add_argument(
        "--steam-client",
        default=None,
        help="Steam client directory (defaults to STEAM_COMPAT_CLIENT_INSTALL_PATH or discovery)",
    )
    p.add_argument("vortex_args", nargs=argparse.REMAINDER, help="Arguments for Vortex, after --")

    sub.add_parser("launcher", help="Desktop launcher: find the prefix and start Vortex")
    sub.add_parser("manager", help="Graphical manager (kdialog, zenity fallback)")

    p = sub.add_parser("shortcuts", help="Desktop shortcuts for the installed OVLS copy")
    shortcuts_sub = p.add_subparsers(dest="shortcuts_command", required=True)
    for name in ("install", "remove", "status"):
        sp = shortcuts_sub.add_parser(name)
        sp.add_argument(
            "--desktop-dir",
            default=None,
            help="Desktop directory override (defaults to XDG_DESKTOP_DIR/xdg-user-dir)",
        )
        sp.add_argument(
            "--apps-dir",
            default=None,
            help="Applications directory override (defaults to XDG data home)",
        )
        if name == "install":
            sp.add_argument(
                "--dry-run",
                action="store_true",
                help="Report what would be written without touching the desktop",
            )

    p = sub.add_parser("nxm", help="Open an nxm:// URL in the official Vortex (NXM handler)")
    p.add_argument("--prefix", required=True, help="Proton compatdata directory containing pfx/")
    p.add_argument("--uri", required=True, help="nxm:// URL received from the desktop handler")
    p.add_argument("--proton", default=None, help="Proton executable (defaults to the Proton selected in Steam when available)")
    p.add_argument("--vortex", default=None, help="Vortex.exe path (defaults to the prefix install)")
    p.add_argument(
        "--steam-client",
        default=None,
        help="Steam client directory (defaults to STEAM_COMPAT_CLIENT_INSTALL_PATH or discovery)",
    )

    p = sub.add_parser("install-extension", help="Install or update the OVLS Extension")
    p.add_argument(
        "--prefix",
        required=True,
        help="Proton compatdata directory containing pfx/",
    )
    p.add_argument(
        "--source",
        default=DEFAULT_EXTENSION,
        help="Extension package directory (defaults to the in-project package)",
    )

    p = sub.add_parser("remove-extension", help="Remove the managed OVLS Extension")
    p.add_argument(
        "--prefix",
        required=True,
        help="Proton compatdata directory containing pfx/",
    )

    p = sub.add_parser("install", help="Install OVLS Linux Support components into a Proton prefix")
    p.add_argument("--prefix", required=True, help="Proton compatdata directory containing pfx/")
    p.add_argument(
        "--source",
        default=DEFAULT_EXTENSION,
        help="Extension package directory (defaults to the in-project package)",
    )
    p.add_argument(
        "--no-steam-library",
        action="store_true",
        help="Do not create Steam/config/libraryfolders.vdf in the prefix",
    )
    p.add_argument(
        "--backup",
        action="store_true",
        help="Back up extension files and system.reg before they are overwritten",
    )
    p.add_argument(
        "--backup-root",
        default=str(desktop.data_home() / "ovls" / "backups"),
        help="Backup root (backups go to <root>/<timestamp>/extension)",
    )
    p.add_argument("--dry-run", action="store_true", help="Report actions without writing")
    p.add_argument("--force", action="store_true", help="Install even if Vortex is running")
    p.add_argument(
        "--no-desktop",
        action="store_true",
        help="Do not install the nxm:// desktop handler",
    )
    p.add_argument(
        "--desktop-dir",
        default=None,
        help="Applications directory for the NXM handler (defaults to XDG data home)",
    )

    p = sub.add_parser("verify", help="Verify installed OVLS components and prefix compatibility")
    p.add_argument("--prefix", required=True, help="Proton compatdata directory containing pfx/")
    p.add_argument(
        "--source",
        default=DEFAULT_EXTENSION,
        help="Extension package directory (defaults to the in-project package)",
    )
    p.add_argument(
        "--no-desktop",
        action="store_true",
        help="Do not check the nxm:// desktop handler",
    )
    p.add_argument(
        "--desktop-dir",
        default=None,
        help="Applications directory for the NXM handler (defaults to XDG data home)",
    )

    p = sub.add_parser(
        "uninstall",
        help="Full OVLS uninstall (same scenario as 'package uninstall')",
    )
    p.add_argument("--prefix", required=True, help="Proton compatdata directory containing pfx/")

    p = sub.add_parser(
        "package",
        help="Install, update, verify or remove the autonomous OVLS package",
    )
    package_sub = p.add_subparsers(dest="package_command", required=True)
    for name in ("install", "update", "verify", "uninstall"):
        sp = package_sub.add_parser(name)
        sp.add_argument(
            "--prefix",
            default=None,
            help="Proton compatdata directory (defaults to the remembered or discovered prefix)",
        )
        if name in ("install", "update"):
            sp.add_argument("--dry-run", action="store_true", help="Report actions without writing")
    package_sub.add_parser("ui", help="Open the graphical installer (Desktop Mode)")

    p = sub.add_parser("check-fs")
    p.add_argument("path")

    p = sub.add_parser(
        "refresh-heroic-discovery",
        help="Refresh (or watch) the managed Heroic discovery snapshot",
    )
    p.add_argument("--prefix", required=True, help="Proton compatdata directory containing pfx/")
    p.add_argument(
        "--watch",
        action="store_true",
        help="Keep the snapshot in sync until Vortex exits (blocking)",
    )
    p.add_argument(
        "--interval",
        type=int,
        default=heroic_watcher.WATCH_INTERVAL_SECONDS,
        help="Seconds between refresh passes in --watch mode",
    )

    p = sub.add_parser(
        "refresh-lutris-discovery",
        help="Refresh (or watch) the managed Lutris discovery snapshot",
    )
    p.add_argument("--prefix", required=True, help="Wine prefix used by the Vortex Extension")
    p.add_argument(
        "--watch",
        action="store_true",
        help="Keep the snapshot in sync until Vortex exits (blocking)",
    )
    p.add_argument(
        "--interval",
        type=int,
        default=lutris_watcher.WATCH_INTERVAL_SECONDS,
        help="Seconds between refresh passes in --watch mode",
    )

    p = sub.add_parser(
        "refresh-bottles-discovery",
        help="Refresh (or watch) the managed Bottles discovery snapshot",
    )
    p.add_argument("--prefix", required=True, help="Wine prefix used by the Vortex Extension")
    p.add_argument(
        "--watch",
        action="store_true",
        help="Keep the snapshot in sync until Vortex exits (blocking)",
    )
    p.add_argument(
        "--interval",
        type=int,
        default=bottles_watcher.WATCH_INTERVAL_SECONDS,
        help="Seconds between refresh passes in --watch mode",
    )

    p = sub.add_parser(
        "refresh-epic-discovery",
        help="Refresh (or watch) standalone Epic managed manifests (Steam Vortex only)",
    )
    p.add_argument("--prefix", required=True, help="Wine prefix used by the Vortex Extension")
    p.add_argument(
        "--watch",
        action="store_true",
        help="Keep managed manifests in sync until Vortex exits (blocking)",
    )
    p.add_argument(
        "--interval",
        type=int,
        default=epic_watcher.WATCH_INTERVAL_SECONDS,
        help="Seconds between refresh passes in --watch mode",
    )

    p = sub.add_parser(
        "refresh-minigalaxy-discovery",
        help="Refresh (or watch) standalone Minigalaxy managed entries (Steam Vortex only)",
    )
    p.add_argument("--prefix", required=True, help="Wine prefix used by the Vortex Extension")
    p.add_argument(
        "--watch",
        action="store_true",
        help="Keep managed entries in sync until Vortex exits (blocking)",
    )
    p.add_argument(
        "--interval",
        type=int,
        default=minigalaxy_watcher.WATCH_INTERVAL_SECONDS,
        help="Seconds between refresh passes in --watch mode",
    )

    p = sub.add_parser("diagnostics")
    p.add_argument("--prefix", default=None)

    args = parser.parse_args()

    handlers = {
        "status": cmd_status,
        "discover": cmd_discover,
        "inspect-prefix": cmd_inspect_prefix,
        "launch": cmd_launch,
        "nxm": cmd_nxm,
        "launcher": cmd_launcher,
        "manager": cmd_manager,
        "shortcuts": cmd_shortcuts,
        "install-extension": cmd_install_extension,
        "remove-extension": cmd_remove_extension,
        "install": cmd_install,
        "verify": cmd_verify,
        "uninstall": cmd_uninstall,
        "package": cmd_package,
        "check-fs": cmd_check_fs,
        "refresh-heroic-discovery": cmd_refresh_heroic_discovery,
        "refresh-lutris-discovery": cmd_refresh_lutris_discovery,
        "refresh-bottles-discovery": cmd_refresh_bottles_discovery,
        "refresh-epic-discovery": cmd_refresh_epic_discovery,
        "refresh-minigalaxy-discovery": cmd_refresh_minigalaxy_discovery,
        "diagnostics": cmd_diagnostics,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
