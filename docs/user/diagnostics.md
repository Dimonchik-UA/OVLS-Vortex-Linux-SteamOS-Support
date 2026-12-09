# Diagnostics

If OVLS is not working as expected, use these tools to diagnose the problem.

## Verify your installation

Run:

```bash
bash install.sh verify
```

This checks:

- **Prefix**: the selected prefix is accessible and contains Vortex.exe
- **OVLS version**: the version of the installed OVLS copy (`unknown` if unavailable)
- **Code copy**: all OVLS files are present and unchanged (verified against `MANIFEST.sha256`)
- **Shortcuts**: all OVLS desktop shortcuts exist and point to the correct files
- **Extension**: the Vortex Extension is installed in your prefix
- **Vortex uninstall key**: the Vortex uninstall key in the prefix is present and correct
- **NXM handler**: the `nxm://` protocol handler is registered correctly
- **Steam non-Steam shortcut**: for Steam prefixes, whether the existing Vortex shortcut was integrated; `skipped` means no matching shortcut was found, `attention_required` means the file could not be integrated or parsed. A pending restore is retried by Install / Update, not by Verify. A running Steam is handled before Install / Update: waiting too long cancels the whole operation.
- **Steam Library artwork**: for Steam prefixes, whether the four appid-prefixed PNGs are present in that Steam user's `config/grid/`; reported as `skipped` when no matching shortcut exists or the artwork is not installed/available, or `attention_required` when the artwork cannot be read
- **Heroic shortcut**: for Heroic prefixes, whether the existing Heroic sideload Vortex entry is integrated; reported as not applicable for non-Heroic prefixes
- **Lutris entry and pre-launch hook**: for Lutris prefixes, whether the existing Lutris entry and the OVLS pre-launch hook are integrated; reported as not applicable unless the prefix is Lutris-managed
- **Bottles entry, artwork, pre-launch hook and environment**: for Bottles prefixes, whether the existing Bottles entry and its managed fields (visible name, cover, and for classic bottles the pre-launch hook and globalization environment variable) are integrated; reported as not applicable for non-Bottles prefixes
- **Discovery data**: the Heroic, Lutris and Bottles discovery snapshots (`heroic_discovery_snapshot`, `lutris_discovery_snapshot`, `bottles_discovery_snapshot`) are refreshed during verify, and for Steam prefixes standalone Epic/Minigalaxy managed discovery data (`epic_managed_discovery`, `minigalaxy_managed_discovery`) is synced when applicable. The graphical Verify also lists the Bottles discovery snapshot, pre-launch hook and globalization environment statuses for a Bottles prefix
- **Steam library**: checked by verification and included in command-line JSON (`installation.steam_library`); not shown as a separate line in the graphical installer or OVLS Manager

For most problems, run **🔄 Install / Update** from OVLS Manager or `bash install.sh update` to repair the installation. This is **not** guaranteed for the Extension `host.json` states described below.

## Check your prefix

OVLS Manager includes a prefix check as part of **🔄 Install / Update** and **🩺 Verify**. It verifies:

- The prefix directory exists
- The prefix contains `pfx/drive_c/users` (a valid Proton prefix structure)
- `Vortex.exe` exists at `pfx/drive_c/Program Files/Vortex/Vortex.exe`

A classic Bottles bottle is the exception: it keeps `drive_c` directly at the bottle root (no `pfx/`) and is accepted when Bottles owns the prefix.

If any check fails, OVLS Manager will show an error message explaining what is wrong.

## Extension `host.json` states

`verify` reports the Extension state as one of the following. The three exceptional `host.json` states — `stale_host`, `invalid_host_file`, and `host_map_unrepairable` — are **not** repaired by Install / Update; OVLS leaves the existing file untouched and shows an attention message instead of "Components updated". The `host_map_issues` value is a count of damaged volume entries, not a separate state.

