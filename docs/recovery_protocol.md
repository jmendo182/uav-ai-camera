# AI Camera Recovery Protocol

## Purpose

The recovery protocol provides a restricted control path that operates
independently of the AI Camera GUI.

It does not provide an unrestricted shell.

## Transport

Phase 1 uses newline-delimited JSON over a local Unix-domain socket.

Development socket:

    /run/ai-camera-recovery/recovery.sock

The systemd service creates the runtime directory with mode 0700 and
the socket with mode 0600. Both are owned by the AI Camera service user.

## Phase 1 allowlist

- get_status

## Explicitly prohibited

- Shell command strings
- Executable paths supplied by a client
- Uploaded scripts
- Arbitrary command arguments
- Unrestricted file writes
- Arbitrary systemd unit names
