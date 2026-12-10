# Changelog

This file records user-facing changes to OVLS. The newest version is listed first.

## 1.0.3

**Status:** released 2026-12-10 as `v1.0.3`.

Fixes reading of Vortex `state.v2` when the active WAL overlaps the MANIFEST last sequence, and speeds up state reading so OVLS Manager folder actions respond promptly.

### Fixed

- OVLS Manager no longer fails with `non-contiguous WAL sequence` when opening game, mods staging, or downloads folders for prefixes whose active WAL starts at or below the MANIFEST `last_sequence`; subsequent WAL batches are still required to be contiguous.
- `state.v2` reading is now several times faster on large databases through a table-driven CRC32C and slice-based Snappy copy decoding, with identical results.

## 1.0.2

**Status:** released 2026-12-10 as `v1.0.2`.

Renames the Vortex Extension, updates GitHub repository links after the repository rename, and fixes OVLS Manager game-name resolution for current bundled Vortex plugins.

### Changed

- The Vortex Extension is now installed as `ovls-linux-support` and displayed in Vortex as `OVLS - Linux Support`. Existing installations under the legacy `ovls-json-ipc-v2` directory are migrated on install/update; uninstall removes OVLS-managed files from either directory and keeps your own files.
- Documentation now shows the same emojis as the graphical Installer and Manager menus.

### Fixed

- Repository links and GitHub Releases update checks now use the current repository name `OVLS-Vortex-Linux-SteamOS-Support` in the README, installer package, desktop shortcut, documentation and updater.
- OVLS Manager now resolves game names from bundled Vortex game plugins that assign the game id through a `*GameId(...)` call, so supported games such as Fallout: New Vegas are shown by name instead of "Untitled game".

## 1.0.0

**Status:** released 2026-12-09 as `v1.0.0`.

Adds Bottles as a fourth supported launcher alongside Steam, Heroic and Lutris, extends Steam discovery to Flatpak Steam installations, and adds standalone Epic Games Launcher and Minigalaxy discovery for Steam-managed Vortex prefixes.

### Added

- Bottles support: OVLS detects native and Flatpak Bottles installations (classic bottles and UMU games), discovers Vortex prefixes, and launches Vortex through the Bottles entry that owns the prefix.
- Bottles entry integration: OVLS updates only its own fields of the existing Bottles entry (visible name `Vortex (OVLS)` and cover; for classic bottles also the managed pre-launch hook and the `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` environment variable) and restores them on uninstall when you did not change them. UMU games get neither the hook nor the environment variable. Install / Update and Uninstall wait up to five minutes for Bottles to close.
- Bottles Auto Discovery: supported games installed through Bottles — including Epic, GOG and Steam games inside a bottle — are offered to Vortex's native discovery, refreshed by the classic-bottle pre-launch hook and by a watcher while Vortex runs.
- NXM links for Bottles prefixes are handed to a running Vortex or start it through the Bottles entry.
- Steam Flatpak: prefix and Proton discovery now scan the Flatpak Steam root alongside Native Steam roots.
- Standalone Epic Games Launcher discovery (native/Flatpak EGLv2 and legacy Epic manifests in a Steam prefix) and Minigalaxy discovery (native/Flatpak GOG games) for Steam-managed Vortex prefixes, with managed sync of OVLS-owned discovery records. These sources are skipped for Heroic, Lutris and Bottles prefixes.
- New discovery refresh commands: `refresh-bottles-discovery`, `refresh-epic-discovery` and `refresh-minigalaxy-discovery`.
- Classic Bottles prefixes, which keep `drive_c` at the bottle root instead of under `pfx/`, are detected and validated alongside Proton-layout prefixes.

### Changed

- Switching the Vortex prefix in OVLS Manager (**Select Vortex prefix (pfx)**) now confirms the switch and reinstalls OVLS into the new prefix, restoring the previous prefix installation when the new installation fails. Previously it only changed the selected prefix.
- Bottles prefixes use per-library `VortexMods` staging targets, matching the existing Heroic/Lutris handling, instead of home-anchored staging volumes.
- Verify now reports Bottles entry/artwork/pre-launch-hook/environment status for Bottles prefixes and refreshes standalone Epic/Minigalaxy managed discovery data for Steam prefixes.

### Fixed

- Prefix validation messages and handling now cover the classic Bottles layout (`drive_c` at the bottle root) in addition to the Proton `pfx/` layout.

