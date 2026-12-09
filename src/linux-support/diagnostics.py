import os
import platform


def collect_system_info():
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cwd": os.getcwd(),
    }


def collect_all(steam_root=None, prefix_path=None):
    import steam
    import proton
    import filesystem
    import registry

    if steam_root is None:
        steam_root = steam.find_steam_root()

    result = {
        "system": collect_system_info(),
        "steam_root": steam_root,
        "proton_versions": proton.find_proton_versions() if steam_root else [],
        "prefix": proton.inspect_prefix(prefix_path) if prefix_path else None,
    }

    if steam_root:
        result["games_count"] = len(steam.discover_games(steam_root))
        install = registry.find_vortex_install(prefix_path) if prefix_path else None
        result["vortex_install"] = install["install_dir"] if install else None
        result["case_sensitivity"] = filesystem.check_case_sensitivity(steam_root)
        result["hardlink"] = filesystem.check_hardlink(steam_root)

    try:
        import heroic
        result["heroic"] = heroic.heroic_status()
    except Exception as exc:
        result["heroic"] = {"found": False, "errors": [str(exc)]}

    try:
        import lutris
        result["lutris"] = lutris.lutris_status()
    except Exception as exc:
        result["lutris"] = {"found": False, "errors": [str(exc)]}

    try:
        import bottles
        result["bottles"] = bottles.bottles_status()
    except Exception as exc:
        result["bottles"] = {"found": False, "errors": [str(exc)]}

    try:
        import epic

        # Standalone Epic belongs to the Steam Vortex environment only.
        # Without a selected prefix keep the system-wide Steam default;
        # with one, skip Epic discovery for heroic/lutris/bottles kinds.
        epic_allowed = True
        if prefix_path:
            try:
                import package

                epic_allowed = package._prefix_kind(prefix_path) == "steam"
            except Exception:
                # Explicit prefix but unclassifiable: fail closed rather
                # than running Steam-only Epic discovery by default.
                epic_allowed = False
        if epic_allowed:
            result["epic"] = epic.epic_status()
        else:
            result["epic"] = {
                "found": False,
                "skipped": True,
                "reason": "steam_environment_only",
                "installations": [],
                "game_count": 0,
                "dlc_count": 0,
                "incomplete_count": 0,
                "errors": [],
            }
    except Exception as exc:
        result["epic"] = {"found": False, "errors": [str(exc)]}

    try:
        import minigalaxy

        # Standalone Minigalaxy belongs to the Steam Vortex environment
        # only, same gate as standalone Epic above.
        minigalaxy_allowed = True
        if prefix_path:
            try:
                import package

                minigalaxy_allowed = package._prefix_kind(prefix_path) == "steam"
            except Exception:
                minigalaxy_allowed = False
        if minigalaxy_allowed:
            result["minigalaxy"] = minigalaxy.minigalaxy_status()
        else:
            result["minigalaxy"] = {
                "found": False,
                "skipped": True,
                "reason": "steam_environment_only",
                "installations": [],
                "game_count": 0,
                "dlc_count": 0,
                "incomplete_count": 0,
                "errors": [],
            }
    except Exception as exc:
        result["minigalaxy"] = {"found": False, "errors": [str(exc)]}

    try:
        installs = []
        seen_roots = set()
        explicit = str(steam_root) if steam_root else None
        for install in steam.find_all_steam_roots():
            root = install["root"]
            seen_roots.add(root)
            try:
                game_count = len(steam.discover_games(root))
            except Exception:
                game_count = 0
            installs.append(
                {"type": install["type"], "root": root, "game_count": game_count}
            )
        if explicit and explicit not in seen_roots:
            try:
                game_count = len(steam.discover_games(explicit))
            except Exception:
                game_count = 0
            kind = "flatpak" if "/.var/app/" in explicit else "native"
            installs.insert(0, {"type": kind, "root": explicit, "game_count": game_count})
        result["steam_installs"] = installs
    except Exception as exc:
        result["steam_installs"] = [{"type": None, "root": steam_root, "game_count": 0, "errors": [str(exc)]}]

    return result
