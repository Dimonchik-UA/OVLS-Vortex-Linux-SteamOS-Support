# Component Design

This document describes the components of OVLS, their responsibilities, and how they relate to each other.

## Overview

OVLS consists of two main parts:

1. **External Linux Support** — Python code that runs outside Vortex.
2. **Vortex Extension** — JavaScript code loaded inside Vortex.

The current source layout uses `src/linux-support/` and `src/extension/`; the standalone installer repackages them as `ovls/` with the Extension in `ovls/extension/`.

## Linux Support Components

### `core.py`
Shared constants (`APP_NAME`, `VERSION`, package-log rotation limits) for the external component. `setup_logging()` configures the rotating `ovls.log` handler; `print_status()` only writes CLI status as JSON to stdout. Launch/NXM log limits are defined in `proton.py`, not here. It does not own user configuration or command dispatch.

### `baselines.py`
Shared baseline persistence for managed-field integrations: loads/saves OVLS baseline JSON files and writes them atomically, so the Bottles, Lutris and Heroic integrations keep original client-entry values in one common format.

### `desktop.py`
Desktop integration for the NXM handler: creates the NXM wrapper (`ovls-nxm`) in the OVLS data directory, the hidden `ovls-nxm.desktop` protocol-handler entry in the applications directory, registers `x-scheme-handler/nxm` via `xdg-mime default` in `$XDG_CONFIG_HOME/mimeapps.list` and directly in `$XDG_DATA_HOME/applications/mimeapps.list`, and attempts to restore the previous handler in each file on uninstall only when its saved name is present, the corresponding `.desktop` file exists, and switching back succeeds. These NXM artifacts are managed by `desktop.py`, not by the shortcut ownership markers in `shortcuts.py`.

### `diagnostics.py`
System diagnostics: collects Proton version, prefix state, Steam library information, filesystem checks, and read-only status for Heroic, Lutris and Bottles installations plus standalone Epic and Minigalaxy (the standalone sources are reported only for a Steam-managed prefix).

### `extension_installer.py`
Installs and removes the Vortex Extension (`info.json`, `index.js`, `heroicDiscovery.js`, `lutrisDiscovery.js`, `bottlesDiscovery.js`) into the prefix plugin directory. Also generates `host.json` with the host mods directory (`modsRoot`) and, in v2, volume anchors from the real Steam libraries for staging folder detection (per-library `VortexMods` targets for Heroic, Lutris and Bottles prefixes). It also generates and removes `heroic-discovery.json` / `lutris-discovery.json` / `bottles-discovery.json` for Auto Discovery, can refresh those snapshots on launch when the Extension is installed, and syncs standalone Epic/Minigalaxy managed discovery data for Steam prefixes only.

### `filesystem.py`
Filesystem checks: case sensitivity, hardlink support, and writability (`check_case_sensitivity`, `check_hardlink`, `check_writable`). Also resolves the Wine tree root of a prefix (`wine_root`: `pfx/` for Proton/UMU prefixes, the prefix itself for plain Wine prefixes such as classic Bottles bottles and Lutris WINEPREFIX layouts), its `z:` host root (`wine_z_root`), and host-to-Windows path conversion. There is no free-space check.

### `installer.py`
Installs and verifies the OVLS components inside the Proton prefix: the Vortex Extension, the Vortex uninstall registry key, and `libraryfolders.vdf` (created when missing, repaired when every listed path points at a Wine drive that no longer exists in the prefix). Does not stage or roll back the package copy.

### `launcher.py`
Desktop-mode launcher: discovers Proton prefix, locates Vortex.exe, launches Vortex through Proton.

### `layout.py`
Path resolution: determines source tree and extension tree locations for both project checkout and standalone package layouts.

### `manager.py`
Graphical manager (kdialog/zenity): 🔄 Install / Update, 📂 Select Vortex prefix (pfx), 🩺 Verify, 📁 Paths & Folders, 🗑️ Uninstall actions. Select prefix opens the directory chooser and, after confirmation, reinstalls OVLS into the new prefix (uninstall from the previous prefix first, with rollback to the previous prefix on failure).

### `ovls.py`
Command-line entry point: subcommands for status, discover, inspect-prefix, launch, nxm, launcher, manager, shortcuts, install-extension, remove-extension, install, verify, uninstall, package, check-fs, refresh-heroic-discovery, refresh-lutris-discovery, refresh-bottles-discovery, refresh-epic-discovery, refresh-minigalaxy-discovery, and diagnostics. The former `ipc` subcommand and its `ping`/`get-state`/`ipc-status` aliases were removed with the IPC channel. Launch and NXM dispatch on the prefix kind: Steam prefixes go through Proton, Heroic/Lutris prefixes through their configured runners, and Bottles prefixes through the Bottles entry that owns the prefix.