## 0.9.0

**Status:** released 2026-12-07 as `v0.9.0`.

Adds Lutris support alongside Steam and Heroic, and makes prefix integration more consistent across the three launchers.

### Added

- Lutris support: OVLS detects native and Flatpak Lutris installations, discovers Vortex prefixes, and launches Vortex with the Wine/Proton runner configured in Lutris.
- Lutris entry integration: OVLS updates only its own fields of the existing Vortex entry (executable when missing or a setup stub, visible name, icon, banner, cover and their database flags, pre-launch hook) and restores them on uninstall when you did not change them.
- Lutris Auto Discovery: supported GOG and Epic games installed through Lutris are offered to Vortex's native discovery, with a pre-launch hook that keeps discovery fresh while Vortex runs.
- NXM links for Lutris prefixes are handed to a running Vortex or start it through the Lutris runner.

### Changed

- Steam, Heroic and Lutris integrations are independent: each Vortex prefix uses its own launch path and runner resolution.
- OVLS waits for Steam, Heroic or Lutris to close before changing that launcher's files, and uninstall is blocked while the launcher is still running.
- The documentation now describes the launcher entry used to start Vortex for each prefix type instead of the Steam shortcut for all of them.

### Fixed

- Steam library configuration is now written through the stable `Z:` drive and repaired when every path points at a Wine drive that no longer exists, so Steam games are no longer lost from Vortex.
- Vortex launched through Lutris receives the executable as a Windows path, matching Lutris and keeping the game drive mapping correct.
- Epic games whose Lutris entry points at the store launcher prefix are resolved from their Epic manifests.
- A store game sharing a Wine prefix with its store launcher is no longer dropped from discovery.
- Verify no longer reports a problem for Heroic or Lutris prefixes that have no Steam inside the prefix.
- Repeated Lutris integration no longer overwrites names, icons or artwork you changed.
- Uninstall keeps baselines that are still needed for other Vortex prefixes.

## 0.8.0

**Status:** released 2026-12-06 as `v0.8.0`.

Improves Heroic game discovery for Epic and GOG libraries and makes uninstall cleanup more thorough for OVLS-managed discovery data.

### Added

- Better support for discovering Heroic Epic and GOG games in Vortex when those games are available through Heroic and supported by Vortex game extensions.

### Changed

- Heroic discovery refresh during install, verify, launch, and while Vortex is running now keeps Epic and GOG discovery data up to date alongside the existing discovery flow.

### Fixed

- Uninstall now removes only OVLS-owned discovery data created for Heroic Epic and GOG support, leaves your own files and settings intact, and also cleans up recognized OVLS-owned backup files created for Heroic integration where applicable.

## 0.7.5

**Status:** released 2026-12-04 as `v0.7.5`.

Adds Heroic discovery snapshot refresh and makes Heroic auto-discovery matching more reliable.

### Added

- Heroic discovery snapshot refresh for the Heroic Vortex integration: OVLS manages only the `beforeLaunchScriptPath` field of the existing Heroic Vortex sideload entry, installs a managed refresher script, and runs a single-instance watcher while Vortex is running for that prefix. The watcher refreshes only the managed `heroic-discovery.json` snapshot and exits after Vortex closes.

### Changed

- The Vortex Extension now checks the Heroic discovery snapshot by fingerprint (`mtimeMs+size`) on startup and periodically, and re-applies safe discovery results when the snapshot changes.
- Heroic game discovery matching now falls back by store ID from saved game details (`details.epicAppId/gogAppId`) and then by exact normalized game name when store-ID matching finds no candidate. Ambiguous name matches are skipped.
- Install and verify operations (`bash install.sh install` / `bash install.sh verify`, or `python3 ovls.py package install|verify`) refresh the Heroic discovery snapshot on a best-effort basis for Heroic prefixes.

### Fixed

- The Heroic refresher hook is fail-safe and does not block Heroic launch when snapshot refresh fails.
- Uninstall cleanup now removes OVLS watcher log/lock files and managed Heroic artwork copies left in the Heroic config directory.

## 0.7.0

**Status:** released 2026-12-03 as `v0.7.0`.

Adds Heroic Games Launcher support for detection, prefixes, NXM delivery, and Heroic/Steam-separated install and uninstall flows.

### Added

