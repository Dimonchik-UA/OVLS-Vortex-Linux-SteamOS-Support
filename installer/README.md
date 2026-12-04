# OVLS Installer — Standalone Package

This folder contains everything needed to install OVLS Linux Support on a SteamOS/Linux system. Copy this folder to any location (for example `~/Downloads/OVLS`) and run `install.sh` to install OVLS.

## Package contents

| File | Purpose |
|------|---------|
| `install.sh` | Entry point. Starts the OVLS package manager (`ovls.py package ...`). |
| `OVLS Installer.desktop` | Desktop shortcut that launches `install.sh`. Double-click or run from terminal. |
| `OVLS - GitHub Repository.desktop` | Shortcut that opens the project's GitHub repository. |
| `README.md` | This file. |
| `ovls/` | OVLS Python code, assets (including the Steam Library artwork set under `assets/steam-artwork/`) and Vortex Extension files. Contains `ovls.py` and subdirectories. |

Do not copy `install.sh` or `OVLS Installer.desktop` separately — they must remain inside this package folder together with `ovls/`.

## Shortcuts installed by OVLS

After installation, OVLS creates three shortcuts:

| Shortcut | Location | Purpose |
|----------|----------|---------|
| `ovls-vortex.desktop` | Applications menu **and** desktop | Not a supported way to launch Vortex: in testing it did not start Vortex. Use the Steam non-Steam shortcut instead. Name: `Vortex`. Comment: `Official Vortex on Linux`. Categories: `Game;`. |
| `ovls-manager.desktop` | Applications menu | Opens OVLS Manager for install/update/verify/uninstall and prefix changes. Name: `OVLS Manager`. Comment: `OVLS Manager (Official Vortex Linux Support)`. Categories: `Utility;`. |
| `ovls-nxm.desktop` | Protocol-handler entry (not shown as a regular application) | Registers the `nxm://` protocol handler for “Download with Vortex” buttons on Nexus Mods so the link can be passed to the official Vortex. Name: `OVLS NXM Handler`. Categories: `Game;`. |

The OVLS Manager appears in the `Utility;` category of your application menu.

Install and update also update the existing Steam non-Steam shortcut for the Vortex prefix you selected. The shortcut is renamed to `Vortex (OVLS)` and starts the OVLS launcher with the OVLS icon; its Steam appid and Proton prefix are kept. This is the supported way to launch Vortex — the `ovls-vortex.desktop` entry is not. In the same Steam profile, the bundled Library artwork is installed into `config/grid/` under that shortcut's appid. Other shortcuts, games and other Steam users are not changed. Before the first integration OVLS stores the original shortcut fields and artwork state in `~/.local/share/ovls/backups/steam-baseline.json`; updates never overwrite that baseline.

Steam must be closed while these files are changed. Install / Update first shows an information dialog if Steam is running, then waits up to about five minutes for Steam to exit. If Steam closes in time, the operation continues; if it is still open at the timeout, the whole operation is cancelled before any component is changed. Steam is never killed or restarted. If an earlier restore is still pending, OVLS reports the reason, leaves the shortcut and artwork unchanged until the retry succeeds, and continues with the other components. `Verify` shows the Steam shortcut and Steam artwork status.

## System requirements

- SteamOS 3.x, Desktop Mode (KDE Plasma)
- Steam installed
- Official Vortex installed in a Proton prefix
- **DW-Proton Latest and Proton-GE Latest** — both recommended for use with OVLS, not required (case-insensitive GE-Proton name match: starts with `GE-Proton` or contains `Proton-GE`); both worked normally with Vortex in our tests
- **Any other installed Proton** — works; OVLS honours the tool selected in Steam, or the installed tool recorded in `compatdata/<appid>/config_info` when there is no Steam selection
- Python 3
- `kdialog` or `zenity` (for graphical dialogs; CLI works without them)

## Prepare before installing

1. Install the official Vortex in a Proton prefix. The usual way is to add `vortex-setup-*.exe` to Steam as a non-Steam game, select a Proton compatibility tool (DW-Proton or GE-Proton are recommended) and run it once.
2. Make sure the prefix is writable.
3. Close Vortex before installing. The installer will refuse to proceed if Vortex is running.

Install searches for real Vortex installations: the saved prefix, the legacy location `~/Windows/prefix`, and every `<Steam root>/steamapps/compatdata/<appid>` that contains both `pfx/drive_c/users/` and `pfx/drive_c/Program Files/Vortex/Vortex.exe`, including roots in additional Steam libraries that are present and mounted. One match is used automatically; several matches show a list to choose from; if none is found, the graphical installer opens a directory chooser and validates the folder you pick. You can always pass `--prefix /path/to/compatdata` explicitly. `Select Vortex prefix (pfx)` in the Manager is separate and always opens the chooser.

## Installation

1. Copy the `OVLS Installer` folder to any location, for example `~/Downloads/OVLS`.
2. Open a terminal in that folder, or run:
   ```bash
   bash install.sh
   ```
   or double-click `OVLS Installer.desktop`. If KDE marks the shortcut as untrusted, select “Trust and Launch”.
