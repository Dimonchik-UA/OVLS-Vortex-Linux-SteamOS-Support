# Known Limitations

Before using OVLS, please review the following limitations.

## No guarantee of compatibility with all games

OVLS does not guarantee that every game will work through Vortex on Linux. Some games have anti-cheat systems, launcher requirements, or other dependencies that may not function correctly under Proton. OVLS itself does not modify game files or game behavior — it only provides the Linux compatibility layer around Vortex.

## No guarantee of compatibility with all Vortex versions

OVLS is tested against specific versions of the official Vortex application. Future versions of Vortex may change their internal structure, extension API, or file layout in ways that break OVLS. OVLS does not guarantee continued functionality after Vortex updates.

## SteamOS Game Mode and NXM links

SteamOS Game Mode is only partially verified. With Vortex already open:

- NXM links are passed to Vortex;
- mods are downloaded;
- text input in Vortex fields works.

With Vortex closed, NXM delivery is not guaranteed and this scenario has not been fixed. In some cases Vortex can process a link but its window does not appear or is not accessible. The cause of these limitations has not been determined, and full NXM support in Game Mode is not guaranteed.

The keyboard, touch and text-input limitations described in "Input limitations in SteamOS Desktop Mode (KDE Plasma)" apply to Desktop Mode only. They are a separate issue from Game Mode: text input in Vortex fields was verified to work in Game Mode when Vortex is already open. R2/L2 triggers work via SteamOS input handling; other controller interactions with Vortex UI elements have not been fully tested.

## Staging folder restrictions

Mod deployment requires the staging folder to be on the same filesystem volume as the game installation. Under Proton `Z:` maps to `/`, matching drive letters do not prove that home and an SD card are the same volume. OVLS offers to move the staging folder when Vortex reports deployment problems, but it does not automatically move a staging folder that already has registered mods.

With `host.json` v2, staging targets for additional Steam libraries are generated from `libraryfolders.vdf` and the filesystem mount point reported by Linux `findmnt`; the Extension uses the longest matching volume anchor and stays passive when the map is invalid or the volume is unknown. For a Heroic, Lutris or Bottles Vortex prefix the volumes instead anchor at each Steam library itself with `<library>/VortexMods` targets (see [Staging folder](staging.md)). A temporarily unmounted library does not create a false `verify` drift while its registration remains, but a newly added library that is unavailable cannot get a volume until its filesystem is mounted. An automatic staging move on a real SD card still needs verification on SteamOS.

## OVLS is not Vortex

OVLS is not developed by, affiliated with, or endorsed by Nexus Mods or the official Vortex team. It is an independent project that adds Linux/SteamOS support around the official Windows version of Vortex.

## No guarantee of future compatibility

OVLS does not guarantee that it will continue to work with future versions of Vortex, SteamOS, Proton, or Steam. Changes to any of these components may require corresponding changes to OVLS.

## Extension limitations

The Vortex Extension loaded inside Vortex has limited capabilities:

- It can read Vortex state and notifications by polling (within an allowlist), including the deployment-failure notification
- It does not subscribe to Vortex events (it emits `start-download-url` for NXM handoff and polls state via `onStateChange`)
- It can dispatch `SET_MOD_INSTALL_PATH` for the staging-folder fix and `ADD_DISCOVERED_GAME` for safe Heroic, Lutris and Bottles discovery matches
- It cannot perform privileged system-level operations (it can create the staging target folder and marker for the staging fix)

Some advanced mod management features may not be available through the extension alone.

## Proton version limitations

The following results were observed during testing in SteamOS Desktop Mode (KDE Plasma):

- **Proton 11.0, Proton Hotfix, Proton Experimental**: KDE Plasma displays its window control buttons; Vortex additionally displays its Windows-style window buttons (both present simultaneously, Vortex buttons mostly hidden under the white band). White band at top, interface shifted down, cursor-click coordinate mismatch. These issues could not be resolved in testing.
- **Proton-GE Latest, DW-Proton Latest** (both recommended for use with OVLS): No such issues were observed in the same tests.

