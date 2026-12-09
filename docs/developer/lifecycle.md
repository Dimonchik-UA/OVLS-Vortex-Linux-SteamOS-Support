# Lifecycle

This document describes the lifecycle of OVLS: installation, operation, update, and removal.

## Installation

OVLS is distributed as a standalone installer folder (`OVLS Installer`). The package contains:

- `install.sh` — entry point script
- `OVLS Installer.desktop` — desktop shortcut
- `OVLS - GitHub Repository.desktop` — shortcut to the project repository
- `README.md` — installer documentation
- `ovls/` — Python code and Vortex Extension files

### Installation Steps

1. Copy the `OVLS Installer` folder to any location
2. Close Vortex before installing
3. Double-click `OVLS Installer.desktop` (or run `bash install.sh` for the graphical menu), or run `bash install.sh install --prefix <prefix>` on the command line
4. Wait for completion

The installer copies OVLS code to `~/.local/share/ovls/` (autonomous copy), installs the Extension into the Proton prefix plugin directory, registers the NXM handler, creates desktop shortcuts and integrates the launcher entry that owns the selected prefix (Steam shortcut/artwork, Heroic sideload entry, Lutris entry with its pre-launch hook, or Bottles entry with its managed fields):

- `ovls-vortex.desktop` — applications menu **and** desktop, Name: `Vortex`, Comment: `Official Vortex on Linux`, Categories: `Game;`
- `ovls-manager.desktop` — applications menu, Name: `OVLS Manager`, Comment: `OVLS Manager (Official Vortex Linux Support)`, Categories: `Utility;`
- `ovls-nxm.desktop` — hidden protocol-handler entry (`NoDisplay=true`), not shown as a regular application, Name: `OVLS NXM Handler`, Categories: `Game;`


## Runtime Operation

When launched, OVLS:

1. Detects the Proton prefix (explicit argument, remembered prefix, or auto-detection)
2. Resolves the prefix Proton tool from Steam's `CompatToolMapping` first, then from the installed tool recorded in `compatdata/<appid>/config_info`; prefers DW-Proton / Proton-GE and then any Proton only if neither source gives an installed tool (no version is required. Proton-GE and DW-Proton Latest showed no window issues in testing; Proton 11.0, Hotfix, Experimental did), and launches the official Windows `Vortex.exe` through it. For a Heroic, Lutris or Bottles prefix the runner configured in that launcher is used instead of a Steam Proton tool (for Bottles, the Bottles entry that owns the prefix)
3. The Extension loads inside Vortex and periodically checks for the deployment-failure case
4. The Extension acts only through the Vortex API; there is no IPC channel to the external component

## Update

To update OVLS:

1. Obtain a new `OVLS Installer` folder
2. Run `bash install.sh` and choose **🔄 Install / Update**
3. The update installs code from the new package into the existing installation

Update is transactional: new files are staged first, previous files are backed up, and the previous state is restored on failure. Files removed from the package are deleted together with the directories they leave empty. Leftover data of the former JSON IPC channel is removed during install and update, once the new Extension is in place. Discovery snapshots and managed discovery data are refreshed for the selected prefix kind — Heroic, Lutris and Bottles snapshots, plus standalone Epic/Minigalaxy managed data for Steam prefixes.

## Removal

Run `bash install.sh uninstall` or use OVLS Manager (🗑️ Uninstall). Uninstall:

- For a Steam prefix, waits up to five minutes for Steam to close (never kills or restarts it), then restores only the four shortcut fields and four artwork files that OVLS changed from the immutable baseline (all-or-nothing for the shortcut fields: one conflict leaves all four untouched); for a Heroic, Lutris or Bottles prefix it waits for that launcher instead and restores only the OVLS-managed fields of the Heroic sideload entry, Lutris entry or Bottles entry (visible name and cover, and for classic bottles the pre-launch hook and environment variable). If Steam is still running after the timeout, uninstall is blocked before components are removed. Fields changed after OVLS and artwork with a different hash are kept and listed in the result. Without a baseline, the oldest suitable timestamped backup is used as a temporary baseline for this uninstall; no permanent baseline is created. If no such backup exists, the original state is reported as unknown and no automatic restore is attempted; the Non-Steam shortcut is never created or deleted.
- Removes OVLS-owned files (installed copy, saved prefix config, shortcuts, NXM handler, OVLS logs with their managed `.1`/`.2` copies, update cache, recognized OVLS temporary files, `mimeapps.list.ovls-backup-*`, recognized registry backups, Steam/Heroic/Lutris/Bottles baseline and pending files that are no longer needed, owned Bottles/Epic/Minigalaxy discovery watcher files, and recognized timestamped backup directories under the default `backups/` root) after reporting any element that could not be restored; unknown files in `backups/`, unrelated temporary files such as `.ovls-stage-*` or `.libraryfolders-*.tmp`, and a custom `--backup-root` outside the default directory are kept
- Removes Extension from the prefix plugin directory (all OVLS-owned files: `info.json`, `index.js`, `heroicDiscovery.js`, `lutrisDiscovery.js`, `bottlesDiscovery.js`, and the generated `host.json`, `heroic-discovery.json`, `lutris-discovery.json` and `bottles-discovery.json`), and removes standalone Epic/Minigalaxy managed discovery records created for a Steam prefix
- Removes leftover data of the former JSON IPC channel (`OVLS_IPC_V2` in the Vortex folder), keeping any other files there
- Does **not** remove or roll back: Vortex, prefix, Proton, `state.v2`, games, mods, staging folders, `settings.mods.installPath`, user settings, other shortcuts or Steam profiles, the Vortex uninstall registration, or Steam's `config/libraryfolders.vdf`

The NXM default is written both with `xdg-mime default` (`$XDG_CONFIG_HOME/mimeapps.list`) and directly into `$XDG_DATA_HOME/applications/mimeapps.list`. Each changed file keeps at most one `mimeapps.list.ovls-backup-<UTC>` recovery copy, including when uninstall removes OVLS's own entry. These copies are temporary recovery points: OVLS does not restore `mimeapps.list` from them automatically and removes them during uninstall after reporting any unrestored data. Restoring the previous handler uses the saved name from `nxm-previous-default`, checks that its `.desktop` file exists, and switches the config-file default with `xdg-mime`; for the data-directory file the saved value is written back directly.

After uninstall, OVLS Manager closes (its installed copy is removed). Reinstall with `bash install.sh install`.

## Extension Lifecycle

The Extension is loaded by Vortex on each launch and re-initialized if the renderer restarts. It performs staging checks and the staging-folder fix exclusively through the Vortex API. There is no IPC session, `sessionId`, ACK or IPC directory; the former Stage 9 IPC lifecycle was removed together with the IPC channel.

## Version Compatibility

OVLS does not guarantee compatibility with future versions of Vortex. Changes to Vortex internals, extension API, or file layout may break OVLS. Users should check compatibility after Vortex updates.
