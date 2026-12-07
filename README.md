![OVLS preview](docs/assets/ovls-preview.png)

# OVLS — Linux Support for Official Vortex

Vortex is a mod manager for PC games developed by Nexus Mods. OVLS (Vortex Linux Support) is an independent external layer that enables the official Windows version of Vortex to run on Linux (tested on SteamOS) through Proton/Wine, without modifying Vortex itself.

Repository: https://github.com/Dimonchik-UA/Vortex-Linux-Support

## What OVLS does

OVLS is not Vortex, and it does not change the official Vortex application files. Installation does not edit Vortex user settings; the bundled Extension can write `settings.mods.installPath[gameId]` only when the user accepts its `Move staging folder` notification. It is a separate, installable layer that adds Linux integration around the official Vortex application and its own Extension.

- **Prefix detection and launcher selection**: detects supported Vortex prefixes in Steam libraries, in Heroic Games Launcher configuration, and in Lutris installations (native and Flatpak). A single prefix is selected automatically; if several are found and none is already selected, OVLS asks you to choose. For Steam prefixes it uses the Proton tool selected in Steam (or the one recorded in the prefix), for Heroic prefixes the runner configured in Heroic, and for Lutris prefixes the Wine/Proton runner configured in Lutris. See [Usage](docs/user/usage.md#prefix-detection) for the full resolution order.
- **Heroic and Lutris game discovery**: OVLS reads Heroic and Lutris configuration read-only (Heroic: GOG, Epic/Legendary, Amazon/Nile and sideload entries; Lutris: `pga.db` and game YAML) and helps Vortex discover supported games from their **Epic and GOG** libraries through Vortex's native discovery system. Safe matches are applied by the Extension through the Vortex API, and discovery data is refreshed during install/verify/launch and while Vortex runs. Amazon/Nile are listed only as read-only configuration sources, not as part of this integration.
- **Vortex desktop entry** (`ovls-vortex.desktop`): placed in the applications menu and on the desktop, but it is **not a supported way to launch Vortex** (it did not start Vortex in testing). Launch Vortex from the entry of the launcher that owns the prefix: the Steam non-Steam shortcut (`Vortex (OVLS)`) for a Steam prefix, the Heroic sideload entry for a Heroic prefix, or the Lutris entry for a Lutris prefix. No specific Proton version is required. See [Launching Vortex](docs/user/usage.md#launching-vortex).
- **OVLS Manager** (`ovls-manager.desktop`): installs or updates the OVLS Extension in the selected Vortex prefix and registers the NXM handler and desktop shortcuts in your user XDG directories; also handles verify, uninstall, and prefix selection. Name: `OVLS Manager`. Comment: `OVLS Manager (Official Vortex Linux Support)`. Installed in the applications menu only. Categories: `Utility;`.
- **NXM handler** (`ovls-nxm.desktop`): registers the `nxm://` protocol handler so that “Download with Vortex” buttons on Nexus Mods can be passed to Vortex. For a Steam prefix it starts Vortex through Proton; for a Heroic prefix it uses the Heroic NXM handoff when Vortex is already running and the Heroic protocol handler when Vortex is not running; for a Lutris prefix it writes the NXM handoff when Vortex is already running and otherwise starts Vortex through the Lutris runner. Name: `OVLS NXM Handler`. Installed as a hidden protocol-handler entry (`NoDisplay=true`), not shown as a regular application. Categories: `Game;`. Game Mode support is only partially verified; see [Known limitations](docs/user/limitations.md).
- **Steam, Heroic and Lutris integration and safe restore**: OVLS changes only its own integration points — Steam shortcut fields and Library artwork, the existing Heroic sideload entry, or the existing Lutris entry (executable, visible name, artwork and its database flags, pre-launch hook) — and keeps an immutable baseline. Uninstall restores only those OVLS-managed items; user-changed fields and artwork are kept and reported. Vortex, its prefix, mods, staging and settings are never removed or rolled back. See [Installation](docs/user/installation.md) and [Usage](docs/user/usage.md).

The OVLS Manager appears in the Utility category of your application menu.

### How OVLS works

OVLS uses a **hybrid architecture**:

- **External Linux Support**: a Python-based component that handles Steam, Heroic and Lutris detection, Proton/runner selection, prefix/filesystem/NXM tasks and desktop integration outside of Vortex.
- **Vortex Extension**: a small extension loaded inside the official Vortex that handles operations requiring Vortex context (state reading, deployment-failure notifications, staging-path updates, and Heroic/Lutris discovery snapshot apply).

The two components do not communicate directly: the Extension runs inside Vortex and acts only through the Vortex API.

The official Vortex application files are never modified. OVLS adds its own Extension (including generated `host.json`), desktop shortcuts, an NXM handler, and launch/integration automation around it; uninstall removes the OVLS-owned components.

## Requirements

- **SteamOS 3.x, Desktop Mode (KDE Plasma)** — the tested environment; other Linux distributions are not verified
- **SteamOS Game Mode** — partially verified; see [Known limitations](docs/user/limitations.md)
- **Official Vortex** installed in a Wine/Proton prefix managed by at least one launcher:
  - **Steam** (optional) with a non-Steam shortcut for the Vortex prefix;
  - **Heroic Games Launcher** (optional, native or Flatpak) with a Vortex sideload entry;
  - **Lutris** (optional, native or Flatpak) with a game entry containing Vortex.
- **A Wine/Proton runner for that prefix**, provided by the launcher: Steam uses the Proton tool selected in Steam (or recorded in the prefix); Heroic and Lutris use the runner configured in them.
- **DW-Proton Latest** and **Proton-GE Latest** — recommended Proton builds for Steam prefixes, not required
- **Python 3** — required; no additional Python packages are needed
- **kdialog or zenity** — required for graphical dialogs; CLI works without them

Steam is not required for OVLS itself. Recommended Proton builds are used only as a fallback when neither Steam nor the prefix records a tool selected by the user. OVLS does not require root access.

### Compatibility limits

- OVLS does not guarantee compatibility with all games or all versions of Vortex; see [Known limitations](docs/user/limitations.md).
- Mod deployment requires the staging folder and the game to be on the same filesystem volume; matching Wine drive letters under Proton are not sufficient.
- OVLS can generate staging targets for games in additional Steam libraries, but an automatic staging move on a physical SD card has not been verified in a live Vortex session. See [Staging folder](docs/user/staging.md) and [Known limitations](docs/user/limitations.md).

### Observed input limitations in SteamOS Desktop Mode (KDE Plasma)

Some Proton versions show window-rendering and cursor-offset issues, and text/touch input in Vortex fields is unreliable; OVLS has no workaround for these. See [Known limitations](docs/user/limitations.md) and [Diagnostics](docs/user/diagnostics.md) for the details.

## Installation

OVLS is distributed as a standalone installer folder (`OVLS Installer`). Download `OVLS-Installer.tar.gz` and `SHA256SUMS` from the [latest release](https://github.com/Dimonchik-UA/Vortex-Linux-Support/releases/latest), verify the archive (`sha256sum -c SHA256SUMS`), extract it and copy the folder anywhere. Keep `OVLS Installer.desktop`, `install.sh`, and the `ovls/` directory together.

Open the folder and double-click `OVLS Installer.desktop` (on SteamOS/KDE choose **Trust and Launch** if asked), then choose **Install / Update** in the graphical installer. Alternatively, run from a terminal in that folder:

```bash
bash install.sh
```

Do not run the installer from inside the source checkout unless you are developing OVLS. See the [installation instructions](docs/user/installation.md) for prefix selection, CLI commands, verification and the full release download procedure; the [installer package readme](installer/README.md) covers the package itself.

## Documentation

- **User documentation**: [Installation](docs/user/installation.md), [Usage](docs/user/usage.md), [NXM integration](docs/user/nxm.md), [Staging folder](docs/user/staging.md), [Supported environment](docs/user/environment.md), [Diagnostics](docs/user/diagnostics.md), [Known limitations](docs/user/limitations.md).
- **Developer documentation**: [Architecture](docs/developer/architecture.md), [Component design](docs/developer/component-design.md), [Error handling](docs/developer/error-handling.md), [Lifecycle](docs/developer/lifecycle.md).
- **GitHub sections**: [Releases](https://github.com/Dimonchik-UA/Vortex-Linux-Support/releases), [Issues](https://github.com/Dimonchik-UA/Vortex-Linux-Support/issues), [package README](installer/README.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to propose changes and report issues.

## License

OVLS source code is licensed under the MIT License. Copyright (c) 2026 Dimonchik-UA. The full license text is in the [LICENSE](LICENSE) file.

The MIT License covers the OVLS source code in this repository only. Vortex is a separate project by Nexus Mods and is distributed under its own terms — it is not part of this repository and is not licensed under the MIT License. Any third-party components, if present, remain under their own licenses.