The cause of these differences has not been determined. The results should not be assumed to apply to all systems or all configurations. Other Proton versions may work but have not been tested. Report issues if you encounter them.

## Input limitations in SteamOS Desktop Mode (KDE Plasma)

The following input issues were observed when running Vortex through Proton in SteamOS Desktop Mode (KDE Plasma). They are separate from the window rendering issues described above and may have different causes.

### A. Window rendering and mouse coordinates

Observed on Proton 11.0, Proton Hotfix, and Proton Experimental:

- KDE Plasma displays its window control buttons; Vortex additionally displays its Windows-style window buttons (both present simultaneously, Vortex buttons mostly hidden under the white band).
- White band at the top of the window.
- Vortex interface visually shifted downward.
- Cursor position does not match click coordinates (click registers below visible cursor).

These issues were not observed on Proton-GE Latest and DW-Proton Latest in the same tests.

### B. Keyboard focus and text input

- Keyboard focus and text input do not work correctly in **all** text input fields of Vortex.
- The problem is not limited to search or profile renaming; it affects all text input fields.
- OVLS does not include a mechanism to fix keyboard focus or text input handling.

### C. Touch input

- Touch input does not work correctly in **all** text input fields of Vortex.
- The problem is not limited to search or profile renaming; it affects all text input fields.
- OVLS does not include a mechanism to fix touch input handling.

### D. Controller input

- R2/L2 triggers work via SteamOS input handling.
- Other controller interactions with Vortex UI elements have not been fully tested.

### Notes on input issues

- OVLS launches Vortex using standard `proton run vortex.exe`. It does not implement custom input handling, keyboard focus fixes, touch input handling, or Electron event processing.
- The interaction between Wine/Proton and Electron is a suspected direction of investigation, but the root cause has not been proven.
- No fix is promised via Proton updates, Steam launch parameters, or OVLS updates.
- These issues are independent of the window rendering problems (category A) and should not be assumed to share a single cause.

## Heroic Games Launcher integration

OVLS detects Heroic installations read-only and can use Heroic configuration for prefix discovery and Heroic runner selection. However:

- OVLS does not modify Heroic-installed games or their Wine prefixes. For a Heroic Vortex prefix, Install / Update may update the existing Heroic sideload Vortex entry and Uninstall restores its OVLS-managed fields from the baseline. For native Epic and GOG discovery through Heroic, OVLS may create and remove only its own service data when needed; that data is treated as OVLS-owned and removed on uninstall, while your own files and settings remain unchanged.
- For Heroic Auto Discovery refresh, OVLS may manage only the `beforeLaunchScriptPath` field of that Heroic Vortex sideload entry, install/remove its own managed refresher script, and run a short-lived watcher while Vortex is running for that prefix. The watcher refreshes the managed `heroic-discovery.json` snapshot and OVLS-owned Epic/GOG service data; it does not modify Vortex settings, games, mods or Steam. Hook/startup failures are non-fatal and must not block Heroic launch.
- OVLS updates the Heroic sideload entry only when its executable is the Vortex installer or the installed `Vortex.exe` belonging to that Heroic prefix. If both native and Flatpak Heroic have a matching entry, the operation is skipped as ambiguous instead of guessing.
- For Flatpak Heroic, OVLS may add a narrow read-only Flatpak filesystem override for its data directory; it is removed on restore/uninstall.
- Official Vortex does not automatically detect Heroic games by default. If OVLS Auto Discovery does not match a title (for example because no matching game extension is installed), add it manually in Vortex (see [Supported environment](environment.md)). Heroic Auto Discovery works through a discovery snapshot plus Extension apply (GOG/Epic exact ID match, `requiredFiles`/`pathSetManually` guards, bounded skip logging, bounded retry on `no_known_games`/`no_match`), kept fresh by the snapshot-refresh hook/watcher.
- Vortex must have a corresponding game extension for the Heroic game (e.g., a GOG or Epic game extension) for mods to be managed; it can be installed later, after which a discovery refresh picks the game up.
- OVLS does not auto-add Heroic install directories to `host.json` volumes. Heroic handles Linux paths and same-volume staging for its games; OVLS staging fix still applies when Vortex reports a deployment problem.
- Zoom Platform (experimental Heroic store) is not supported by OVLS discovery/parsing.
- Only native and Flatpak Heroic installations are detected. Other installation methods (AppImage, custom paths) may not be found unless they use the standard configuration directories.
- If both native and Flatpak Heroic are installed, games from both are merged. Duplicate games (same runner and game ID) are deduplicated.
- Heroic Auto Discovery has been validated end-to-end on a real installed title through Heroic; other titles may require a matching Vortex game extension.