### `package.py`
Autonomous package management: stages and verifies the new source tree, backs up managed files and restores them on failure, manages MANIFEST.sha256, handles transactional install/update/verify/uninstall, and calls `installer.py` for components inside the prefix.

### `proton.py`
Proton discovery and launch: finds installed Proton tools and resolves the selected tool to an executable. The read-only parsing of Steam's `config.vdf` `CompatToolMapping` and the `compatdata/<appid>/config_info` fallback lives in `steam.py` (`selected_proton_name()`). `proton.py` calls it from `selected_proton()`, then checks that the named tool is installed; the recommended-tool fallback (DW-Proton / Proton-GE, then any available Proton) applies only when no installed tool was selected. It also owns the launch/NXM log rotation limits and starts the detached `logpump.py` for `spawn_vortex()`. Never edits the Steam selection; no specific version is required.

### `logpump.py`
Detached rotating-log helper started by `proton.py` for `launch.log` and `nxm.log`: reads Vortex/Proton output from a pipe and writes it to a rotating file (1 MB per file, two backups) while Vortex is running. It exits on EOF when Vortex closes its output. It is not a general logging module; `ovls.log` uses `core.setup_logging()` instead.

### `registry.py`
Windows registry operations for Proton prefix: creates/repairs uninstall keys.

### `setup_ui.py`
Graphical installer UI for desktop mode.

### `shortcuts.py`
Desktop shortcut creation and management: creates two application entries with `X-OVLS-Managed=true` markers (their wrappers carry a generated-by-OVLS owner line):

- `ovls-vortex.desktop` — in applications menu **and** on desktop, Name: `Vortex`, Comment: `Official Vortex on Linux`, Categories: `Game;`, launches `ovls.py launcher`.
- `ovls-manager.desktop` — in applications menu only, Name: `OVLS Manager`, Comment: `OVLS Manager (Official Vortex Linux Support)`, Categories: `Utility;`, launches `ovls.py manager`.

The hidden `ovls-nxm.desktop` protocol-handler entry belongs to `desktop.py`, not to this mechanism: it has no `X-OVLS-Managed=true` marker and is registered through `xdg-mime`.

### `steam.py`
Steam discovery: finds Steam roots (Native and Flatpak), library folders, installed games and Vortex prefixes under `steamapps/compatdata/*`, plus the selected Proton tool (`CompatToolMapping` with the installed `config_info` fallback).

### `steam_shortcuts.py`
Integration into an existing Steam non-Steam shortcut: a minimal binary VDF reader/writer preserves unknown fields and trailing bytes, targets one record by the appid of the selected prefix (or the saved `steam_shortcut_appid`; when neither matches, the only shortcut whose `Exe` contains `vortex-setup` is used), writes a backup and atomically replaces `shortcuts.vdf`. Install / Update first waits up to five minutes for Steam; a timeout cancels the whole operation before components change. Before the first integration an immutable baseline is saved; a failed restore is stored in a separate pending file, blocks shortcut/artwork changes and is retried on the next Install / Update. Uninstall waits up to five minutes for Steam to close and restores only the four OVLS-owned shortcut fields and four artwork files from that baseline, reporting every conflict or unrestored element. Shortcut restore is all-or-nothing: one conflicting field leaves all four untouched. If Steam is still running after the timeout, uninstall is blocked before components are removed. For a legacy installation with no baseline, it builds a temporary baseline from the oldest suitable timestamped backup (same user, appid and prefix, no OVLS marker) and runs the same restore logic; it never writes a new permanent baseline.

### `heroic.py`
Read-only discovery of Heroic Games Launcher: detects native (`~/.config/heroic`) and Flatpak (`~/.var/app/com.heroicgameslauncher.hgl/config/heroic`) installations, reads GOG, Epic/Legendary, Amazon/Nile and sideload games and their `GamesConfig` Wine prefixes/versions. It provides Heroic status for diagnostics, discovers Heroic Vortex prefixes for prefix selection, and resolves the Heroic-configured Proton runner for those prefixes. It never modifies Heroic.

### `heroic_discovery.py`
Builds a read-only Heroic discovery snapshot (`heroic-discovery.json`) for the Vortex Extension. It collects supported GOG/Legendary candidates from Heroic configs, validates install paths and Heroic IDs, maps Linux install paths to `Z:\...` through the selected prefix `dosdevices/z:`, writes the snapshot atomically with semantic dedup, and exposes snapshot install/verify/remove helpers used by extension lifecycle and launcher refresh. It never modifies Heroic, Vortex state, Steam, or Proton.