| State | Meaning | What to do |
|-------|---------|------------|
| `unchanged` | Installed Extension and `host.json` match the generated files. | Nothing. |
| `not_installed` | The Extension directory is missing in the prefix. | Run Install / Update. |
| `invalid_target` | The Extension path is a symlink or not a directory. | Inspect it; OVLS will not replace or delete it. |
| `invalid_managed_file` | A discovery snapshot is a symlink or not a regular file. | Inspect it; OVLS will not replace or delete it. |
| `drifted` / `missing_files` | A managed file differs from the generated version. | Run Install / Update; it rewrites only OVLS-owned files. |
| `host_map_issues` | Count of damaged entries in the saved v2 `volumes` map. Non-zero means at least one saved volume was invalid and was not reused. | Run Install / Update; valid volumes are kept and the damaged entries are rebuilt when Steam libraries are available. |
| `stale_host` | `host.json` exists but the prefix `z:` drive mapping (`pfx/dosdevices/z:`) is missing, so OVLS cannot describe host paths. | Restore the `z:` drive mapping in the prefix, then verify again. Install / Update will not overwrite or delete the existing file. Do not remove `host.json` unless you intend to lose the staging fix. |
| `invalid_host_file` | `host.json` is a directory or symlink instead of a regular file. | Remove or rename that object yourself after inspecting it. OVLS will not replace or delete it, and uninstall will skip it. |
| `host_map_unrepairable` | The installed v2 `volumes` map is damaged and cannot be rebuilt safely. A valid v2 map is preserved unchanged when Steam libraries are temporarily unavailable. | Repair or restore the Steam library registration, then verify again. OVLS will not downgrade the file to v1 or destroy the damage information. |

A valid v1 `host.json` (only `modsRoot`) is still supported. Install / Update may upgrade it to v2 when additional Steam libraries are registered, and may rewrite it in canonical form even when no v2 map is generated, so byte-for-byte preservation is not guaranteed for v1. Byte-for-byte preservation applies to a fully valid v2 map when the Steam root is temporarily unavailable. Structural damage to a v2 map is counted even when `z:` is missing, although `stale_host` remains the reported status in that case.

## Diagnostic logs

OVLS writes logs to the following locations:

| Log | Location | What it contains |
|-----|----------|------------------|
| Vortex log | `<prefix>/pfx/drive_c/users/<user>/AppData/Roaming/Vortex/vortex.log` (classic Bottles bottles: `<bottle>/drive_c/users/<user>/…`) | Vortex application log; OVLS extension lines start with `OVLS9` |
| OVLS launch log | `$XDG_STATE_HOME/ovls/launch.log` (typically `~/.local/state/ovls/launch.log`) | Vortex launch and Proton output |
| OVLS NXM log | `$XDG_DATA_HOME/ovls/nxm.log` (typically `~/.local/share/ovls/nxm.log`) | Vortex output for `nxm://` links |
| OVLS NXM direct log | `$XDG_DATA_HOME/ovls/nxm-direct.log` | Output of the direct NXM fallback launch for Heroic/Lutris/Bottles; overwritten on each launch, no rotated copies |
| Heroic discovery watcher log | `$XDG_STATE_HOME/ovls/refresh-heroic-discovery-<hash>.log` (typically `~/.local/state/ovls/refresh-heroic-discovery-<hash>.log`) | Diagnostics for the Heroic discovery watcher (single-run refresh loop while Vortex runs for a Heroic prefix) |
| Heroic discovery watcher lock | `$XDG_STATE_HOME/ovls/refresh-heroic-discovery-<hash>.lock` (same directory) | Per-prefix single-instance lock for the watcher |
| Lutris discovery watcher log/lock | `$XDG_STATE_HOME/ovls/refresh-lutris-discovery-<hash>.log` / `.lock` | Same diagnostics and single-instance lock for the Lutris discovery watcher |
| Bottles discovery watcher log/lock | `$XDG_STATE_HOME/ovls/refresh-bottles-discovery-<hash>.log` / `.lock` | Same diagnostics and single-instance lock for the Bottles discovery watcher |
| Epic discovery watcher log/lock | `$XDG_STATE_HOME/ovls/refresh-epic-discovery-<hash>.log` / `.lock` | Same diagnostics and single-instance lock for the standalone Epic discovery watcher (Steam prefixes only) |
| Minigalaxy discovery watcher log/lock | `$XDG_STATE_HOME/ovls/refresh-minigalaxy-discovery-<hash>.log` / `.lock` | Same diagnostics and single-instance lock for the standalone Minigalaxy discovery watcher (Steam prefixes only) |
| Watcher launch log | `$XDG_STATE_HOME/ovls/watcher-launch.log` | Output of the managed pre-launch refresher script (trimmed in place when it grows past 512 KB) |
| OVLS package log | `$XDG_DATA_HOME/ovls/ovls/ovls.log` (default `~/.local/share/ovls/ovls/ovls.log` when `XDG_DATA_HOME` is unset) | OVLS package manager log (currently no records) |

