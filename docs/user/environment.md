# Supported Environment

OVLS runs on Linux and enables the official Windows version of Vortex to work through Proton. The tested environment is SteamOS 3.x in Desktop Mode (KDE Plasma); other Linux distributions are not verified.

## Supported components

| Component | Status | Notes |
|-----------|--------|-------|
| SteamOS 3.x | Supported | Desktop Mode (KDE Plasma); other Linux distributions are not verified |
| SteamOS Game Mode | Partially verified | NXM delivery and text input verified with Vortex already open; see [Known limitations](limitations.md) |
| Steam | Optional | Needed only for a Steam-managed Vortex prefix; OVLS reads Steam libraries, shortcuts and Proton selection when Steam is installed |
| Wine/Proton runner | Required for the prefix | Provided by the launcher: Steam Proton tool, Heroic runner, or Lutris runner |
| Proton-GE Latest | Normal in testing | Recommended choice |
| DW-Proton Latest | Normal in testing | Recommended choice |
| Proton 11.0 | Window and cursor issues observed in testing | |
| Proton Hotfix | Window and cursor issues observed in testing | |
| Proton Experimental | Window and cursor issues observed in testing | |
| Python 3 | Required | Needed to run OVLS |
| kdialog or zenity | Required for GUI | CLI works without either |
| Heroic Games Launcher | Optional | OVLS can detect Heroic installations and games (GOG/Epic/Legendary, Amazon/Nile, sideload) for diagnostics, Heroic Vortex prefix discovery/selection, Heroic runner launch, NXM handling, and Heroic Auto Discovery. Heroic game install directories are not auto-added to `host.json` staging volumes. |
| Lutris | Optional | OVLS can detect Lutris installations (native and Flatpak), read installed games from `pga.db` and game YAML read-only, discover/select Lutris Vortex prefixes, launch Vortex through the Lutris runner, handle NXM, manage only OVLS-owned fields of the existing Vortex entry, and apply Lutris Auto Discovery. Lutris game install directories are not auto-added to `host.json` staging volumes. |

Both DW-Proton Latest and Proton-GE Latest are recommended for use with OVLS; both worked normally with Vortex in our tests. These compatibility recommendations are not requirements and are not used to detect the prefix. In automatic selection for a Steam prefix they form the preferred fallback group only when neither Steam nor the prefix records an installed tool; the order is described below. Heroic and Lutris prefixes use the runner configured in those launchers.

## Proton selection

This section applies to a Steam-managed Vortex prefix. For a Heroic or Lutris prefix the runner configured in that launcher is used instead.

OVLS resolves the Proton tool for the Vortex prefix from `config/config.vdf → CompatToolMapping`; if there is no entry for that appid, it uses the tool recorded in `compatdata/<appid>/config_info`, provided that tool is installed. If neither source gives an installed tool, it prefers **DW-Proton** or **Proton-GE** (including "latest" builds); if neither is installed, it uses another installed Proton version. No specific version is required. GE-Proton is recognised by a case-insensitive directory name that starts with `GE-Proton` or contains `Proton-GE`.

### Tested Proton versions

The following results were observed during testing in SteamOS Desktop Mode (KDE Plasma):

| Proton version | Window display | Cursor coordinates |
|----------------|----------------|--------------------|
| Proton 11.0 | Issues observed | Offset |
| Proton Hotfix | Issues observed | Offset |
| Proton Experimental | Issues observed | Offset |
| Proton-GE Latest | Normal | Normal |
| DW-Proton Latest | Normal | Normal |

On Proton 11.0, Proton Hotfix, and Proton Experimental, the following were observed:

- KDE Plasma displays its own window control buttons (minimize, maximize, close).
- Vortex additionally displays its own Windows-style window control buttons.
- Both sets of buttons are present simultaneously; Vortex's buttons are mostly hidden under the white band at the top of the window.
- A white band appears at the top of the window.
- The Vortex interface is visually shifted downward.
- Cursor coordinates do not match actual click positions: input registers below the visible cursor position.
- These issues could not be resolved in testing.

On Proton-GE Latest and DW-Proton Latest, these issues were not observed in the same tests.

The cause of these differences has not been determined. The issues are not attributed to a specific component (Proton, Wine, KDE, or Vortex), and the results should not be assumed to apply to all systems.

## Input limitations in SteamOS Desktop Mode (KDE Plasma)

The following input issues have been observed in SteamOS Desktop Mode (KDE Plasma). They are distinct from the window rendering issues above.