### `heroic_shortcuts.py`
Integration into an existing Heroic sideload Vortex entry: updates only the matching sideload entry's managed fields (executable, title, OVLS artwork), preserves unknown JSON and other entries, waits for Heroic to close before writes, stores an immutable baseline, and restores OVLS-managed fields on uninstall without overwriting user changes made after integration. No new Heroic entry is created. The module coordinates the Heroic integration; process waiting, GamesConfig hook/refresher script management and artwork handling are implemented in the helper modules below and re-exported for compatibility.

### `heroic_wait.py`
Process-wait helper for Heroic integration: detects running Heroic processes and waits up to the configured timeout before OVLS writes Heroic config files. The wait is best-effort and never kills Heroic.

### `heroic_hooks.py`
Heroic GamesConfig `beforeLaunchScriptPath` integration and managed refresher script: sets or removes only the managed hook field for the selected sideload app, writes the stable OVLS refresher script atomically, keeps an immutable baseline for restore, and refuses to overwrite a user-changed hook. The refresher script runs a one-shot snapshot refresh and then starts `ovls refresh-heroic-discovery --watch` in the background; hook failures are non-fatal (`exit 0`) so Heroic launch is not blocked.

### `heroic_watcher.py`
Single-run Heroic discovery watcher: refreshes the managed `heroic-discovery.json` while Vortex runs for the selected Heroic prefix. It uses a per-prefix atomic lock, polls periodically, refreshes only on semantic snapshot changes, writes a bounded log under the OVLS state directory, exits after the configured number of missing-Vortex checks (with startup grace), and never modifies Vortex settings, games, mods or user settings (the refreshed snapshot may also sync OVLS-owned Epic/GOG service data, as the install path does).

### `heroic_artwork.py`
Heroic artwork handling: copies OVLS artwork into the Heroic config directory and builds the managed `file://` artwork URLs written into the sideload entry.

### `lutris.py`
Read-only discovery of Lutris installations (native and Flatpak): reads `lutris.conf`, `pga.db` (opened read-only) and game YAML to list installed games, their Wine prefixes and runners. It provides Lutris status for diagnostics, discovers Lutris Vortex prefixes for prefix selection, resolves the runner command for those prefixes (umu-run for Proton-like versions, the Wine runner otherwise), maps host paths to the prefix's Windows view, resolves Epic manifest install paths, and builds the Lutris discovery snapshot. It also owns the minimal YAML field editor used for OVLS-managed Lutris fields.

### `lutris_hooks.py`
Lutris `system.prelaunch_command` integration and managed refresher script: sets or removes only the managed hook field for the Vortex entry, writes the stable OVLS refresher script atomically, keeps an immutable baseline for restore, and refuses to overwrite a user-changed hook.

### `lutris_shortcuts.py`
Integration into the existing Lutris entry: updates only OVLS-managed fields (executable when missing or a setup stub, visible name, icon, banner, cover and the banner/cover database flags), keeps original values in a baseline, and restores them on uninstall only when the user did not change them.

### `lutris_wait.py`
Process-wait helper for Lutris integration: detects the running Lutris client (native or Flatpak) and waits up to the configured timeout before OVLS writes Lutris files. The wait is best-effort and never kills Lutris.

### `lutris_watcher.py`
Single-run Lutris discovery watcher: refreshes the managed `lutris-discovery.json` while Vortex runs for the selected Lutris prefix, reusing the Heroic watcher loop with a separate Lutris log/lock namespace.

### `bottles.py`
Read-only discovery of Bottles installations (native `$XDG_DATA_HOME/bottles` and Flatpak `~/.var/app/com.usebottles.bottles/data/bottles`): reads classic bottles (`bottle.yml`, plain Wine prefixes with `drive_c` at the root), UMU games (`game.yml`, `pfx/` layout) and the shared `library.yml`, including store games installed inside a bottle. It provides Bottles status for diagnostics, discovers Bottles Vortex prefixes for prefix selection, resolves the runner command for those prefixes (`bottles-cli run` for classic bottles, `bottles-cli umu run` for UMU games), and builds the Bottles discovery snapshot. It never modifies Bottles data itself; entry edits live in the dedicated modules below.

### `bottles_artwork.py`
Bottles Vortex entry integration: sets the existing library entry's visible name (`Vortex (OVLS)`) and cover thumbnail, records original `name`/`thumbnail` values in a baseline, and restores them on uninstall only when unchanged. Cover files are new uuid-named files (UMU `covers/` or classic bottle `grids/`); the user's original cover is never overwritten, no new Bottles entry is created, and writes wait for Bottles to close.