The OVLS launch and NXM logs are limited to 1 MB each, with two rotated copies (`launch.log.1`, `launch.log.2`, and the same for `nxm.log`). The Heroic, Lutris, Bottles, Epic and Minigalaxy discovery watcher logs are bounded (trimmed in place when they grow past 512 KB, keeping the last 128 KB). Older output is discarded automatically. Uninstall removes OVLS launch/NXM logs and their rotated copies, and also removes owned watcher files for all five discovery integrations (`refresh-heroic-discovery-*.log/.lock`, `refresh-lutris-discovery-*.log/.lock`, `refresh-bottles-discovery-*.log/.lock`, `refresh-epic-discovery-*.log/.lock`, `refresh-minigalaxy-discovery-*.log/.lock`, watcher temp leftovers, and `watcher-launch.log*`) from the OVLS state directory.

## Common problems and solutions

### Vortex window: double window controls, white band, shift, cursor offset

Observed on Proton 11.0, Proton Hotfix, and Proton Experimental in SteamOS Desktop Mode (KDE Plasma):

- KDE Plasma shows its window buttons; Vortex also shows its Windows-style buttons (both present, Vortex buttons mostly hidden under the white band at the top).
- White band at the top of the window.
- Vortex interface visually shifted downward.
- Cursor position does not match click coordinates (click registers below visible cursor).

**Solution:** Select DW-Proton or Proton-GE in Steam for the Vortex shortcut. For a direct `ovls.py launch` call, you can instead pass `--proton /path/to/proton`; the desktop shortcut and Manager do not accept that option. OVLS honours your selection; these variants did not show the issue in testing. The cause is not determined.

### "Mods can't be deployed."

This means your staging folder is on a different filesystem volume than your game; under Proton the Wine drive letters can be the same. **Solution:** Use the OVLS "Move staging folder" button in Vortex, or manually set your staging folder to the target volume for your Steam library.

### Vortex.exe not found in prefix

OVLS could not find `Vortex.exe` at `pfx/drive_c/Program Files/Vortex/Vortex.exe` in your selected prefix. OVLS accepts a prefix from the config, a known location, the Steam `compatdata/*` scan in Native and Flatpak Steam roots and in mounted additional libraries, Heroic configuration, Lutris installations or Bottles installations only when both `pfx/drive_c/users/` and `Vortex.exe` are present — except a classic Bottles bottle, which keeps `drive_c` at the bottle root and is accepted when Bottles owns it. If nothing is found, Install offers a directory chooser; **📂 Select Vortex prefix (pfx)** always opens it. **Solution:** Install the official Vortex by adding `vortex-setup-*.exe` as a non-Steam game and running it once with a Proton compatibility tool (DW-Proton or GE-Proton are recommended, but not required), or pass `--prefix /path/to/compatdata` explicitly. If another valid prefix is already installed, open **📂 Select Vortex prefix (pfx)** and select its directory manually. **📂 Select Vortex prefix (pfx)** opens a system dialog for manual directory selection and does not use the automatic list of found prefixes.