- Read-only discovery of Heroic Games Launcher: OVLS detects Heroic (native and Flatpak), reads installed games (GOG, Epic/Legendary, Amazon/Nile, sideload), Wine prefixes and configured runners, and reports Heroic status in diagnostics.
- Heroic Vortex prefixes are discovered from Heroic configuration and can be selected in the existing prefix chooser; for Heroic prefixes OVLS uses the runner configured in Heroic.
- User documentation section for using Vortex with Heroic games (manual game addition via `Z:\...`, staging).
- Heroic Auto Discovery: OVLS builds a read-only discovery snapshot (`heroic-discovery.json`) from Heroic GOG and Epic/Legendary games and the Vortex Extension applies it through the Vortex API with exact store-ID matching. Games are skipped when the Vortex game extension does not provide a usable `requiredFiles` list, when the install path is missing, or when the path was set manually.
- The Extension reports a notification (`ovls-heroic-conflict`) when a Native and a Flatpak Heroic installation point the same game at different install paths, and retries discovery in a bounded interval while the known-games list is still incomplete.
- Vortex can be launched for a Heroic prefix with the runner configured in Heroic, without a dependency on Steam discovery, Steam compatdata or Steam Proton selection.
- NXM links for a Heroic prefix are delivered through a file handoff in the Vortex user data when Vortex is already running, so the link is not lost when a second Vortex instance cannot attach to the running one. With Vortex closed, the link is delivered through the Heroic protocol handler.
- The existing Heroic sideload entry for Vortex is updated during install and update: the executable is pointed at the installed `Vortex.exe` of the matching prefix, the title is set to `Vortex (OVLS)`, and the OVLS artwork is installed. OVLS does not create a second Heroic entry.
- Uninstall restores the previous Heroic sideload entry from an immutable baseline. Changes made to the entry after the OVLS integration are kept as user data.

### Changed

- Install, update and uninstall are separated by prefix type. For a Heroic prefix, OVLS waits for Heroic to close (up to five minutes) and does not touch the Steam shortcut or Steam artwork; for a Steam prefix the existing Steam behaviour is unchanged. The installer and Manager now show the Proton tool for a Steam prefix and the Heroic runner for a Heroic prefix, and prefix labels name their source.
- Uninstall only removes OVLS components after the launcher integration was restored successfully. If the launcher is still running, its state cannot be determined, or the restore fails, the uninstall is stopped and the components, baseline and configuration are kept.
- The `libraryfolders.vdf` of a prefix is repaired when all of its paths point to Wine drive letters that do not exist in that prefix. A valid file is left untouched.
- The Vortex detection used for the Heroic NXM handoff now matches a process to a prefix by its process environment (`STEAM_COMPAT_DATA_PATH` or `WINEPREFIX`) instead of by the presence of `Vortex.exe` in a command line. When the process data cannot be read, OVLS falls back to the protocol handler instead of assuming that Vortex is running.
- The GOG game title lookup accepts `app_name` as a fallback for `appName`. When both fields are present and valid, `appName` is used. Game identifiers, the discovery snapshot and Auto Discovery are unchanged.

### Fixed

- The pending NXM handoff file is now also removed from Heroic prefixes that are not in the default directories. Only the exact `ovls-pending-nxm.json` file of a Vortex user data directory is deleted; other Vortex files are not touched.

## 0.6.1

**Status:** released 2026-11-30 as `v0.6.1`.

Updates the OVLS Manager and Vortex launcher icons.

### Added

- Added OVLS Manager icon.

### Changed

- Updated Vortex launcher icon.

## 0.6.0

**Status:** released 2026-11-30 as `v0.6.0`.

Integrates OVLS into an existing Steam non-Steam shortcut with Steam Library artwork and a safe restore flow.

### Added

- The installer now ships the Steam Library artwork set (grid, header, hero and the shortcut icon) as PNG assets under `ovls/assets/steam-artwork/` in the installed copy. Install and update place these files into the Steam user's `config/grid/` under the selected shortcut's appid; other games and Steam users are not touched.
- Install and update now integrate OVLS into the existing Steam non-Steam shortcut for the selected Vortex prefix. The shortcut keeps its appid and Proton prefix, gets the name `Vortex (OVLS)`, the OVLS launcher and icon, and `StartDir` pointing at the installed OVLS copy.
- Steam shortcut and Steam artwork status lines in `Verify` and in the install summary. `skipped` means no matching shortcut; `attention_required` means the shortcut or artwork could not be integrated.
- `Verify` now shows the Proton compatibility tool selected for the chosen prefix in the graphical installer and Manager; the command-line `bash install.sh verify` still prints JSON without a `Proton:` line.
- An immutable Steam baseline (`~/.local/share/ovls/backups/steam-baseline.json`) with the original four shortcut fields and four artwork files, and a separate pending-restore file (`steam-pending.json`) with the reason and elements when a restore could not be completed.
- Uninstall restores only OVLS's own Steam shortcut fields and artwork, reports every unrestored element and reason, and removes recognized OVLS-owned backups, logs, cache, temporary files and other artifacts; unknown backup/temp files and a custom `--backup-root` outside the default directory are kept.