### `bottles_env.py`
Managed globalization environment variable for classic Bottles bottles: sets `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` in the bottle's environment variables (with a baseline of the original value, restored on uninstall only when unchanged) so Vortex's .NET runtime check passes despite the host `libicuuc` mismatch. UMU prefixes are intentionally not touched. Writes wait for Bottles to close.

### `bottles_hooks.py`
Bottles pre-launch hook for the classic-bottle Vortex program entry: sets only the managed `pre_script`/`pre_script_args` fields to a stable OVLS refresher script, keeps a baseline for restore, and refuses to overwrite a user-changed hook. UMU games have no `pre_script` support in Bottles and get no hook. Writes wait for Bottles to close.

### `bottles_wait.py`
Process-wait helper for Bottles integration: detects running Bottles processes (native or Flatpak) and waits up to the configured timeout (300 s) before OVLS writes Bottles files. The wait is best-effort and never kills Bottles.

### `bottles_watcher.py`
Single-run Bottles discovery watcher: refreshes the managed `bottles-discovery.json` while Vortex runs for the selected Bottles prefix, reusing the Heroic watcher loop with a separate Bottles log/lock namespace.

### `epic.py`
Read-only discovery of standalone Epic Games Launcher installations: EGLv2 native and Flatpak installs (journal-based records with catalog titles) and legacy Windows Epic `.item` manifests inside Steam compatdata prefixes. `sync_standalone_epic_games` writes only OVLS-owned `ovls-epic-*` manifests for a Steam-managed Vortex prefix; the Steam-environment gate and cleanup gating live in `extension_installer.py`. Heroic's own Epic path is separate and untouched.

### `epic_watcher.py`
Standalone Epic discovery watcher: refreshes standalone Epic managed manifests while Vortex runs for a Steam prefix, reusing the Heroic watcher loop with a separate Epic log/lock namespace.

### `minigalaxy.py`
Read-only discovery of standalone Minigalaxy installations (native and Flatpak): reads the configured install directory (`~/GOG Games` by default) and `gameinfo`/`goggame-*.info` markers. `sync_minigalaxy_games` writes only OVLS-owned managed GOG registry entries for a Steam-managed Vortex prefix, using the same Steam-environment gate as standalone Epic.

### `minigalaxy_watcher.py`
Standalone Minigalaxy discovery watcher: refreshes Minigalaxy managed GOG entries while Vortex runs for a Steam prefix, reusing the Heroic watcher loop with a separate Minigalaxy log/lock namespace.

### `state_v2.py`
Read-only parser of Vortex's `state.v2` in the prefix: discovers games, mods folders, mod downloads folder and game paths used by Manager's "Paths & Folders" actions. It never writes Vortex state or settings.

### `tempfiles.py`
Helpers for creating and cleaning up OVLS-owned temporary directories and files (staging directories, atomic-write leftovers, diagnostic probes) under the install root and system temp directory.

### `updater.py`
GitHub Releases update support for Manager: checks the public `Dimonchik-UA/OVLS-Vortex-Linux-SteamOS-Support` repository for releases, obtains and verifies the published `SHA256SUMS` for the installer archive, and caches update-check results in the XDG state directory (`$XDG_STATE_HOME/ovls/update-check.json`, with a TTL). Manager uses it to check for updates and to obtain the validated release information needed for an update; the installation itself is performed by `package.install()` called from `manager.py`, not by `updater.py`.

## Extension Components

### `info.json`
Extension manifest: id (`ovls-linux-support`; legacy installs under `ovls-json-ipc-v2` are migrated on install), name, version, description.

### `index.js`
Extension logic: initializes the extension, detects the deployment-failure notification and offers/applies the staging-folder fix through the Vortex API, and delivers the pending NXM handoff file (`ovls-pending-nxm.json`) when present. It also applies Heroic, Lutris and Bottles discovery snapshots via `heroicDiscovery.js`, `lutrisDiscovery.js` and `bottlesDiscovery.js`: startup apply plus periodic polling (fingerprint by `mtimeMs+size`), re-apply on snapshot change (including missing/invalid snapshot states), bounded retry on incomplete discovery, and no changes to Vortex files or settings. File-based JSON IPC was removed with the IPC channel.

