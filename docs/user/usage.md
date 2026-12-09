# Using OVLS

This page covers day-to-day use of OVLS after installation: launching Vortex, using the OVLS Manager, and managing your prefix.

## Launching Vortex

Launch Vortex from the entry of the launcher that owns the selected Vortex prefix:

- **Steam prefix:** the existing Steam non-Steam shortcut. Install / Update renames it to `Vortex (OVLS)` and points it at `~/.local/share/ovls/bin/ovls-vortex`.
- **Heroic prefix:** the Heroic sideload entry for Vortex. OVLS updates that entry; no Steam shortcut is used.
- **Lutris prefix:** the Lutris entry for Vortex. OVLS updates that entry and its pre-launch hook; no Steam shortcut is used.
- **Bottles prefix:** the Bottles entry for Vortex (`Vortex (OVLS)`). OVLS updates that entry; no Steam shortcut is used.

OVLS also installs `ovls-vortex.desktop` in the applications menu and on the desktop (Name: `Vortex`, Comment: `Official Vortex on Linux`, Categories: `Game;`), but that desktop entry is **not** a supported way to launch Vortex.

When you launch Vortex through the OVLS launcher (the Steam shortcut for a Steam prefix):

1. OVLS detects your Proton prefix (see below).
2. It launches the official Windows `Vortex.exe` through the Proton tool resolved for the Vortex prefix: the explicit Steam selection in `config/config.vdf → CompatToolMapping` first, then — when there is no entry for that appid — the tool recorded in `compatdata/<appid>/config_info`. A tool found there is used only if it is installed (its directory contains `proton`); OVLS only reads these Steam files. Only if neither source yields an installed Proton does it prefer a recommended tool (DW-Proton or Proton-GE), then any other installed Proton. No specific Proton version is required. There is no separate DW-Proton branch: it is one of the recommended names used only in this last fallback. For a Heroic, Lutris or Bottles prefix the runner configured in that launcher — for Bottles, the Bottles entry that owns the prefix — is used instead of a Steam Proton tool.
3. The Vortex Extension loads inside Vortex. It checks the staging folder and can offer a `Move staging folder` notification. Only if you accept that action does it create the target folder and tag and dispatch Vortex's internal `SET_MOD_INSTALL_PATH` to write `settings.mods.installPath[gameId]`; there is no IPC channel or connection back to OVLS.

You do not need to pass `--proton` manually: OVLS uses the Proton selected in Steam for this prefix, or the installed tool recorded in the prefix when Steam has no selection. The `--proton` option is available only for direct `ovls.py launch` and `ovls.py nxm` calls; the Steam shortcut, Manager and `install.sh` do not accept it. DW-Proton Latest and Proton-GE Latest are the compatibility recommendations — both worked normally with Vortex in our tests — and the automatic choice uses them only when no installed tool can be resolved from Steam. Proton 11.0, Proton Hotfix, and Proton Experimental show double window controls, a white band, interface shift, and cursor-click offset in testing, but OVLS will still launch with them.

## Opening OVLS Manager

OVLS Manager is a graphical tool (using kdialog or zenity) for managing OVLS. You can open it from:

- The applications menu (look for **OVLS Manager**, in the `Utility;` category; Comment: `OVLS Manager (Official Vortex Linux Support)`)

Running `bash install.sh` from the `OVLS Installer` folder without arguments opens the standalone **OVLS Installer** menu, not OVLS Manager. The two graphical tools are separate; see [Installation](installation.md).

OVLS Manager provides five actions:

