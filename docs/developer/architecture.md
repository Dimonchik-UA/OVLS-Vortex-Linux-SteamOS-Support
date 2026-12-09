# OVLS Architecture

OVLS Linux Support (OVLS) is an independent compatibility layer that enables the official Windows version of Vortex to run on Linux through Proton/Wine, without modifying Vortex itself. Its verified environment is SteamOS 3.x in Desktop Mode (KDE Plasma); other Linux distributions are not verified.

## Architecture Overview

OVLS uses a **hybrid architecture** consisting of two logical components:

1. **External Linux Support** — a Python-based component that runs outside Vortex and handles SteamOS/Proton/prefix/filesystem/NXM tasks.
2. **Vortex Extension** — a small extension loaded inside the official Vortex application that handles operations requiring Vortex context (state reading, deployment-failure notifications, and the `SET_MOD_INSTALL_PATH` staging write).

The former JSON IPC channel was removed: no user scenario depends on it. The components are independent; the Extension performs only internal Vortex operations.

OVLS does **not** modify official Vortex application files or Vortex user settings directly. It installs its own Extension (with generated `host.json`) into Vortex's plugin directory, can dispatch `SET_MOD_INSTALL_PATH` when you use the staging fix, and creates system shortcuts and NXM handlers around Vortex. Uninstall removes the OVLS-owned Extension files.

## Component Boundaries

### External Linux Support

Responsible for:

- Discovery of Steam, Proton, Vortex, and prefix
- Launching official `Vortex.exe` through Proton
- Checking availability, paths, rights, and filesystem limitations
- Separate installation, update, and removal of OVLS Extension
- Linux desktop integration, including registration and transmission of `nxm://`
- User configuration and system diagnostics
- For Heroic native Epic/GOG discovery, managing only OVLS-owned service data in the selected Proton prefix and OVLS data directory as needed, and removing it on uninstall; the Extension continues to apply safe Heroic discovery matches through the existing snapshot/apply flow
- For Lutris discovery, reading Lutris configuration and game YAML read-only, building and refreshing the Lutris discovery snapshot, and managing only OVLS-owned fields of the existing Lutris entry (with baseline/restore) when the prefix belongs to Lutris
- For Bottles discovery, reading classic-bottle and UMU configuration read-only, building and refreshing the Bottles discovery snapshot, launching Vortex through the Bottles entry that owns the prefix, and managing only OVLS-owned fields of the existing Bottles entry (visible name and cover; for classic bottles also the managed pre-launch hook and globalization environment variable, with baseline/restore) when the prefix belongs to Bottles
- For standalone Epic Games Launcher and Minigalaxy discovery (Steam-managed prefixes only), reading those clients' data read-only and syncing only OVLS-owned managed discovery records into the prefix; these sources never manage a Vortex prefix and are skipped for Heroic, Lutris and Bottles prefixes

### Vortex Extension

Responsible for:

- Initialization
- Reading the Vortex state needed for staging detection
- Polling of Vortex state and notifications for the deployment-failure case (no Vortex event subscription)
- Permitted Vortex actions: `SET_MOD_INSTALL_PATH` for the staging folder and `ADD_DISCOVERED_GAME` for safe Heroic, Lutris and Bottles discovery matches

The extension does **not** perform privileged system-level operations: it can create the staging target folder and its marker only through the staging-fix flow, and dispatch only the Vortex actions listed above.

## Design Principles

- **Non-invasive**: OVLS does not modify official Vortex executable files or Vortex user settings directly. It adds its own extension into Vortex's plugin directory and creates system shortcuts/handlers; OVLS-owned extension files are removed on uninstall.
- **Separation of concerns**: System-level tasks (Proton, prefix, filesystem) run outside Vortex; Vortex-context tasks run inside the extension.
- **Independence**: There is no two-way IPC between the external component and the Extension; they exchange only one-way OVLS-managed files (discovery snapshots and the pending NXM handoff). New Extension commands are not added without a concrete use case.
- **Safety**: The Extension reads only the Vortex state needed for staging detection. It does not expose confidential data and does not perform system operations.

## Relationship to Official Vortex

OVLS is not developed by, affiliated with, or endorsed by Nexus Mods or the official Vortex team. It is an independent project that adds Linux/SteamOS support around the official Windows version of Vortex. OVLS preserves the ability to receive official Vortex updates.