### `heroicDiscovery.js`
Heroic discovery snapshot reader/apply helper used by the Extension: reads the managed `heroic-discovery.json`, validates candidate shape, matches Heroic GOG/Epic candidates to known Vortex game extensions by store ID (`queryArgs`, then `details.epicAppId/gogAppId`) and then by exact normalized name only when ID matching found no candidates, preserves guards (`pathSetManually`, already discovered, `requiredFiles`, dedup, conflicts), and dispatches `ADD_DISCOVERED_GAME` only for safe matches. It logs skips with bounded/deduplicated output and never changes Vortex files, game extensions or mod settings.

### `lutrisDiscovery.js`
Lutris discovery snapshot reader/apply helper used by the Extension: reads the managed `lutris-discovery.json`, reuses the generic matching helpers of `heroicDiscovery.js`, maps Lutris services to Vortex store ids (`gog`, `egs` → `epic`), preserves the same guards and dedup, and dispatches `ADD_DISCOVERED_GAME` only for safe matches. It keeps its own log/re-apply state and never changes Lutris, Vortex files, game extensions or mod settings.

### `bottlesDiscovery.js`
Bottles discovery snapshot reader/apply helper used by the Extension: reads the managed `bottles-discovery.json`, reuses the generic matching helpers of `heroicDiscovery.js`, maps Bottles store services to Vortex store ids (including games installed inside a bottle), preserves the same guards and dedup, and dispatches `ADD_DISCOVERED_GAME` only for safe matches. It keeps its own log/re-apply state and never changes Bottles, Vortex files, game extensions or mod settings.

## Installer Components

### `install.sh`
Entry point shell script: locates `ovls.py` in the standalone/package layout (`ovls/ovls.py`) or the current repository checkout (`src/linux-support/ovls.py`) and delegates to `package.py` subcommands. Without arguments it opens the graphical installer (`package ui`); `OVLS Installer.desktop` runs this script from the package folder.

### `OVLS Installer.desktop`
Desktop shortcut that launches `install.sh`.

### `installer/README.md`
Installer package README: installation instructions and component overview.

## Data Flow

```
External Linux Support (Python)   — independent of —   Vortex Extension (JavaScript, inside Vortex)
                                                              ↕
                                                    Official Vortex application
```

There is no IPC, request/response, ACK or shared IPC directory between the two components.

## Installation Layout

The standalone package (`dist/OVLS Installer/`, a generated build artifact) contains:

```
OVLS Installer/
├── install.sh
├── README.md
├── OVLS Installer.desktop           (package-root launcher, not installed as a system shortcut)
├── OVLS - GitHub Repository.desktop (package-root launcher, not installed as a system shortcut)
└── ovls/
    ├── *.py          (Python source files)
    ├── assets/
    │   ├── ovls.png
    │   ├── ovls-manager.png
    │   └── steam-artwork/
    │       ├── library_grid_600x900.png
    │       ├── library_header_920x430.png
    │       ├── library_hero_3840x1240.png
    │       └── shortcut_icon_original_256x256.png
    └── extension/
        ├── index.js
        ├── heroicDiscovery.js
        ├── lutrisDiscovery.js
        ├── bottlesDiscovery.js
        └── info.json
```

The build directory also contains the hidden `.ovls-build` marker, which is excluded from `OVLS-Installer.tar.gz`. `host.json` is not shipped: it is generated on install.

The managed installed copy (`$XDG_DATA_HOME/ovls`, default `~/.local/share/ovls/`) is built from the package sources above plus `MANIFEST.sha256` and `VERSION`, which are generated during installation. `MANIFEST.sha256` lists only the staged managed files; it does not list the additional files created by other mechanisms inside the same directory (`bin/`, `ovls.log`, `ovls-nxm`, `nxm-previous-default`) or the conditional `backups/<timestamp>/` tree.

External integration files are created separately: application entries in `$XDG_DATA_HOME/applications/`, the icon in `$XDG_DATA_HOME/icons/hicolor/256x256/apps/ovls.png`, settings in `$XDG_CONFIG_HOME/ovls/config.json`, the launch log in `$XDG_STATE_HOME/ovls/launch.log`, and the Extension in the selected Proton prefix.

**Note**: `host.json` is generated on install and describes the host mods directory for staging folder detection. In v2 it also contains deterministic `volumes` entries (`anchor` and per-volume `modsRoot`) derived from `libraryfolders.vdf` and the real filesystem mount point from `findmnt -T ... -no TARGET`. A library under PASSWD-home shares the home anchor only when both report the same mount; otherwise its own mount root is used. Mounts that cannot be determined or mapped through the prefix `z:` drive are skipped. Install and verify pass the currently installed `host.json` back to the generator so a still-registered but temporarily unavailable library keeps its known volume; real registration changes still change the bytes. It is removed with the Extension on uninstall.