| Action | What it does |
|--------|--------------|
| **🔄 Install / Update** | Installs or updates the OVLS Extension in the selected Vortex prefix and registers the NXM handler and desktop shortcuts in your user XDG directories. For a Steam prefix, it updates the existing Steam non-Steam shortcut and its artwork and waits up to five minutes for Steam to close; on timeout the whole operation is cancelled before any component changes. For a Heroic prefix, it waits up to five minutes for Heroic to close, updates the existing Heroic sideload Vortex entry, and does not touch Steam shortcut/artwork. For a Lutris prefix, it waits up to five minutes for Lutris to close, updates the existing Lutris entry (executable, name, artwork and its database flags, pre-launch hook), and does not touch Steam shortcut/artwork or the Heroic entry. For a Bottles prefix, it waits up to five minutes for Bottles to close, updates the existing Bottles entry (visible name and cover, and for classic bottles the managed pre-launch hook and environment variable), and does not touch Steam shortcut/artwork or the Heroic/Lutris entries. |
| **📂 Select Vortex prefix (pfx)** | Opens a manual directory chooser to switch the Vortex prefix OVLS uses and, after your confirmation, reinstalls OVLS into the new prefix. Vortex must be closed in the previous and the new prefix. If the new installation fails, OVLS attempts to restore the previous prefix installation. |
| **🩺 Verify** | Checks that the installed copy, Extension, NXM handler, desktop shortcuts, and launcher integration for the selected prefix (Steam shortcut/artwork, Heroic sideload entry, Lutris entry and pre-launch hook, or Bottles entry, artwork, pre-launch hook and environment), and shows the installed OVLS version. Shortcut/artwork/integration problems are reported as `skipped` or `attention_required` without aborting installation. Steam library configuration is checked in verification data but is not shown as a separate Manager line. |
| **📁 Paths & Folders** | Opens the folder submenu with the prefix folder, discovered games and their Mods folders, and Mod Downloads Folder. |
| **🗑️ Uninstall** | Restores the launcher integration from the baseline (Steam shortcut/artwork for a Steam prefix, Heroic sideload Vortex entry for a Heroic prefix, OVLS-managed Lutris entry fields for a Lutris prefix, or OVLS-managed Bottles entry fields for a Bottles prefix), then removes OVLS components (Extension, NXM handler, shortcuts, backups). Vortex, mods, prefix, and user settings are not touched. |

## Using OVLS Manager

### Install / Update

Use this action to (re)install the OVLS Extension in the selected Vortex prefix and register the NXM handler and desktop shortcuts. For a Steam prefix, it also updates the existing Steam non-Steam shortcut and installs its Steam Library artwork; for a Heroic prefix, it updates the existing Heroic sideload Vortex entry and does not touch Steam shortcut/artwork; for a Lutris prefix, it updates the existing Lutris entry and pre-launch hook and does not touch Steam shortcut/artwork or the Heroic entry. For a Heroic prefix, Install / Update may also create or update only OVLS-owned service data used for Epic/GOG discovery when applicable; this data is removed on uninstall. For a Bottles prefix, it may also update the managed Bottles entry fields and refresh the Bottles discovery snapshot. For a Steam prefix, it may also sync standalone Epic/Minigalaxy managed discovery data when applicable; that data is likewise removed on uninstall. OVLS Manager may check GitHub Releases for updates:
- If you decline the GitHub update, Manager can continue with a normal update from the already installed copy.
- If the GitHub update check is unavailable (for example, offline), Manager can use the normal update path from the already installed copy.
- If you confirm the GitHub update but download, SHA-256 verification, preparation, or installation fails, Manager reports the error; there is no automatic fallback to the normal update.

OVLS Manager will:

1. Check that your prefix is set and contains `Vortex.exe`.
2. Check that OVLS is installed in `~/.local/share/ovls/`.
3. Verify Vortex is not running.
4. Copy the Extension, register the NXM handler, and create shortcuts. For a Steam prefix, OVLS also updates the existing Steam non-Steam shortcut for that prefix and installs its artwork into that Steam user's `config/grid/`. For a Heroic prefix, OVLS updates the existing Heroic sideload Vortex entry instead. For a Lutris prefix, OVLS updates the existing Lutris entry and installs its pre-launch hook. For a Bottles prefix, OVLS updates the existing Bottles entry (and, for classic bottles, its pre-launch hook and environment variable).

If Vortex is running, Manager will ask you to close it first. For a Steam prefix, Steam must be closed while OVLS changes `shortcuts.vdf` or the artwork files; OVLS waits up to about five minutes. If Steam is still open after that, the whole install/update is cancelled before any component is changed, and Steam is never killed or restarted. If a previous Steam restore could not be completed, OVLS reports it and retries on the next install/update; the shortcut and artwork are not changed until the restore succeeds. For a Heroic prefix, OVLS waits up to five minutes for Heroic to close; if Heroic is still running after that, the whole install/update is cancelled before any component is changed. For a Lutris prefix, OVLS waits up to five minutes for Lutris to close; if Lutris is still running after that, the whole install/update is cancelled before any component is changed. For a Bottles prefix, OVLS waits up to five minutes for Bottles to close; if Bottles is still running after that, the whole install/update is cancelled before any component is changed.