### Changed

- The chosen shortcut appid is stored in `config.json`, so repeated updates keep finding the same shortcut after its executable path has changed.
- Install / Update waits up to five minutes for Steam to close. If it is still open at the timeout, the whole operation is cancelled before any component changes; Steam is never killed or restarted. If a previous restore is pending, OVLS retries it first, leaves shortcut and artwork untouched when the retry fails, and continues with the other components.
- Uninstall waits for Steam to close with no time limit and never kills or restarts it. Fields changed after OVLS and artwork whose hash differs from the installed OVLS version are kept as user data. A legacy shortcut without a baseline is restored from the oldest suitable surviving timestamped backup, used only for that uninstall; if none exists, it is reported as unknown and is not restored from current values. No new permanent baseline is created, and the Non-Steam shortcut itself is never created or deleted. Vortex, its prefix, mods, staging and `settings.mods.installPath` are not touched. Superseded later: uninstall now also waits up to five minutes for Steam to close and is blocked on timeout.
- Install / Update now shows an information dialog when Steam is running before the wait begins; the five-minute timeout and cancellation behaviour are unchanged.
- Uninstall removes the OVLS entry from both `mimeapps.list` files even when another application is the default NXM handler; other handlers are preserved.
- Uninstall removes the OVLS data and state directories when they are empty after cleanup; directories containing other files are kept.
- Steam shortcut changes preserve all other VDF fields and other Steam users and keep a timestamped backup.
- User documentation now describes SteamOS Game Mode as partially verified for NXM: links reach Vortex, mods download and text input works with Vortex already open; closed-Vortex delivery and window visibility are not guaranteed. See [Known limitations](docs/user/limitations.md).

## 0.5.0

**Status:** released 2026-11-28 as `v0.5.0`.

Adds a Manager menu for browsing Vortex paths and game folders using a read-only Vortex state reader.

### Added

- A four-level OVLS Manager menu: `Paths & Folders`, `Games & Mods folders`, a list of discovered Vortex games, and per-game folder actions. Game names come from reliable Vortex data; technical game IDs are not shown.
- A read-only `state.v2` reader. Manager uses it to show actual Vortex Downloads, game and staging folder locations without starting or modifying Vortex.
- A `Help` action in the installer, section subtitles in Manager submenus, and the installed `OVLS version` line in `Verify`.

### Changed

- `Mod Downloads Folder` opens the actual Vortex Downloads path. When no custom path is configured, it uses the standard Vortex `<userData>/downloads` path; invalid paths are reported instead of being replaced by a guess.
- `Open mods staging folder` uses the explicit Vortex setting when present. Without it, OVLS checks the standard `<userData>/<gameId>/mods` folder and its instance marker before opening the folder.
- Dialog titles are unified under `OVLS`; installer and Manager menus and `Verify` output are formatted consistently.
- User documentation is updated for the new menus, diagnostics and log paths.

### Fixed

- `Verify` now lists the prefix, OVLS version, code copy, shortcuts, Extension, Vortex uninstall key and NXM handler. The Steam library line remains available in Manager only; the installer does not claim to check it. Superseded later: Steam library state is included in the verify JSON data (`installation.steam_library`) and is not shown as a separate GUI line in either the installer or the Manager.

## 0.4.0

**Status:** released 2026-11-27 as `v0.4.0`.

Removes the experimental JSON IPC channel and stops uncontrolled log/backup growth. User-facing flows are unchanged.

### Fixed

