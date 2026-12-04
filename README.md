![OVLS preview](docs/assets/ovls-preview.png)

# OVLS — Linux Support for Official Vortex

Vortex is a mod manager for PC games developed by Nexus Mods. OVLS (Vortex Linux Support) is an independent external layer that enables the official Windows version of Vortex to run on Linux (including SteamOS) through Proton/Wine, without modifying Vortex itself.

Repository: https://github.com/Dimonchik-UA/Vortex-Linux-Support

## What OVLS does

OVLS is not Vortex, and it does not change the official Vortex application files. Installation does not edit Vortex user settings; the bundled Extension can write `settings.mods.installPath[gameId]` only when the user accepts its `Move staging folder` notification. It is a separate, installable layer that adds Linux integration around the official Vortex application and its own Extension.

- **Prefix detection and launcher selection**: detects supported Vortex prefixes in Steam libraries and in Heroic Games Launcher configuration (native and Flatpak). If exactly one supported prefix is found, OVLS selects it automatically regardless of source (Steam or Heroic). If several prefixes are found, OVLS asks the user to choose the required prefix. For Steam prefixes OVLS resolves Proton (Steam selection first, then the tool recorded in the prefix when installed, otherwise a recommended installed Proton). For Heroic prefixes OVLS uses the runner configured in Heroic.
- **Heroic game discovery**: reads Heroic library/configuration read-only (including GOG, Epic/Legendary, Amazon/Nile and sideload entries) and builds a Heroic discovery snapshot for the Vortex Extension. The Extension applies safe matches through the Vortex API; OVLS can refresh the snapshot on install/verify/launch and, for Heroic prefixes, through a managed Heroic hook/watcher while Vortex is running.
- **Vortex desktop entry** (`ovls-vortex.desktop`): created in the applications menu **and** on the desktop (Name: `Vortex`, Comment: `Official Vortex on Linux`, Categories: `Game;`). It is **not a supported way to launch Vortex**: in testing it did not start Vortex, and the cause was not investigated. The supported launch path is the existing Steam non-Steam shortcut for the Vortex prefix (`Vortex (OVLS)`), which runs `~/.local/share/ovls/bin/ovls-vortex`. The Steam launcher script resolves Proton for the selected prefix: first the compatibility tool from Steam's `config/config.vdf → CompatToolMapping`, then — if there is no entry for that appid — the tool recorded in `compatdata/<appid>/config_info` (accepted only when installed). Only when neither source yields an installed tool does it prefer a recommended tool (DW-Proton or Proton-GE), then any other installed Proton. No specific Proton version is required; select the tool in Steam. `--proton` is an explicit override only for direct `ovls.py launch` and `ovls.py nxm` calls — the Steam shortcut, Manager and `install.sh` do not accept it. Proton-GE and DW-Proton Latest did not show window issues in testing; Proton 11.0, Hotfix, and Experimental did. See [Launching Vortex](docs/user/usage.md#launching-vortex).
- **OVLS Manager** (`ovls-manager.desktop`): installs or updates the OVLS Extension in the selected Vortex prefix and registers the NXM handler and desktop shortcuts in your user XDG directories; also handles verify, uninstall, and prefix selection. Name: `OVLS Manager`. Comment: `OVLS Manager (Official Vortex Linux Support)`. Installed in the applications menu only. Categories: `Utility;`.
- **NXM handler** (`ovls-nxm.desktop`): registers the `nxm://` protocol handler so that “Download with Vortex” buttons on Nexus Mods can be passed to Vortex. For a Steam prefix it starts Vortex through Proton; for a Heroic prefix it uses the Heroic NXM handoff when Vortex is already running and the Heroic protocol handler when Vortex is not running. Name: `OVLS NXM Handler`. Installed as a hidden protocol-handler entry (`NoDisplay=true`), not shown as a regular application. Categories: `Game;`. Game Mode support is only partially verified; see [Known limitations](docs/user/limitations.md).
- **Steam/Heroic integration and safe restore**: for a Steam prefix, OVLS stores an immutable baseline of the four shortcut fields and four Library artwork files it changes, then restores only those items on Uninstall after Steam closes. For a Heroic prefix, OVLS updates the existing Heroic sideload Vortex entry (executable/title/artwork and managed hook) and restores only OVLS-managed fields on Uninstall. User-changed fields/artwork are kept and reported; Vortex, its prefix, mods, staging and settings are not removed or rolled back. See [Installation](docs/user/installation.md) and [Usage](docs/user/usage.md).