### Verify

Use this action to check the health of your OVLS installation. Verify checks:

- The selected prefix and, in the graphical Verify, the Proton tool for a Steam prefix or the runner configured for a Heroic, Lutris or Bottles prefix
- The installed OVLS copy (all manifest files present and unchanged) and its version
- Desktop shortcuts
- Launcher integration for the selected prefix: the Steam non-Steam shortcut and its Library artwork for a Steam prefix, the Heroic sideload Vortex entry for a Heroic prefix, the Lutris entry and pre-launch hook for a Lutris prefix, or the Bottles entry, artwork, pre-launch hook and environment for a Bottles prefix
- Discovery data refresh: Heroic, Lutris and Bottles discovery snapshots, and — for Steam prefixes only — standalone Epic/Minigalaxy managed discovery data
- The NXM handler registration
- The Vortex Extension inside your prefix
- The Vortex uninstall key

The graphical installer and Manager show an `OVLS version:` line with the version of the installed OVLS copy. If no version is available, they show `OVLS version: unknown`. The `Proton:` line shows the Steam Proton tool for a Steam prefix, or the runner configured in Heroic/Lutris/Bottles for those prefixes. For a Steam prefix, if no tool can be determined, the line reports that it was not detected; for a Lutris or Bottles prefix it shows `Wine/Proton` when no runner can be determined. The command-line `bash install.sh verify` result is JSON (including copy `version`/`version_status` fields and `installation.steam_library`) and does not print those GUI lines.

### Paths & Folders

This menu contains three actions and `⬅️ Back`:

| Action | What it does |
|--------|--------------|
| **↗️ Open Vortex prefix folder** | Opens the `pfx` folder of the currently selected Vortex prefix in your file manager. For a classic Bottles bottle, which keeps `drive_c` at the bottle root without a `pfx` folder, it reports that the prefix folder was not found. |
| **🎮 Games & Mods folders** | Opens the discovered-game list and the per-game folder submenu. See below. |
| **📥 Mod Downloads Folder** | Opens the Vortex mod downloads folder directly in your file manager. No chooser or information dialog is shown. See below. |

The 🎮 Games & Mods folders and 📥 Mod Downloads Folder actions read only the Vortex state (`state.v2`) of the currently selected prefix through the read-only OVLS reader. They never change the prefix, never write Vortex settings, and do not use `settings.json`. If no unique prefix is selected, or `state.v2` cannot be read, Manager shows an error and stays in the same menu.

`⬅️ Back` and Cancel move up exactly one level: game submenu → game list → `Paths & Folders` → main menu. Cancel in the main menu closes OVLS Manager. Opening a folder does not change the current level.

Submenus display a fixed, non-selectable label with the current section name (`Paths & Folders`, `Games & Mods folders`, or the selected game) above the items. The main menu has no label, and the window title stays `OVLS`.

### Games & Mods folders

OVLS reads the games Vortex has already discovered from `state.v2` in the current prefix. The game list shows one `🎮 <game name>` entry per game and `⬅️ Back`; technical game IDs are not shown. Game names come from the name Vortex stored for the discovered game, or from the matching game extension's `registerGame()`/`registerGameStub()` name. If Vortex has no reliable name, the entry is shown as `🎮 Untitled game (N)` and still opens that game's folders. If no discovered games are present, it shows `No discovered games found` and returns to `Paths & Folders`.

Selecting a game opens a submenu with `🧩 Open mods staging folder`, `📁 Open game folder` and `⬅️ Back`:

- **🧩 Open mods staging folder** opens the staging folder Vortex uses for this game. If Vortex has an explicit `settings.mods.installPath[gameId]`, that path is used exactly as before, including its error messages. Only when that setting is absent does Manager check Vortex's standard `<userData>/<gameId>/mods` folder. The standard folder is opened only if it exists, stays inside `userData`, and contains a regular `__vortex_staging_folder` JSON marker whose `game` and `instance` match the selected prefix's `state.v2`. This is not the `Mods` folder inside the game directory.
- **📁 Open game folder** opens the installed game folder from `settings.gameMode.discovered[gameId].path`, the same source Vortex uses for its Open Game Folder action.