- Launch and NXM logs are now rotated while Vortex runs. Previously rotation was declared but never happened, so the files could grow without limit. Each log keeps at most two rotated copies (1 MB each).
- The `/tmp` fallback for launch and NXM logs is removed. If the log directory cannot be written, Vortex starts without a log and a message is printed.
- Uninstall removes `ovls.log.1`, `ovls.log.2`, `launch.log`, `launch.log.1`, `launch.log.2`, `nxm.log`, `nxm.log.1` and `nxm.log.2` in addition to `ovls.log`; stale `.3` copies and other suffixes are kept.
- `mimeapps.list.ovls-backup-*` is written only when the file changes, and older copies are removed after a successful update. Identical copies are no longer created.
- The standalone `system.reg.ovls-backup` in the prefix is a single file that is overwritten on each repair, instead of a new file per run.
- `install --backup` uses the same timestamp format as snapshots, so its directories are removed by the retention limit.
- Prefix diagnostics use the same Windows profile resolver as Extension install/verify/uninstall instead of assuming `steamuser`; when several profiles contain Vortex, no profile is guessed (`has_vortex: false`).
- Package path protection validates every parent component of the lexical path under the install root, so a symlinked parent pointing to a different directory is rejected.
- Uninstall removes the OVLS icon only when the ownership marker is present. A foreign `ovls.png` without a valid marker is left untouched.

### Removed

- The experimental JSON IPC channel between the external component and the Vortex Extension, with its `ovls.py ipc ping|get-state|status` commands and the `ping`, `get-state` and `ipc-status` aliases. No user scenario depended on it; the Extension is kept for the staging fix.
- Unused imports (`subprocess` and `time` in `ovls.py`, `os` in `manager.py`).

### Changed

- Install, update and uninstall remove leftover data of the former IPC channel (`OVLS_IPC_V2` in the Vortex folder of the prefix). Other files in that folder are kept.
- Update removes the directories left empty after files are removed from the package.
- The duplicated `_zenity` and `_shortcut_notes` helpers in Manager are delegates to the single implementation in Setup UI.

## 0.3.0

Extends Vortex prefix discovery to all registered Steam libraries and prepares staging for games installed outside the home filesystem.

### Added

- Discovery of Vortex prefixes in every registered Steam library, not only the main Steam root. Libraries that are no longer registered are removed from the volume map. Temporarily unavailable libraries that remain registered reuse their saved volume mapping.
- Storage-type labels in the prefix list: `Internal storage`, `SD card`, and `Storage type unknown`. The label is derived from filesystem and device attributes, not from the directory name.
- `host.json` v2 with a volume map built from real filesystem mount points reported by `findmnt`. Games on different filesystems receive separate `modsRoot` values, and the Extension picks the most specific matching volume for staging.
- A safety guard in Uninstall: if the selected prefix contains Vortex but no OVLS Extension, the operation is blocked and the installed copy, shortcuts, NXM handler and settings are kept.
- Diagnostic states for stale, partially damaged and unrepairable `host.json` maps instead of silently reporting a healthy installation.

### Changed

- Manager uses the same validated prefix search for Install / Update and Uninstall; found prefixes are shown with their detected Proton version and storage type.
- `Change prefix` remains a manual directory chooser. It does not install or move the Extension automatically. Superseded later: the confirmed prefix switch now reinstalls OVLS into the new prefix.
- Proton launch selection now resolves the tool recorded in the prefix's `config_info` when Steam has no `CompatToolMapping` entry, and uses it only if installed. The recommended-tool fallback (DW-Proton / Proton-GE, then any installed Proton) applies only when neither source yields an installed tool.
- Documentation now lists both DW-Proton Latest and Proton-GE Latest as recommended for OVLS (both worked normally with Vortex in our tests). Compatibility recommendations are stated separately from the automatic selection order, with no preference between the two. Test observations are attributed to SteamOS Desktop Mode (KDE Plasma).
- Staging is matched against real filesystem volumes rather than Wine drive letters, so games in additional Steam libraries can get a staging target on the game's own volume.
- `host.json` v1 stays compatible: without `volumes`, the previous behavior is unchanged and existing v1 bytes are preserved. A library that is unmounted but still registered reuses its saved volume; removing a registration is reported as a real change.

### Fixed

- A leftover mount directory from an SD card no longer produces a false staging drift; the most specific saved anchor is reused.
- A stale `host.json` without the `z:` mapping is reported as stale instead of being treated as unchanged or silently overwritten.
- Partially damaged `volumes` entries no longer discard the valid ones and are counted as map issues; an unrepairable v2 map is never silently downgraded to v1.
- A fully valid v2 map is preserved byte-for-byte when the Steam root is temporarily unavailable.
- Prefix labels now show the Proton tool actually used for the prefix: the explicit Steam selection, or the installed tool from the prefix's `config_info` when there is no mapping entry. A truly unknown tool is labelled `Proton not detected` in English instead of the old Russian placeholder; no hard-coded appid-to-Proton mapping was added.