### Heroic Epic / GOG games are not detected in Vortex

If a Heroic Epic or GOG game is not shown in Vortex as expected, run **🔄 Install / Update** from OVLS Manager or `bash install.sh update` to refresh discovery again. Vortex also needs a matching game extension for that title (it can be installed later). When reporting an issue, do not share personal file paths or secrets from logs unless necessary.

### Lutris GOG / Epic games are not detected in Vortex

If a Lutris GOG or Epic game is not shown in Vortex as expected, run **🔄 Install / Update** from OVLS Manager or `bash install.sh update` to refresh discovery again. Vortex also needs a matching game extension for that title (it can be installed later). Check the Lutris discovery watcher log (`refresh-lutris-discovery-*` in the OVLS state directory) for skipped entries and their reasons. When reporting an issue, do not share personal file paths or secrets from logs unless necessary.

### Bottles games are not detected in Vortex

If a game installed through Bottles is not shown in Vortex as expected, run **🔄 Install / Update** from OVLS Manager or `bash install.sh update` to refresh discovery again. Vortex also needs a matching game extension for that title (it can be installed later). Check the Bottles discovery watcher log (`refresh-bottles-discovery-*` in the OVLS state directory) for skipped entries and their reasons. When reporting an issue, do not share personal file paths or secrets from logs unless necessary.

### Standalone Epic / Minigalaxy games are not detected in Vortex

Standalone Epic Games Launcher and Minigalaxy discovery runs only for a Steam-managed Vortex prefix; for Heroic, Lutris or Bottles prefixes it is skipped by design. For a Steam prefix, run **🔄 Install / Update** to resync the managed discovery data, and check the relevant watcher log (`refresh-epic-discovery-*` or `refresh-minigalaxy-discovery-*`). A missing or unreadable standalone client never deletes managed records, so stale entries can remain until the client is readable again. Vortex also needs a matching Epic/GOG game extension for the title.

### NXM links do not open in Vortex

If **🩺 Verify** reports the NXM handler as not `ok`, run **🔄 Install / Update** from OVLS Manager or `bash install.sh install --prefix <your-prefix>` to re-register it. Re-registration fixes handler registration only.

If the handler is already `ok` in SteamOS Game Mode, this is not a registration problem: NXM delivery is verified only when Vortex is already open, and delivery with Vortex closed or window visibility is not guaranteed. See [Known limitations](limitations.md).

### OVLS Manager will not open

OVLS Manager requires kdialog or zenity for graphical dialogs. If neither is installed, use the command line instead:

```bash
bash install.sh install --prefix /path/to/your/prefix
bash install.sh verify --prefix /path/to/your/prefix
bash install.sh uninstall --prefix /path/to/your/prefix
```

### No Proton found

OVLS could not find any Proton installation. **Solution:** Install a Proton compatibility tool through Steam (DW-Proton or Proton-GE is recommended), select it for the Vortex shortcut, then re-run the installer.

## Input limitations in SteamOS Desktop Mode (KDE Plasma)

The following input issues have been observed in SteamOS Desktop Mode (KDE Plasma). They are distinct from the window rendering issues above.

### Keyboard focus and text input not working

- Text input does not work correctly in any Vortex input field.
- Not limited to search or profile renaming.
- No workaround available in OVLS.

### Touch input not working

- Touch input does not work correctly in any Vortex input field.
- Not limited to search or profile renaming.
- No workaround available in OVLS.

### Controller input

- R2/L2 triggers work via SteamOS input handling.
- Other controller interactions with Vortex UI have not been fully tested.

### Notes on input issues

- OVLS launches Vortex using standard `proton run vortex.exe` and does not implement custom input handling.
- The cause is suspected to involve Wine/Proton and Electron interaction, but has not been proven.
- No fix is promised via Proton updates, Steam launch parameters, or OVLS updates.