Both paths are converted from Windows form to a Linux host path, checked to be existing directories, and opened with `xdg-open`. An invalid explicit staging setting is never replaced by the standard path; a missing or unverifiable standard staging folder is reported as an error. No other defaults are substituted, and no Vortex file, marker, setting or mod is changed. If `xdg-open` fails, Manager shows a clear message.

### Mod Downloads Folder

OVLS reads `settings.downloads.path` from `state.v2` in the current selected prefix. Vortex template tokens are expanded before conversion to a Linux path:

- `{USERDATA}` is the actual Windows `userData` path inside the selected Proton prefix.
- `{USERNAME}` is the current desktop user name, determined dynamically; it is not a fixed `steamuser` value.
- Relative and drive-relative values are resolved against that `userData` path, following Vortex behavior. Paths that leave the mapped drive are rejected.

Manager opens the resolved folder directly in the file manager with `xdg-open`. No directory chooser and no `Downloads folder: ...` information dialog are shown; nothing is saved and Vortex settings are not changed. If the setting is missing, Manager opens Vortex's standard `<userData>/downloads` folder. If the setting is invalid, cannot be converted, or if the resulting directory does not exist, Manager shows a clear error, does not call `xdg-open` and does not substitute another path.

### Uninstall

Use this action to remove OVLS components. Uninstall removes only OVLS-owned files:

- The installed OVLS code copy, including `MANIFEST.sha256`, `VERSION`, and the saved prefix setting (`~/.config/ovls/config.json`)
- The installed OVLS Extension from the Vortex plugin directory in the selected prefix (only OVLS-owned files: `info.json`, `index.js`, `heroicDiscovery.js`, `lutrisDiscovery.js`, `bottlesDiscovery.js`, and the generated `host.json`, `heroic-discovery.json`, `lutris-discovery.json` and `bottles-discovery.json`)
- The NXM handler and its state file
- Desktop shortcuts
- OVLS logs and their rotated copies (`ovls.log`, `launch.log`, `nxm.log`, `.1`, `.2`) and the unrotated `nxm-direct.log`
- Leftover data of the former JSON IPC channel (`OVLS_IPC_V2` in the Vortex folder of the selected prefix), if an older OVLS version created it; other files in that folder are kept
- The update cache, recognized OVLS temporary files (tagged `ovls-update-*` and `ovls-help-*`, shortcut/artwork atomic leftovers and diagnostic probes), `mimeapps.list.ovls-backup-*` copies, recognized registry backups, the Steam, Heroic, Lutris and Bottles baseline and pending files that are no longer needed for a restore, owned Bottles/Epic/Minigalaxy discovery watcher files, and recognized timestamped backup directories under the default `backups/` root. Unknown files in `backups/`, unrelated temporary files such as `.ovls-stage-*` or `.libraryfolders-*.tmp`, and a custom `--backup-root` outside the default directory are not removed by Uninstall.

For a Steam prefix, Uninstall first waits up to five minutes for Steam to close (Steam is never killed or restarted). If Steam is still running after the timeout, uninstall is blocked before any component is removed. After Steam closes, OVLS restores the four shortcut fields and the four artwork files from the baseline. Shortcut fields changed after OVLS and artwork with a different hash are kept as user data and listed in the result. The Non-Steam shortcut itself is never created or deleted. Shortcut restore is all-or-nothing: if any of the four fields was changed after OVLS, none is restored and the conflicting field is reported. If no baseline exists, OVLS tries the oldest surviving timestamped backup that contains that shortcut from before OVLS changed it and restores from that temporary copy; if none exists, it reports that the original Steam state is unknown and cannot be restored automatically.

For a Heroic prefix, Uninstall waits up to five minutes for Heroic to close, then restores the OVLS-managed Heroic sideload Vortex entry from its baseline before removing OVLS components. If Heroic is still running after the timeout, uninstall is blocked before anything is removed. OVLS-owned service data created for Heroic Epic/GOG discovery (if any) is removed on uninstall; your own files, settings, games and mods are not removed. Steam shortcut/artwork restore is not used.

