# Error Handling

OVLS documents error handling for its external component and Vortex Extension. The Extension reports staging-fix problems through Vortex notifications and logs. There is no IPC error channel: the former Stage 9 IPC error codes and ACK/dedup recovery were removed with the IPC channel.

## Error Categories

There is no shared error-code vocabulary in the code. Failures surface in three ways:

- the Python side returns result dictionaries with a `status` (`ok`, `skipped`, `attention_required`, `blocked`, `cancelled`, `error`, …) plus a machine-readable `reason` where applicable, and the GUI shows a user-readable message derived from them;
- precondition failures (Vortex still running, a launcher still running past its wait timeout, an invalid prefix, a missing baseline) block the operation before components change and are reported in the result;
- the Extension reports staging-fix problems through Vortex notifications and `vortex.log` lines.

Any category names used in prose elsewhere (system error, Vortex unavailable, invalid state, unsupported operation, staging-fix error) are descriptive only; they do not appear as constants or wire values in the implementation and must not be treated as a protocol.

## Retry Policy

No retry count, interval, or automatic retry procedure is specified. The Extension performs its staging check on its own 2 s timer started 3 s after `init()`, not on a Vortex polling hook; a failed staging write is reported through a Vortex notification and the log.

## Recovery

Component state recovery is not implemented. The Extension re-evaluates the current Vortex state on each staging check, so a transient failure does not require a manual reset.

## Logging

OVLS writes three main log files of its own. Each is limited to a 1 MB current file and two rotated copies (`.1`, `.2`), so it never exceeds about 3 MB. The five discovery watcher log families (Heroic, Lutris, Bottles, Epic, Minigalaxy) and `watcher-launch.log` are separate and bounded differently (trimmed in place past 512 KB, keeping the last 128 KB; see `docs/user/diagnostics.md`). On rollover the current file becomes `.1`, `.1` becomes `.2`, and the previous `.2` is deleted; older output is discarded automatically rather than kept as extra history:
- `$XDG_DATA_HOME/ovls/ovls/ovls.log` (default `~/.local/share/ovls/ovls/ovls.log` when `XDG_DATA_HOME` is unset) — package manager log (rotated; no records are written at present)
- `$XDG_STATE_HOME/ovls/launch.log` — Vortex launch and Proton output, written by the launcher
- `$XDG_DATA_HOME/ovls/nxm.log` — Vortex output for `nxm://` links

Proton output goes to a detached `logpump.py` process that rotates the file while Vortex is running. It exits when Vortex closes its output. For this detached log pump there is no fallback to `/tmp`: if the log path cannot be opened, `proton.spawn_vortex()` starts Vortex without a log and prints `NXM handler: log disabled (log directory is not writable); launching Vortex anyway` to stderr; the launcher does not show a separate dialog for this message. This fallback does not cover `ovls.log`: `ovls.py` calls `core.setup_logging()` at import time without a guard, so a failure to create that file aborts the CLI process.

Uninstall removes the exact base names `ovls.log`, `launch.log`, `nxm.log` and their managed rotated copies `.1` and `.2`. Other files in those directories, including a stale `.3` copy, are kept.

`<prefix>/pfx/drive_c/users/<user>/AppData/Roaming/Vortex/vortex.log` belongs to Vortex (classic Bottles bottles keep the Wine tree at the bottle root instead of under `pfx/`); OVLS extension lines start with `OVLS9`.

Logs are intended not to contain secrets or sensitive data, but this has not been exhaustively verified across all code paths.

## Safety Rules

- Do not modify official Vortex
- Do not perform system operations from the Extension
- Read only the Vortex state and OVLS-managed files needed for the staging fix, discovery apply and the pending NXM handoff
- Do not disclose secrets
- Log without sensitive data