The OVLS Manager appears in the `Utility;` category of your application menu.

### How OVLS works

OVLS uses a **hybrid architecture**:

- **External Linux Support**: a Python-based component that handles Steam/Heroic detection, Proton/runner selection, prefix/filesystem/NXM tasks and desktop integration outside of Vortex.
- **Vortex Extension**: a small extension loaded inside the official Vortex that handles operations requiring Vortex context (state reading, deployment-failure notifications, staging-path updates, and Heroic discovery snapshot apply).

The two components have no IPC channel; the Extension acts only through the Vortex API.

The official Vortex application files are never modified. OVLS adds its own Extension (including generated `host.json`), desktop shortcuts, an NXM handler, and launch/integration automation around it; uninstall removes the OVLS-owned components.

## Requirements

OVLS has been tested on:

- **SteamOS 3.x, Desktop Mode (KDE Plasma)** — supported
- **SteamOS Game Mode** — partially verified: with Vortex already open, NXM links reach Vortex, mods download, and text input in Vortex fields works. Closed-Vortex delivery and window visibility are not guaranteed. See [Known limitations](docs/user/limitations.md).
- **DW-Proton Latest** — normal in testing, recommended for use with OVLS
- **Proton-GE Latest** — normal in testing, recommended for use with OVLS (case-insensitive name match: starts with `GE-Proton` or contains `Proton-GE`)
- **Proton 11.0** — window display and cursor offset issues observed in testing
- **Proton Hotfix** — window display and cursor offset issues observed in testing
- **Proton Experimental** — window display and cursor offset issues observed in testing
- **Python 3** — required
- **kdialog or zenity** — required for graphical dialogs; CLI works without them

Both DW-Proton Latest and Proton-GE Latest are recommended for use with OVLS; both worked normally with Vortex in our tests. These are compatibility recommendations, not requirements. They are preferred only as a fallback when neither Steam nor the prefix records an installed tool; a tool selected by the user is never replaced.

OVLS does not require root access.

### Compatibility limits

- OVLS does not guarantee compatibility with all games or all versions of Vortex; see [Known limitations](docs/user/limitations.md).
- Mod deployment requires the staging folder and the game to be on the same filesystem volume; matching Wine drive letters under Proton are not sufficient.
- OVLS can generate staging targets for games in additional Steam libraries, but an automatic staging move on a physical SD card has not been verified in a live Vortex session. See [Staging folder](docs/user/staging.md) and [Known limitations](docs/user/limitations.md).

### Observed input limitations in SteamOS Desktop Mode (KDE Plasma)

In SteamOS Desktop Mode (KDE Plasma), the following input limitations have been observed:

| Category | Observation |
|----------|-------------|
| **Window rendering / mouse** | On Proton 11.0, Hotfix, Experimental: double window controls, white band, interface shift, cursor-click offset. Not observed on Proton-GE Latest / DW-Proton Latest. |
| **Keyboard focus & text input** | Does not work correctly in any Vortex text input field. Not limited to search/profile rename. No workaround in OVLS. |
| **Touch input** | Does not work correctly in any Vortex text input field. Not limited to search/profile rename. No workaround in OVLS. |
| **Controller** | R2/L2 work via SteamOS input handling. Other controller interactions not fully tested. |

OVLS launches Vortex using standard `proton run vortex.exe` and does not implement custom input handling. The root cause (suspected Wine/Proton–Electron interaction) has not been proven. No fix is promised via Proton updates, Steam launch parameters, or OVLS updates.