For a Lutris prefix, Uninstall waits up to five minutes for Lutris to close, then restores the OVLS-managed Lutris entry fields from the baseline before removing OVLS components. If Lutris is still running after the timeout, uninstall is blocked before anything is removed. Fields changed by you after OVLS are kept and reported.

For a Bottles prefix, Uninstall waits up to five minutes for Bottles to close, then restores the OVLS-managed Bottles entry fields (visible name and cover, and for classic bottles the pre-launch hook and environment variable) from their baselines before removing OVLS components. If Bottles is still running after the timeout, uninstall is blocked before anything is removed. Fields changed by you after OVLS are kept and reported. Steam shortcut/artwork restore is not used. For a Steam prefix, standalone Epic/Minigalaxy managed discovery data (if any) is also removed on uninstall.

Vortex, its prefix, user mods, staging folders and user settings are **not** removed.

Uninstall uses the saved valid prefix without asking again. If no valid prefix is configured, OVLS applies the same search as Install / Update: with several Vortex prefixes it shows the list, with none it shows a message and opens the manual directory chooser. If the chosen prefix contains Vortex but no OVLS Extension, uninstall is blocked and the installed copy, shortcuts, NXM handler, and settings are kept.

After uninstalling, OVLS Manager closes because its installed copy is gone. To reinstall, run `bash install.sh install` from the `OVLS Installer` folder.

### Select Vortex prefix (pfx)

Use this action to switch OVLS to a different Vortex prefix. It opens a manual directory chooser (kdialog/zenity), not a list of automatically found prefixes; a prefix found automatically is used only as the chooser's starting folder and never replaces your manual choice. Cancelling the chooser or declining the confirmation leaves the current configuration unchanged.

After you choose a valid prefix and confirm, OVLS reinstalls itself: it removes OVLS from the previously selected prefix and installs it into the new one. If the new installation fails, OVLS removes the attempted installation from the new prefix, restores the saved configuration, and attempts to reinstall into the previous prefix; the result dialog reports whether that rollback completed. Requirements:

1. Vortex must be closed in the currently configured prefix (if it is running, OVLS asks you to close it first) and in the newly chosen prefix.
2. The new prefix must be a valid Vortex prefix: for the usual Proton layout it contains `pfx/drive_c/users` and `Vortex.exe` at `pfx/drive_c/Program Files/Vortex/Vortex.exe`. A classic Bottles bottle keeps `drive_c` at the bottle root instead of under `pfx/` and is accepted when Bottles owns it.

You do not need to run **🔄 Install / Update** separately afterwards; the confirmed switch already reinstalls OVLS into the new prefix.

## Using OVLS from the command line

If you prefer the command line or do not have kdialog/zenity installed, you can use `install.sh` directly:

| Command | What it does |
|---------|--------------|
| `bash install.sh install --prefix /path/to/prefix` | Install OVLS components into a prefix |
| `bash install.sh update --prefix /path/to/prefix` | Update OVLS components in an existing prefix |
| `bash install.sh verify --prefix /path/to/prefix` | Verify the installation |
| `bash install.sh uninstall --prefix /path/to/prefix` | Remove OVLS components from a prefix |

If you omit `--prefix`, OVLS uses the remembered prefix from your config file (`~/.config/ovls/config.json`), a known host location, or a single Vortex found by the Steam, Heroic, Lutris or Bottles prefix scan. If several valid prefixes are found, the command line does not guess: pass `--prefix /path/to/compatdata` explicitly.

## Prefix detection

For automatic selection, OVLS checks a valid Vortex prefix in this order:

1. The prefix you explicitly provided (via command-line `--prefix` or Manager selection)
2. The prefix you previously selected (saved in `~/.config/ovls/config.json`)
3. `~/Windows/prefix`
4. Every `<Steam root>/steamapps/compatdata/<appid>` that actually contains Vortex, across Native Steam roots, the Flatpak Steam root, and roots in additional Steam libraries that are present and mounted (the appid is assigned by Steam and differs between users)
5. Vortex prefixes found in Heroic Games Launcher configuration (native and Flatpak installations)
6. Vortex prefixes found in Lutris installations (native and Flatpak)
7. Vortex prefixes found in Bottles installations (native and Flatpak; classic bottles and UMU games)