The full table of window rendering, keyboard focus, touch input and controller limitations is in [Known limitations](limitations.md#input-limitations-in-steamos-desktop-mode-kde-plasma).

### Notes on input issues

- OVLS launches Vortex using standard `proton run vortex.exe` and does not implement custom input handling, keyboard focus fixes, touch input handling, or Electron event processing.
- The interaction between Wine/Proton and Electron is a suspected direction of investigation, but the root cause has not been proven.
- No fix is promised via Proton updates, Steam launch parameters, or OVLS updates.
- These issues are independent of the window rendering problems and should not be assumed to share a single cause.

## Finding your Proton versions

OVLS detects Proton installations from:

- Your Steam installation's `steamapps/common/` directory (directories containing "Proton" in the name)
- Your Steam `compatibilitytools.d` directory (files named `proton`)

You do not need to configure Proton manually: OVLS reads the tool selected in Steam. DW-Proton and Proton-GE are recommendations, not requirements.

## Prefix requirements

OVLS requires a Proton prefix that contains:

- `pfx/drive_c/users/` (a Windows users directory)
- `pfx/drive_c/Program Files/Vortex/Vortex.exe` (the official Vortex executable)

Prefix locations used automatically, in order:

1. The prefix you explicitly select
2. A previously selected prefix (saved in your OVLS config)
3. `~/Windows/prefix`
4. Every `<Steam root>/steamapps/compatdata/<appid>` prefix that actually contains Vortex, including roots in additional Steam libraries that are present and mounted. The appid is assigned by Steam and differs between users.
5. Vortex prefixes found in Heroic Games Launcher configuration (native and Flatpak)
6. Vortex prefixes found in Lutris installations (native and Flatpak)

**Install / Update** uses this search: an explicitly selected or remembered prefix is used without a dialog; otherwise, if exactly one Vortex is found, its prefix is used automatically; if several are found, you get a list to choose from; if none is found, OVLS says so and opens a directory chooser. The chosen path is validated before installation. **Select Vortex prefix (pfx)** is separate: it always opens the directory chooser and never replaces your choice with an automatically found prefix (a found prefix is only the chooser's starting folder). Cancelling it leaves the saved configuration unchanged.

Both `pfx/drive_c/users/` and `Vortex.exe` are required: a directory that only has `users/` is not treated as a Vortex installation. Additional Steam libraries are scanned when they are present and mounted; an unmounted library cannot be searched until its filesystem is available. DW-Proton and GE-Proton are recommended for running Vortex, but they are not required and are not used to detect the prefix.

When several prefixes are shown, each is labeled by its source (Steam with the detected Proton tool, `Heroic (<runner>)`, or `Lutris (<runner>)`) and storage type: `Internal storage`, `SD card`, or `Storage type unknown`. The storage label comes from the filesystem device (kernel MMC type for SD/eMMC, udev data for internal NVMe), not from the directory name. A real SD card has not been verified in the test environment; USB card readers and unknown devices are reported as `Storage type unknown`.

## Heroic Games Launcher detection

OVLS can detect Heroic Games Launcher installations and report them in diagnostics. Heroic Vortex prefixes found through Heroic configuration are also offered in the existing prefix chooser; when launching a Heroic prefix, OVLS uses the runner configured in Heroic.

> **Two different features:** finding the Heroic-managed prefix where Vortex itself is installed (this section) is not the same as discovering Heroic Epic/GOG games for Vortex (Auto Discovery, described below). The first locates the Vortex installation; the second helps Vortex detect games that Heroic installed.

### Detected Heroic sources

OVLS looks for Heroic configuration in the following locations (in order):

1. `~/.config/heroic` (native installation)
2. `~/.var/app/com.heroicgameslauncher.hgl/config/heroic` (Flatpak installation)

Both native and Flatpak installations are checked. If both exist, games from both are merged (duplicates by runner and game ID are removed). If both report the same game with different install paths, the game is treated as a conflict, skipped, and reported in Vortex.

### Detected game stores

| Store | Data source | Notes |
|-------|-------------|-------|
| GOG | `gog_store/installed.json` | Games installed through Heroic's GOG integration |
| Epic / Legendary | `legendaryConfig/legendary/installed.json` or `~/.config/legendary/installed.json` | Games installed through Heroic's Epic integration |
| Amazon / Nile | `nile_config/nile/installed.json` or `store_cache/nile_library.json` | Games installed through Heroic's Amazon integration |
| Sideload | `sideload_apps/library.json` | Manually added games and applications |

For each detected game, OVLS reads the per-game configuration from `GamesConfig/<game_id>.json` to obtain the Wine prefix and Wine version used by Heroic.

### Heroic integration limitations

- OVLS reads Heroic game/library configuration read-only and does not modify Heroic-installed games or their Wine prefixes. For a Heroic Vortex prefix, OVLS may also update the existing Heroic sideload Vortex entry (executable path, title, and OVLS artwork) and restore those OVLS-managed fields on uninstall. For native Epic and GOG discovery through Heroic, OVLS may create and remove only its own service data when needed; that data is treated as OVLS-owned and removed on uninstall, while your own files and settings remain unchanged.
- For Heroic Auto Discovery refresh, OVLS may also manage only the `beforeLaunchScriptPath` field of the matching Heroic Vortex sideload entry in `GamesConfig`, install/remove its own managed refresher script, and run a short-lived watcher while Vortex is running for that prefix. The watcher refreshes the managed `heroic-discovery.json` snapshot and OVLS-owned Epic/GOG service data; it does not modify Vortex settings, games, mods or Steam. Hook/startup failures are non-fatal and must not block Heroic launch.
- OVLS does not launch Heroic games. Vortex launches games through its own game extensions or manual game configuration.
- Official Vortex does not automatically detect Heroic games by default. If OVLS Auto Discovery does not match a title (for example because no matching game extension is installed), add it manually in Vortex (see below). OVLS 0.7.0 includes Heroic Auto Discovery (snapshot + extension apply, GOG/Epic exact ID match, `requiredFiles`/`pathSetManually` guards, bounded skip logging, bounded retry on `no_known_games`/`no_match`); the snapshot-refresh hook/watcher is included in 0.7.5. Heroic Auto Discovery has been validated end-to-end on a real installed title through Heroic; other titles may require a matching Vortex game extension, which can be installed later.
- The Wine prefix and Wine version detected from Heroic are used only to identify the Vortex prefix and its configured runner; OVLS never uses them to launch Heroic games. For a Heroic Vortex prefix, the runner configured in Heroic is used to launch Vortex.
- Zoom Platform (experimental Heroic store) is not yet supported.

### Adding a Heroic game to Vortex manually

If Vortex does not detect a Heroic game automatically (for example because no matching game extension is installed), add it manually:

1. Open Vortex and go to **Games** → **Add Game** (or use the game search).
2. Search for the game (e.g., a GOG or Epic title that Vortex has an extension for).
3. When Vortex reports the game is not discovered, set the game path manually.
4. In the file browser, navigate to the Heroic game installation directory using the `Z:` drive (which maps to `/`):
   - Example: `Z:\home\deck\Games\Heroic\<Game Name>`
5. Set the staging folder to a location on the same volume as the game (see [Staging folder](staging.md)).
6. Vortex will use the game path and staging folder for mod deployment.

OVLS does not auto-add Heroic install directories to `host.json` volumes. Heroic can work with Linux paths and handle same-volume staging for its games; OVLS provides Heroic detection/status and prefix selection, while Vortex/OVLS staging fix handles deployment problems as usual.

## Lutris detection

OVLS can detect Lutris installations (native and Flatpak) and report them in diagnostics. Lutris Vortex prefixes found through Lutris configuration are also offered in the existing prefix chooser; when launching a Lutris prefix, OVLS uses the Wine/Proton runner configured in Lutris.

### Detected Lutris sources

OVLS looks for Lutris configuration in the following locations:

1. `~/.local/share/lutris` (native; `~/.config/lutris` is read when it exists)
2. `~/.var/app/net.lutris.Lutris/data/lutris` (Flatpak; `.../config/lutris` is read when it exists)

Paths can be overridden in `lutris.conf` (`pga_path`, `runner_dir`, `runtime_dir`, `cache_dir`). Installed games are read from `pga.db`, and their prefix and executable from `games/<configpath>.yml`; the runner name comes from `pga.db` and its Wine/Proton version from the YAML. Both installations are merged and duplicates are removed; entries that report the same store game with different install paths are reported as conflicts.

### Lutris integration limitations

- OVLS reads Lutris configuration and game YAML read-only. For a Lutris Vortex prefix, Install / Update may update the existing Lutris entry (executable, visible name, artwork, database flags and pre-launch hook), and Uninstall restores those OVLS-managed fields from the baseline only when you did not change them.
- Lutris must be closed while OVLS changes those fields: Install / Update waits up to five minutes and is cancelled on timeout; Uninstall is blocked while Lutris runs.
- OVLS never changes the Wine/Proton runner configured in Lutris, global Lutris settings, or other games.
- Auto Discovery applies supported GOG/Epic games from Lutris. Steam games are left to Vortex's own Steam store, and Vortex needs a matching game extension for a title (it may be installed later).
- The pre-launch hook refreshes the Lutris discovery snapshot when Vortex is started directly from Lutris; the watcher starts when Vortex is started through OVLS.

If a Lutris game is not detected automatically, add it manually in Vortex with the same procedure as for Heroic games above, using the `Z:` drive path of the Lutris installation directory.

## Python requirements

OVLS is written in Python 3. No additional Python packages are required beyond the standard library.

## Graphical dialog requirements

OVLS Manager and other graphical dialogs use:

- **kdialog** (KDE Plasma dialog tool) — preferred on SteamOS
- **zenity** (GTK dialog tool) — fallback option

If neither is available, the graphical installer cannot start: it prints an error and suggests the CLI (`bash install.sh install|update|verify|uninstall`), and OVLS Manager exits without a graphical menu. The command-line interface works without kdialog or zenity.

## Root access

OVLS does **not** require root access. Its files are spread across several user-owned locations; the XDG variables use the defaults shown in parentheses when unset.

- **Installed OVLS files** — `$XDG_DATA_HOME/ovls` (default `~/.local/share/ovls/`): the managed copy whose file list is recorded in `MANIFEST.sha256` — the Python code, `ovls/extension/`, `ovls/assets/ovls.png`, `ovls/assets/ovls-manager.png`, `ovls/assets/steam-artwork/*.png`, `install.sh` and `README.md`. The manifest lists these staged managed files, not every OVLS file physically located in `$XDG_DATA_HOME/ovls`. `MANIFEST.sha256` and `VERSION` are generated in the same directory during installation. Additional files described below also live there, but are not part of the managed copy.
- **User settings** — `$XDG_CONFIG_HOME/ovls/config.json` (default `~/.config/ovls/config.json`) stores the selected Proton prefix.
- **State** — `$XDG_STATE_HOME/ovls/` (default `~/.local/state/ovls/`) holds OVLS state: `launch.log`, the GitHub update-check cache, the discovery watcher logs/locks and `watcher-launch.log`.
- **Logs** — `ovls.log` is written next to the installed `ovls.py` (for the release package, `$XDG_DATA_HOME/ovls/ovls/ovls.log`), `launch.log` in `$XDG_STATE_HOME/ovls/`, and `nxm.log` in `$XDG_DATA_HOME/ovls/`. `ovls.log` uses the rotation limits in `core.py`; the launch and NXM logs use the limits in `proton.py` passed to `logpump.py`. Each keeps at most the current file and two rotated copies (`.1`, `.2`); other numeric suffixes are not managed by OVLS.
- **Shortcuts and NXM integration** — application entries in `$XDG_DATA_HOME/applications/` (`ovls-vortex.desktop`, `ovls-manager.desktop`, `ovls-nxm.desktop`), wrappers in `$XDG_DATA_HOME/ovls/bin/`, the NXM wrapper `ovls-nxm` and `nxm-previous-default` in `$XDG_DATA_HOME/ovls/`, and the icon in `$XDG_DATA_HOME/icons/hicolor/256x256/apps/ovls.png`. The wrappers and NXM files are physically inside the data directory but are not listed in `MANIFEST.sha256`. The desktop copy of `ovls-vortex.desktop` goes to `XDG_DESKTOP_DIR` (default `~/Desktop`).
- **Steam userdata** — in the Steam profile that owns the selected Vortex shortcut, `userdata/<SteamUserID>/config/shortcuts.vdf` is updated and `userdata/<SteamUserID>/config/grid/` receives the four appid-prefixed artwork PNGs for that shortcut. Other shortcuts, games and Steam users are not changed.
- **Extension** — inside the selected Proton prefix at `<prefix>/pfx/drive_c/users/<profile>/AppData/Roaming/Vortex/plugins/ovls-json-ipc-v2/` (`info.json`, `index.js`, `heroicDiscovery.js`, `lutrisDiscovery.js`, and generated `host.json`, `heroic-discovery.json`, `lutris-discovery.json`).
- **Discovery watcher logs** — in `$XDG_STATE_HOME/ovls/`: `refresh-heroic-discovery-<hash>.log/.lock`, `refresh-lutris-discovery-<hash>.log/.lock` and `watcher-launch.log*`.
- **Backups** — `$XDG_DATA_HOME/ovls/backups/<timestamp>/` may contain `app/`, `extension/`, `registry/` and `steam/`; these subdirectories are conditional, are not guaranteed after every installation, and may exist at the same time.

## What OVLS does not require

- OVLS does not modify the official Vortex executable or settings files during installation; it installs its own Extension into Vortex's plugin directory. The Extension can write `settings.mods.installPath[gameId]` only when the user accepts its `Move staging folder` notification.
- OVLS does not modify your game files or mods.
- OVLS does not modify the Steam program files or Proton settings. It only updates the selected Vortex shortcut and its artwork in that Steam user's `userdata`, and may create `Steam/config/libraryfolders.vdf` inside the Proton prefix when it is missing or repair it when every path it lists points at a Wine drive that no longer exists in the prefix.
- Core install, launch, and NXM handling do not require network access. OVLS Manager optionally checks GitHub Releases in the background and, when you confirm an update, downloads and verifies the release archive over HTTPS.