## Installation

OVLS is distributed as a standalone installer folder (`OVLS Installer`). Obtain the built package, copy it to any location, and run `install.sh`. Keep `OVLS Installer.desktop`, `install.sh`, and the `ovls/` directory together in the same folder. See [installation instructions](docs/user/installation.md) and the [installer package readme](installer/README.md).

Do not run the installer from inside the source checkout unless you are developing OVLS. The standalone package is the supported distribution format.

To run the installer graphically, double-click `OVLS Installer.desktop` inside the package folder. On SteamOS/KDE, if the shortcut is marked as untrusted, select **Trust and Launch**. If graphical launch is unavailable, open a terminal in the package folder and run:

```bash
bash install.sh
```

Command-line use:

```bash
bash install.sh install --prefix /path/to/prefix
bash install.sh update --prefix /path/to/prefix
bash install.sh verify --prefix /path/to/prefix
bash install.sh uninstall --prefix /path/to/prefix
```

Without `--prefix`, OVLS uses the remembered prefix or detects supported Vortex prefixes in Steam libraries and Heroic configuration. If exactly one supported prefix is found, OVLS selects it automatically regardless of source (Steam or Heroic). If several prefixes are found, select the required prefix in the UI or pass `--prefix` explicitly in the CLI.

## Downloading and running the installer from GitHub Releases

1. Open the project releases page: https://github.com/Dimonchik-UA/Vortex-Linux-Support/releases
2. Download both release files:
   - `OVLS-Installer.tar.gz`
   - `SHA256SUMS`
3. Before running the installer, verify the archive integrity using `SHA256SUMS` (it contains the expected SHA-256 checksum for `OVLS-Installer.tar.gz`). For example, from the directory where both files are located:
   ```bash
   sha256sum -c SHA256SUMS
   ```
4. Extract `OVLS-Installer.tar.gz`. The archive contains the `OVLS Installer` folder.
5. Open the extracted `OVLS Installer` folder.
6. To run the installer graphically, double-click `OVLS Installer.desktop` inside that folder. On SteamOS/KDE, if the shortcut is marked as untrusted, select **Trust and Launch** (as documented in `installer/README.md`). Keep `OVLS Installer.desktop`, `install.sh`, and the `ovls/` directory together in the same folder.
7. If graphical launch is unavailable, open a terminal in the extracted `OVLS Installer` folder and run:
   ```bash
   bash install.sh
   ```
   (This is the documented package entry point; without arguments it starts the graphical installer UI when available. See `installer/README.md` and `installer/install.sh` for details and CLI options such as `install`, `update`, `verify`, and `uninstall`.)

## Documentation

- **User documentation**: [Installation](docs/user/installation.md), [Usage](docs/user/usage.md), [NXM integration](docs/user/nxm.md), [Staging folder](docs/user/staging.md), [Supported environment](docs/user/environment.md), [Diagnostics](docs/user/diagnostics.md), [Known limitations](docs/user/limitations.md).
- **Developer documentation**: [Architecture](docs/developer/architecture.md), [Component design](docs/developer/component-design.md), [Error handling](docs/developer/error-handling.md), [Lifecycle](docs/developer/lifecycle.md).
- **GitHub sections**: [Releases](https://github.com/Dimonchik-UA/Vortex-Linux-Support/releases), [Issues](https://github.com/Dimonchik-UA/Vortex-Linux-Support/issues), [package README](installer/README.md).

## Contributing

See `CONTRIBUTING.md` for how to propose changes and report issues.

## License

OVLS source code is licensed under the MIT License. Copyright (c) 2026 Dimonchik-UA. The full license text is in the `LICENSE` file.

The MIT License covers the OVLS source code in this repository only. Vortex is a separate project by Nexus Mods and is distributed under its own terms — it is not part of this repository and is not licensed under the MIT License. Any third-party components, if present, remain under their own licenses.