3. When prompted, choose **Install / Update**.
4. If several Vortex prefixes are found, choose the correct one from the list. On the command line, pass `--prefix /path/to/compatdata` instead.
5. Wait for the success message.

## First launch

After installation, launch Vortex from the Steam non-Steam shortcut `Vortex (OVLS)`, which runs `~/.local/share/ovls/bin/ovls-vortex`. The `ovls-vortex.desktop` entry exists in the applications menu and on the desktop but is **not** a supported launch path: in testing it did not start Vortex; the cause was not investigated. The OVLS Manager is available from the application menu.

The launcher script used by that Steam shortcut resolves the Proton tool for the prefix: the explicit Steam selection in `config/config.vdf → CompatToolMapping`, then the tool recorded in `compatdata/<appid>/config_info` when there is no mapping entry (only if that tool is installed). Only when neither source gives an installed Proton does it prefer DW-Proton or Proton-GE, then any other installed Proton. No specific version is required and you do not need to pass `--proton` manually.

## Update

1. Obtain a new `OVLS Installer` folder (rebuild the package or unpack a new version).
2. Copy it to any location.
3. Run `install.sh` and choose **Install / Update**.
4. The update installs code from the new package into the existing installation.

Alternatively, use the OVLS Manager from the application menu (Install / Update). It may check GitHub Releases for updates:
- If you decline the GitHub update, Manager can continue with a normal update from the already installed copy.
- If the GitHub update check is unavailable (for example, offline), Manager can use the normal update path from the already installed copy.
- If you confirm the GitHub update but download, SHA-256 verification, preparation, or installation fails, Manager reports the error; there is no automatic fallback to the normal update.

## Verify installation

Run:
```bash
bash install.sh verify
```

This checks the selected prefix, the installed copy and its version, desktop shortcuts, extension, Vortex uninstall key, NXM handler, and launcher integration for the selected prefix (Steam non-Steam shortcut and Steam Library artwork for a Steam prefix, or Heroic sideload shortcut for a Heroic prefix). `skipped` means there was no matching shortcut to change; `attention_required` means the shortcut/integration could not be applied. A running Steam or Heroic is handled before install/update starts: waiting too long cancels the whole operation. The command-line `bash install.sh verify` result is JSON and includes Steam library state in `installation.steam_library`; the graphical installer and OVLS Manager do not display a separate Steam library line.

## Uninstallation

1. Run `install.sh` and choose **Uninstall**.
   Or use the OVLS Manager from the application menu.
2. For a Steam prefix, Uninstall first waits up to five minutes for Steam to close; Steam is never killed or restarted. If Steam is still running after the timeout, uninstall is blocked before any component is removed. After Steam closes, OVLS restores only the four shortcut fields and four artwork files that OVLS changed from the original baseline: a field or artwork file changed by the user afterwards is kept and reported as a conflict. The Non-Steam shortcut itself is never created or deleted. If no baseline exists (legacy installation), OVLS uses the oldest surviving timestamped backup of that shortcut from before OVLS changed it for this uninstall only; if no such backup exists, it reports that the original Steam state is unknown and cannot be restored automatically. For a Heroic prefix, Uninstall waits up to five minutes for Heroic to close, then restores the OVLS-managed Heroic sideload Vortex entry from its baseline before removing OVLS components. Every item that could not be restored is listed in the result before its backup is removed.
3. Uninstall then removes only OVLS-owned files: the installed copy, shortcuts, the NXM handler and its state file, the saved prefix setting, OVLS logs with their rotated copies (`.1`, `.2`), the update cache, recognized OVLS temporary files (tagged `ovls-update-*` and `ovls-help-*`, shortcut/artwork atomic leftovers and diagnostic probes), `mimeapps.list.ovls-backup-*` copies, recognized registry backups, the Steam baseline and pending files, recognized timestamped backup directories under the default `backups/` root, and the OVLS Extension (`info.json`, `index.js`, `heroicDiscovery.js`, and the generated `host.json` and `heroic-discovery.json`) from the Vortex plugin directory. It also removes leftover data of the former JSON IPC channel (`OVLS_IPC_V2` in the Vortex folder) that older OVLS versions created; other files in that folder are kept. The OVLS entry is removed from both `mimeapps.list` files even when another application is the default NXM handler. Unknown files in `backups/`, unrelated temporary files such as `.ovls-stage-*` or `.libraryfolders-*.tmp`, and a custom `--backup-root` outside the default directory are not removed by Uninstall. The `backups/`, data and state directories are removed only when they are empty; directories with other files are kept. No manual cleanup is needed for the components listed above.
4. If the selected prefix contains Vortex but no OVLS Extension, uninstall is blocked and all OVLS components are kept.
5. The following are **not** removed or rolled back:
   - Vortex and its prefix, Proton, and `state.v2`
   - Games, mods, staging folders, and the Vortex setting `settings.mods.installPath`
   - User settings, other shortcuts, and other Steam profiles
   - The Vortex uninstall registration and Steam's `config/libraryfolders.vdf`