## Lutris integration

OVLS detects Lutris installations read-only and can use Lutris configuration for prefix discovery and runner selection. However:

- OVLS does not modify Lutris-installed games or their Wine prefixes. For a Lutris Vortex prefix, Install / Update may update the existing Lutris entry (executable, visible name, artwork, database flags, pre-launch hook), and Uninstall restores the OVLS-managed fields from the baseline only if you did not change them. Other games, global settings and the configured runner are never changed.
- Lutris must be closed while OVLS changes those fields: Install / Update waits up to five minutes and is cancelled on timeout; Uninstall is blocked while Lutris runs.
- For Lutris Auto Discovery refresh, OVLS installs its own managed pre-launch script and runs a short-lived watcher while Vortex is running; it refreshes only the managed `lutris-discovery.json` snapshot and does not modify the Vortex prefix, games, mods, Vortex settings or Steam.
- Official Vortex does not automatically detect Lutris games by default. Vortex needs a matching game extension for the title; it can be installed later, after which a discovery refresh picks the game up.
- OVLS does not launch Lutris games. Vortex launches games through its own game extensions or manual game configuration.
- Only native and Flatpak Lutris installations are detected. Steam games from Lutris are not included in the Lutris discovery snapshot (Vortex's own Steam store handles them).
- Lutris discovery reads `pga.db` and game YAML read-only; only the OVLS-managed fields of the Vortex entry are written (see above). A missing or unreadable Lutris installation simply yields no Lutris data.

## Bottles integration

OVLS detects Bottles installations (native and Flatpak) read-only and can use Bottles configuration for prefix discovery and runner selection. However:

- OVLS does not modify Bottles-installed games or their Wine prefixes. For a Bottles Vortex prefix, Install / Update may update the existing Bottles entry (visible name, cover, and for classic bottles the managed pre-launch hook and environment variable), and Uninstall restores those OVLS-managed fields from baselines only if you did not change them. Other games, global settings and the configured runner are never changed. OVLS never creates Bottles games or entries.
- Bottles must be closed while OVLS changes those fields: Install / Update waits up to five minutes and is cancelled on timeout; Uninstall is blocked while Bottles runs.
- UMU games have no Bottles `pre_script` support: a UMU Vortex prefix gets no pre-launch hook and no globalization environment variable, and a direct Bottles GUI launch uses the discovery snapshot from the last OVLS install or launch. The classic-bottle hook and the watcher refresh only the managed `bottles-discovery.json` snapshot.
- Official Vortex does not automatically detect Bottles games by default. Vortex needs a matching game extension for the title; it can be installed later, after which a discovery refresh picks the game up.
- Only native and Flatpak Bottles installations are detected (classic bottles and UMU games). See [Supported environment](environment.md) for the detected data locations.

## Standalone Epic Games Launcher and Minigalaxy

- Standalone Epic Games Launcher and Minigalaxy are discovery sources for a **Steam-managed** Vortex prefix only. For Heroic, Lutris or Bottles prefixes they are skipped entirely; they never manage a Vortex prefix themselves.
- OVLS syncs only its own managed records (Epic `ovls-epic-*` manifests, Minigalaxy managed GOG registry entries) and removes them on uninstall. Cleanup is allowed only when the standalone source was found and read without errors, so a missing or unreadable client is never treated as "all games removed".
- Vortex still needs a matching Epic/GOG game extension for a title, which can be installed later.

## No automatic game detection for all games

Vortex discovers games through game extensions. If a game does not have a corresponding Vortex game extension installed, Vortex may not detect it or may not show mods for it. OVLS does not add game detection for games that lack Vortex extensions.
