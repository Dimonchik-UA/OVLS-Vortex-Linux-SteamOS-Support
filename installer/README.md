# OVLS Installer — Standalone Package

OVLS runs the official Windows Vortex on Linux through Proton/Wine without changing Vortex itself. It adds a Vortex Extension, a Proton launcher, an `nxm://` handler and desktop integration, and helps Vortex discover supported Epic/GOG games from Heroic, Lutris and Bottles — and, for a Steam-managed prefix, from standalone Epic Games Launcher and Minigalaxy installations.

## Install

1. Install official Vortex in a Wine/Proton prefix, then close Vortex and the launcher that manages it (Steam, Heroic, Lutris or Bottles).
2. Copy this whole `OVLS Installer` folder anywhere (for example `~/Downloads/OVLS`).
3. Open the folder and double-click `OVLS Installer.desktop`. If KDE marks the launcher as untrusted, choose **Trust and Launch**.
4. The graphical installer opens with **🔄 Install / Update**, **🩺 Verify**, **❓ Help** and **🗑️ Uninstall**. Choose **🔄 Install / Update** and, if no prefix is selected yet and several are found, select the Vortex prefix.

Alternative from a terminal in this folder: `bash install.sh`. Without arguments it opens the same graphical installer when `kdialog` or `zenity` is available; otherwise use the CLI.

CLI: `bash install.sh install [--prefix PATH]`, `update`, `verify`, `uninstall`. Do not copy `install.sh` or the `.desktop` files without the `ovls/` folder. See the [full guide](https://github.com/Dimonchik-UA/OVLS-Vortex-Linux-SteamOS-Support/blob/main/docs/user/installation.md).

After installation, launch Vortex from the entry of the launcher that owns the prefix: the Steam non-Steam shortcut `Vortex (OVLS)` for a Steam prefix, the Heroic sideload entry for a Heroic prefix, the Lutris entry for a Lutris prefix, or the Bottles entry `Vortex (OVLS)` for a Bottles prefix. The `ovls-vortex.desktop` entry is not a supported launch path.

## Installer

`install.sh` starts the graphical installer with these actions:

- **🔄 Install / Update** — install OVLS and its Extension into the selected prefix.
- **🩺 Verify** — check the installed copy, prefix integration (Steam shortcut/artwork, Heroic sideload entry, Lutris entry and pre-launch hook, or Bottles entry, artwork, pre-launch hook and environment), shortcuts, Extension and NXM handler (`bash install.sh verify` prints JSON).
- **❓ Help** — show this README.
- **🗑️ Uninstall** — remove only OVLS-owned files and restore its own integration changes (Steam shortcut/artwork, Heroic sideload entry, OVLS-managed Lutris entry fields or OVLS-managed Bottles entry fields); Vortex, mods, settings and games are kept.

The package contains `install.sh`, two `.desktop` shortcuts, this README and the `ovls/` directory with the code, assets and Extension.

## OVLS Manager

`ovls-manager.desktop` (Applications menu) opens OVLS Manager. Its main menu has five actions:

- **🔄 Install / Update** — install the OVLS components into the selected Vortex prefix or update an existing installation. It may check GitHub Releases for a newer OVLS version first.
- **📂 Select Vortex prefix (pfx)** — choose the Vortex prefix OVLS uses. It always opens a directory chooser and, after you confirm, reinstalls OVLS into the new prefix (restoring the previous prefix installation if that fails).
- **🩺 Verify** — check the installed copy, Extension, shortcuts, NXM handler and prefix integration, and show the installed OVLS version.
- **📁 Paths & Folders** — open folders related to the selected prefix (see below).
- **🗑️ Uninstall** — restore OVLS integration changes and remove OVLS-owned components. Vortex, mods, settings and the prefix are kept.

### Paths & Folders

- **↗️ Open Vortex prefix folder** — opens the selected prefix's `pfx` folder in your file manager.
- **🎮 Games & Mods folders** — opens the list of games Vortex has detected in the selected prefix (see below).
- **📥 Mod Downloads Folder** — opens the Vortex mod downloads folder.

#### Games & Mods folders

1. The menu lists the games Vortex has detected (`🎮 <game name>`). If none are found, Manager tells you and stays in **📁 Paths & Folders**.
2. Select a game.
3. The game submenu offers:
   - **🧩 Open mods staging folder** — opens the staging folder used for this game;
   - **📁 Open game folder** — opens the installed game folder.
4. **⬅️ Back** returns to the game list.

### Navigation

**⬅️ Back** and Cancel move up exactly one level: game submenu → game list → **📁 Paths & Folders** → main menu. Cancel in the main menu closes OVLS Manager. Opening a folder does not change the current level.

For the full details, see the [Usage guide](https://github.com/Dimonchik-UA/OVLS-Vortex-Linux-SteamOS-Support/blob/main/docs/user/usage.md#paths--folders).

`ovls-nxm.desktop` registers the `nxm://` handler for “Download with Vortex” links.

## Requirements

SteamOS Desktop Mode (KDE Plasma) is the tested environment; other Linux distributions are not verified. Official Vortex must be installed in a Wine/Proton prefix managed by Steam (optional), Heroic Games Launcher (optional), Lutris (optional) or Bottles (optional) — see the [supported environment](https://github.com/Dimonchik-UA/OVLS-Vortex-Linux-SteamOS-Support/blob/main/docs/user/environment.md). Python 3 is required, and `kdialog` or `zenity` for dialogs (CLI works without them). DW-Proton Latest and Proton-GE Latest are recommended Proton builds for Steam prefixes, not required. Game Mode is only partially verified; see [Known limitations](https://github.com/Dimonchik-UA/OVLS-Vortex-Linux-SteamOS-Support/blob/main/docs/user/limitations.md).

Repository: https://github.com/Dimonchik-UA/OVLS-Vortex-Linux-SteamOS-Support