The two registry backups come from different paths and are not guaranteed for every install. A package install passes a timestamped backup root, so `installer.py` places the registry copy in `backups/<timestamp>/registry/` only when `registry.ensure_uninstall_key()` actually creates or corrects the Vortex uninstall key. A direct `ovls.py install` passes no backup root unless `--backup` is given: without `--backup`, a repair writes `system.reg.ovls-backup` next to `system.reg` in the prefix; with `--backup`, the copy goes to `<backup-root>/<timestamp>/registry/`. No registry backup is made when the registration is already correct or on a dry run. Both OVLS-owned copies are removed during uninstall; the Vortex uninstall key in `system.reg` is kept.

The NXM default is written to `$XDG_CONFIG_HOME/mimeapps.list` with `xdg-mime default` and directly to `$XDG_DATA_HOME/applications/mimeapps.list` (needed by sandboxed browsers such as Flatpak Chrome). Each file keeps at most one `mimeapps.list.ovls-backup-<UTC>` recovery copy when it changes, including the uninstall cleanup that removes OVLS's own entry. These copies are temporary recovery points: OVLS does not restore `mimeapps.list` from them automatically, and uninstall removes them after reporting any data that could not be restored. Restoring the previous handler uses the saved name from `nxm-previous-default`, checks that its `.desktop` file exists, and switches the config-file default with `xdg-mime`. If another handler is the default, uninstall still removes the OVLS entry from both files without touching other handlers. A third line in that state file records that the one-time portal check was considered; older one- and two-line files still work.

Install / Update also checks the Flatpak portal permission store once. It clears only the exact stale choice `desktop-used-apps` / `x-scheme-handler/nxm` / `com.google.Chrome` / `steam_http_loader`; every other handler is left alone. After clearing it, the portal may show an application chooser for the next NXM link — choose **OVLS NXM Handler**. This is best-effort: if Flatpak or D-Bus is unavailable or the command fails, the rest of the installation continues and no marker is written, so the check can be retried. Uninstall reports whether that one-time check was recorded, but never restores or removes a portal choice or any other application's entry.

## Diagnostics

- Run `bash install.sh verify` to check the installed copy state, extension, NXM, desktop shortcuts, Steam non-Steam shortcut and Steam artwork status. The command-line result is JSON (including copy `version`/`version_status` fields); it does not print the GUI status lines `OVLS version:` or `Proton:`. The graphical installer and OVLS Manager show those lines, with `Proton: Proton not detected` when no tool can be determined.
- Vortex log: `<prefix>/pfx/drive_c/users/<user>/AppData/Roaming/Vortex/vortex.log`. OVLS extension lines start with `OVLS9`.
- If Vortex shows double window controls, a white band, interface shift, or cursor-click offset, select DW-Proton or Proton-GE for the Vortex shortcut in Steam. For a direct `ovls.py launch` call, `--proton` can override the tool. They are recommendations, not requirements.

## Known limitations

- OVLS does not modify the official Vortex executable or settings during installation; it installs its own Extension into Vortex's plugin directory. The Extension can write `settings.mods.installPath[gameId]` only when the user accepts its `Move staging folder` notification. OVLS cannot guarantee compatibility with future versions of Vortex internals.
- Mod deployment requires the staging folder to be on the same filesystem volume as the game; matching Wine drive letters (`Z:`) are not sufficient. OVLS can offer a staging target from `host.json` v2 for additional Steam libraries, but the automatic move on a physical SD card still needs verification on SteamOS.
- SteamOS Game Mode is only partially verified: with Vortex already open, NXM links reach Vortex, mods download, and text input in Vortex fields works. Closed-Vortex delivery and window visibility are not guaranteed. See [Known limitations](https://github.com/Dimonchik-UA/Vortex-Linux-Support/blob/main/docs/user/limitations.md).

## Input limitations in SteamOS Desktop Mode (KDE Plasma)

In SteamOS Desktop Mode (KDE Plasma), the following input limitations have been observed:

| Category | Observation |
|----------|-------------|
| **Window rendering / mouse** | On Proton 11.0, Hotfix, Experimental: double window controls, white band, interface shift, cursor-click offset. Not observed on Proton-GE Latest / DW-Proton Latest. |
| **Keyboard focus & text input** | Does not work correctly in any Vortex text input field. Not limited to search/profile rename. No workaround in OVLS. |
| **Touch input** | Does not work correctly in any Vortex text input field. Not limited to search/profile rename. No workaround in OVLS. |
| **Controller** | R2/L2 work via SteamOS input handling. Other controller interactions not fully tested. |

OVLS launches Vortex using standard `proton run vortex.exe` and does not implement custom input handling. The root cause (suspected Wine/Proton–Electron interaction) has not been proven. No fix is promised via Proton updates, Steam launch parameters, or OVLS updates.

## License

OVLS source code is licensed under the MIT License. Copyright (c) 2026 Dimonchik-UA. The full license text is in the `LICENSE` file at the root of the repository.

The MIT License covers the OVLS source code in this repository only. Vortex is a separate project by Nexus Mods and is distributed under its own terms — it is not part of this repository and is not licensed under the MIT License. Any third-party components, if present, remain under their own licenses.

Repository: https://github.com/Dimonchik-UA/Vortex-Linux-Support
