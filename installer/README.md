# OVLS Installer — Standalone Package

OVLS runs the official Windows Vortex on SteamOS/Linux through Proton without changing Vortex itself. It adds a Vortex Extension, a Proton launcher, an `nxm://` handler and desktop integration, and helps Vortex discover supported Heroic Epic/GOG games.

## Install

1. Install official Vortex in a Proton prefix, then close Vortex and Steam.
2. Copy this whole `OVLS Installer` folder anywhere (for example `~/Downloads/OVLS`) and run `bash install.sh`, or double-click `OVLS Installer.desktop` and select **Trust and Launch** if KDE asks.
3. Choose **Install / Update** and, if several prefixes are found, select the Vortex prefix.

CLI: `bash install.sh install [--prefix PATH]`, `update`, `verify`, `uninstall`. Do not copy `install.sh` or the `.desktop` files without the `ovls/` folder. See the [full guide](https://github.com/Dimonchik-UA/Vortex-Linux-Support/blob/main/docs/user/installation.md).

After installation, launch Vortex from the Steam non-Steam shortcut `Vortex (OVLS)`. The `ovls-vortex.desktop` entry is not a supported launch path.

## Installer

`install.sh` starts the graphical installer with these actions:

- **Install / Update** — install OVLS and its Extension into the selected prefix.
- **Verify** — check the installed copy, prefix integration, shortcuts, Extension and NXM handler (`bash install.sh verify` prints JSON).
- **Help** — show this README.
- **Uninstall** — remove only OVLS-owned files and restore its own shortcut/artwork changes; Vortex, mods, settings and games are kept.

The package contains `install.sh`, two `.desktop` shortcuts, this README and the `ovls/` directory with the code, assets and Extension.

## OVLS Manager

`ovls-manager.desktop` (Applications menu) opens OVLS Manager for:

- **Install / Update** (including a GitHub Releases update check),
- **Select Vortex prefix**,
- **Verify**,
- **Paths & Folders**,
- **Uninstall**.

`ovls-nxm.desktop` registers the `nxm://` handler for “Download with Vortex” links.

## Requirements

SteamOS Desktop Mode (KDE Plasma), official Vortex in a Proton prefix, Python 3, and `kdialog` or `zenity` for dialogs (CLI works without them). DW-Proton Latest and Proton-GE Latest are recommended Proton builds, not required. Game Mode is only partially verified; see [Known limitations](https://github.com/Dimonchik-UA/Vortex-Linux-Support/blob/main/docs/user/limitations.md).

Repository: https://github.com/Dimonchik-UA/Vortex-Linux-Support