A valid prefix must contain both `pfx/drive_c/users/` and `pfx/drive_c/Program Files/Vortex/Vortex.exe`. A classic Bottles bottle is the exception: it keeps `drive_c` directly at the bottle root and is accepted only when Bottles owns the prefix.

- **One Vortex found:** its prefix is used automatically, without a dialog.
- **Several found and none selected yet:** the graphical Installer and Manager list the prefix paths, labeled with their source and storage type (`Internal storage`, `SD card`, or `Storage type unknown`), and install only into the one you select. Steam prefixes are labeled with the detected Proton tool (any GE-Proton build is shown as `Proton-GE Latest`); Heroic, Lutris and Bottles prefixes are labeled with the runner configured in that launcher (`Heroic (<runner>)`, `Lutris (<runner>)` or `Bottles (<runner>)`), not a Proton tool. A prefix outside a Steam library that is not managed by Heroic, Lutris or Bottles uses the Steam label with `Proton not detected`. Cancelling aborts the operation.
- **None found:** OVLS says Vortex was not found, offers a directory chooser, and validates the folder you pick. The CLI requires `--prefix /path/to/compatdata`.

**📂 Select Vortex prefix (pfx)** in the Manager is a separate action: it always opens the directory chooser, never replaces your choice with an automatically found prefix (a found prefix is only the chooser's starting folder), and leaves the saved configuration untouched if you cancel or decline the confirmation. After you confirm, it reinstalls OVLS into the new prefix as described above.

Prefixes in additional Steam libraries can be detected when those libraries are present and mounted. A temporarily unmounted library does not make an installed prefix invalid on disk, but Install / Update may not be able to rebuild its staging target until the library is mounted again; see [Staging folder](staging.md) and [Diagnostics](diagnostics.md).

DW-Proton Latest and Proton-GE Latest are both recommended for use with OVLS; both worked normally with Vortex in our tests. Neither is required, and neither is used to detect the prefix. In the automatic fallback they form the preferred group and names containing `latest` are preferred; this does not replace a tool selected in Steam. GE-Proton is recognised by a case-insensitive directory name that starts with `GE-Proton` or contains `Proton-GE`.

## Proton selection

OVLS resolves the launch tool in this order: the explicit Steam selection for the prefix in `config/config.vdf → CompatToolMapping`; if that entry is absent, the tool recorded in `compatdata/<appid>/config_info` — the tool Steam used to create the prefix. A tool from `config_info` is accepted only when it is installed (its directory contains `proton`), and OVLS only reads these Steam files. Only when neither source gives an installed tool does OVLS prefer **DW-Proton** or **Proton-GE** (including "latest" builds), then any other installed Proton; it never blocks the launch for this reason. Proton 11.0, Proton Hotfix, and Proton Experimental show double window controls, a white band, interface shift, and cursor-click offset in testing but are still allowed. GE-Proton matching is case-insensitive and requires a directory name starting with `GE-Proton` or containing `Proton-GE`. For direct CLI calls, `ovls.py launch` and `ovls.py nxm` also accept `--proton` to override the choice; the desktop shortcut and Manager do not expose it.

You do not need to pass `--proton` manually when launching Vortex through OVLS.

For a Heroic, Lutris or Bottles prefix OVLS does not choose a Steam Proton tool: it uses the runner configured in that launcher (for Lutris a pinned Wine/Proton version wins over Lutris's default; for Bottles the Bottles entry that owns the prefix runs Vortex). OVLS never changes the runner configured there.

## Input limitations in SteamOS Desktop Mode (KDE Plasma)

In SteamOS Desktop Mode (KDE Plasma), input limitations have been observed (window rendering/mouse, keyboard focus and text input, touch input, controller). They are separate from the window rendering issues described above. The full table and notes are in [Known limitations](limitations.md#input-limitations-in-steamos-desktop-mode-kde-plasma).

OVLS launches Vortex using standard `proton run vortex.exe` and does not implement custom keyboard focus fixes, touch input handling, or Electron event processing. The root cause (suspected Wine/Proton–Electron interaction) has not been proven. No fix is promised via Proton updates, Steam launch parameters, or OVLS updates.
