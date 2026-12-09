![OVLS preview](docs/assets/ovls-preview.png)

# OVLS — Linux Support for Official Vortex

Vortex is a mod manager for PC games developed by Nexus Mods. OVLS (Vortex Linux Support) is an independent compatibility layer that lets the official Windows version of Vortex run on Linux through Proton/Wine, without modifying Vortex itself. OVLS targets Linux generally; its verified environment is SteamOS 3.x in Desktop Mode (KDE Plasma), and other Linux distributions are not verified.

Repository: https://github.com/Dimonchik-UA/OVLS-Vortex-Linux-SteamOS-Support

## What OVLS does

OVLS is not Vortex, and it does not change the official Vortex application files. Installation does not edit Vortex user settings; the bundled Extension changes the staging setting only when you accept its `Move staging folder` notification. It is a separate, installable compatibility layer that adds Linux integration around the official Vortex application and its own Extension.

- **Prefix detection and launcher selection**: finds your Vortex prefix in Steam (Native and Flatpak), Heroic, Lutris or Bottles (native or Flatpak where applicable) and launches it with the Proton/Wine runner that launcher provides. If one prefix is found it is selected automatically; if several are found and none is selected yet, OVLS asks you to choose. See [Usage](docs/user/usage.md#prefix-detection) for details.
- **Heroic, Lutris and Bottles game discovery**: OVLS reads these launchers' game libraries read-only and helps Vortex discover their **Epic and GOG** games through Vortex's native discovery, refreshed during install/verify/launch and while Vortex runs. Amazon/Nile entries are read as Heroic configuration sources only and are not part of this integration.
- **Standalone Epic and Minigalaxy discovery**: for a Steam-managed Vortex prefix only, OVLS also detects games from standalone Epic Games Launcher and Minigalaxy (GOG) installations and makes them available to Vortex's native Epic/GOG discovery. These clients are detection sources only; they do not manage a Vortex prefix.
- **Desktop entry** (`ovls-vortex.desktop`): present in the applications menu and on the desktop, but not the supported way to launch Vortex. Launch Vortex from the owning launcher's entry instead — the Steam shortcut `Vortex (OVLS)`, the Heroic sideload entry, the Lutris entry, or the Bottles entry `Vortex (OVLS)`. No specific Proton version is required. See [Launching Vortex](docs/user/usage.md#launching-vortex).
- **OVLS Manager** (`ovls-manager.desktop`): installs and updates OVLS in the selected prefix, verifies the installation, shows paths and opens folders (**📁 Paths & Folders** — prefix, game/mod and download folders; it does not move games or mods), and uninstalls OVLS. **📂 Select Vortex prefix (pfx)** switches OVLS to another prefix: after you confirm, OVLS reinstalls into the new prefix, restoring the previous one if that fails. The Manager also registers the NXM handler and desktop shortcuts and appears in the applications menu.
- **NXM handler** (`ovls-nxm.desktop`): registers the `nxm://` handler so that “Download with Vortex” links from Nexus Mods are passed to Vortex through the launcher that owns your prefix. Game Mode support is only partially verified; see [Known limitations](docs/user/limitations.md).
- **Steam, Heroic, Lutris and Bottles integration and safe restore**: OVLS adjusts only its own entries in the launcher that owns your prefix and keeps a baseline for them. Uninstall restores those managed items; anything you changed yourself is kept and reported. Vortex, its prefix, mods, staging and settings are never removed. See [Installation](docs/user/installation.md) and [Usage](docs/user/usage.md).

### How OVLS works

OVLS uses a **hybrid architecture**:

- **External Linux Support**: a Python-based component that handles Steam, Heroic, Lutris and Bottles detection, Proton/runner selection, prefix/filesystem/NXM tasks and desktop integration outside of Vortex.
- **Vortex Extension**: a small extension loaded inside the official Vortex that handles operations requiring Vortex context (state reading, deployment-failure notifications, staging-path updates, and Heroic/Lutris/Bottles discovery snapshot apply).

The two components do not communicate directly: the Extension runs inside Vortex and acts only through the Vortex API.

The official Vortex application files are never modified. OVLS adds its own Extension (including generated `host.json`), desktop shortcuts, an NXM handler, and launch/integration automation around it; uninstall removes the OVLS-owned components.

## Installation

OVLS is distributed as a standalone installer folder (`OVLS Installer`). Download `OVLS-Installer.tar.gz` and `SHA256SUMS` from the [latest release](https://github.com/Dimonchik-UA/OVLS-Vortex-Linux-SteamOS-Support/releases/latest), verify the archive (`sha256sum -c SHA256SUMS`), extract it and copy the folder anywhere. Keep `OVLS Installer.desktop`, `install.sh`, and the `ovls/` directory together.

Open the folder and double-click `OVLS Installer.desktop` (on SteamOS/KDE choose **Trust and Launch** if asked), then choose an action in the graphical installer: **🔄 Install / Update**, **🩺 Verify**, **❓ Help** (shows the package README), or **🗑️ Uninstall**. Alternatively, run from a terminal in that folder:

```bash
bash install.sh
```

Do not run the installer from inside the source checkout unless you are developing OVLS. See the [installation instructions](docs/user/installation.md) for prefix selection, CLI commands, verification and the full release download procedure; the [installer package readme](installer/README.md) covers the package itself.

## Requirements

- **Linux** — OVLS is for Linux; the verified environment is SteamOS 3.x in Desktop Mode (KDE Plasma). Other Linux distributions are not verified
- **SteamOS Game Mode** — partially verified; see [Known limitations](docs/user/limitations.md)
- **Official Vortex** installed in a Wine/Proton prefix managed by at least one launcher:
  - **Steam** (optional, Native or Flatpak) with a non-Steam shortcut for the Vortex prefix;
  - **Heroic Games Launcher** (optional, native or Flatpak) with a Vortex sideload entry;
  - **Lutris** (optional, native or Flatpak) with a game entry containing Vortex;
  - **Bottles** (optional, native or Flatpak) with a classic bottle or a UMU game entry containing Vortex.
- **A Wine/Proton runner for that prefix**, provided by the launcher: Steam uses the Proton tool selected in Steam (or recorded in the prefix); Heroic and Lutris use the runner configured in them; a Bottles prefix runs through the Bottles entry that owns it.
- **DW-Proton Latest** and **Proton-GE Latest** — recommended Proton builds for Steam prefixes, not required
- **Python 3** — required; no additional Python packages are needed
- **kdialog or zenity** — required for graphical dialogs; CLI works without them

Steam is not required for OVLS itself — nor are Heroic, Lutris or Bottles; OVLS needs the one launcher that manages your Vortex prefix. Recommended Proton builds are used only as a fallback when neither Steam nor the prefix records a tool selected by the user. OVLS does not require root access.

### Compatibility limits

- OVLS does not guarantee compatibility with all games or all versions of Vortex; see [Known limitations](docs/user/limitations.md).
- Mod deployment requires the staging folder and the game to be on the same filesystem volume; matching Wine drive letters under Proton are not sufficient.
- OVLS can generate staging targets for games in additional Steam libraries, but an automatic staging move on a physical SD card has not been verified in a live Vortex session. See [Staging folder](docs/user/staging.md) and [Known limitations](docs/user/limitations.md).

### Observed input limitations in SteamOS Desktop Mode (KDE Plasma)

Some Proton versions show window-rendering and cursor-offset issues, and text/touch input in Vortex fields is unreliable; OVLS has no workaround for these. See [Known limitations](docs/user/limitations.md) and [Diagnostics](docs/user/diagnostics.md) for the details.

## Documentation

- **User documentation**: [Installation](docs/user/installation.md), [Usage](docs/user/usage.md), [NXM integration](docs/user/nxm.md), [Staging folder](docs/user/staging.md), [Supported environment](docs/user/environment.md), [Diagnostics](docs/user/diagnostics.md), [Known limitations](docs/user/limitations.md).
- **Developer documentation**: [Architecture](docs/developer/architecture.md), [Component design](docs/developer/component-design.md), [Error handling](docs/developer/error-handling.md), [Lifecycle](docs/developer/lifecycle.md).
- **GitHub sections**: [Releases](https://github.com/Dimonchik-UA/OVLS-Vortex-Linux-SteamOS-Support/releases), [Issues](https://github.com/Dimonchik-UA/OVLS-Vortex-Linux-SteamOS-Support/issues), [package README](installer/README.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to propose changes and report issues.

## License

OVLS source code is licensed under the MIT License — see [LICENSE](LICENSE). Vortex is a separate Nexus Mods project under its own terms and is not covered by that license.