**Not yet verified:** the full staging scenario on a physical SD card in a live Vortex session (Fix appears, staging moves to the SD volume, mod deploys). The implementation is ready; generation, reading, preservation and long-anchor selection were checked in tests and on a synthetic loop volume, but a real SD card still needs verification on SteamOS.

## 0.2.2

Corrects a misleading error message when re-checking for updates after a successful installation.

### Fixed

- False "no internet" error. Manager no longer reports a connection error when the installed version is already up to date; it now correctly states that OVLS is already up to date.

## 0.2.1

Corrects problems in the update mechanism discovered after the 0.2.0 release.

### Fixed

- Cache invalidation after successful update. Manager no longer offers an update that has already been installed.
- Strict staged-version validation. Reject packages without a readable staged version instead of falling back to the running process version.
- Post-install manifest verification with rollback when verification fails.
- Prevent background update checks from restoring stale update cache after a successful installation.

## 0.2.0

OVLS finds real Vortex installations in Steam prefixes, keeps manual prefix selection in `Change prefix`, and no longer forces a Proton version.

### Added

- Discovery of Vortex prefixes under `<Steam root>/steamapps/compatdata/`. Any appid is checked; a prefix is accepted only when it contains both `pfx/drive_c/users/` and `pfx/drive_c/Program Files/Vortex/Vortex.exe`. Install uses this scan automatically.
- A clear explanation when no Vortex is found, including how to install it as a non-Steam game or pass `--prefix`.

### Changed

- **Install / Update** finds Vortex automatically: one match is used without a dialog, several matches are shown as a list to choose from, and no match offers a directory chooser with validation of the picked folder.
- **Change prefix** in the Manager remains a separate manual action: it always opens the directory chooser, never substitutes an automatically found prefix, and leaves the configuration unchanged when cancelled.
- Prefix validation requires both `pfx/drive_c/users/` and `Vortex.exe`. Diagnostics no longer infer a Vortex installation from a game appid; that field is filled only from an explicitly supplied prefix.
- Proton selection honours the compatibility tool selected in Steam for the Vortex prefix (`config.vdf` `CompatToolMapping`). Without a Steam selection, OVLS prefers DW-Proton or Proton-GE (case-insensitive name starting with `GE-Proton` or containing `Proton-GE`), then any installed Proton. No version is mandatory: install and launch are never blocked or cancelled over Proton, `--proton` still overrides the choice.
- Graphical interface and error messages are in English.

### Fixed

- Prefix-detection documentation matches the Install auto-search and separate manual `Change prefix` rules.
- Prefix validation messages in the graphical interface name both required locations instead of only the prefix directory.

## 0.1.0

Initial OVLS version: an independent Linux support layer for the official Windows Vortex on SteamOS/Linux.

### Added

- Runs the official Vortex through Proton without modifying Vortex files or settings.
- Hybrid architecture: an external Linux component for SteamOS, Proton, prefix, filesystem, and NXM tasks, plus a small Vortex Extension for operations that require Vortex context, connected through file-based JSON IPC.
- Desktop integration: a `Vortex` shortcut on the desktop and in the applications menu, an `OVLS Manager` shortcut in the applications menu, and an `nxm://` handler so “Download with Vortex” links open in the official Vortex.
- Launcher with automatic Proton selection: Proton-GE Latest when available, then Proton 11.0 and other installed Proton versions.
- OVLS Manager with Install / Update, Verify, Uninstall, and Change prefix actions, result and error messages, and a guard that requires Vortex in the currently configured prefix to be closed before changing the prefix (the label later became Select Vortex prefix (pfx)).
- Support for the normal Vortex mod workflow, including installing mods and deploying them with Symlink Deployment when staging is on the same Wine disk as the game.
- Automatic staging-folder setup for games that require staging on the same Wine disk, plus fixes for Vortex game detection and the missing uninstall-key warning in the prefix.
- Standalone `OVLS Installer` package with a graphical installer (`install.sh` / `OVLS Installer.desktop`) and `install`, `update`, `verify`, and `uninstall` command-line operations, with backups on update and manifest-based integrity checks.
- User documentation for installation, usage, NXM, staging, diagnostics, and the supported environment matrix.
