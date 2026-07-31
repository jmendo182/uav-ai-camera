# AI Camera Recovery Protocol

## Purpose

The recovery protocol provides a restricted monitoring and control path
that operates independently of the AI Camera GUI.

It does not provide an unrestricted shell.

It does not support remote boot-mode changes.

## Transport

The Raspberry Pi uses newline-delimited JSON over local Unix-domain
sockets.

Recovery agent socket:

    /run/ai-camera-recovery/recovery.sock

Privileged command-helper socket:

    /run/ai-camera-command/command.sock

The ESP32 bridge forwards only allowlisted authenticated actions.

## BLE opcodes

| Opcode | Action |
| --- | --- |
| 1 | `get_status` |
| 2 | `restart_surveillance` |

The opcode is included in the authenticated BLE request header.

## Allowlisted actions

### get_status

Returns system, power, boot-mode, recovery-agent, and service state.

This action has no parameters.

### restart_surveillance

Requests a restart of the fixed systemd unit:

    ai-camera-parking.service

Restrictions:

- Only accepted while `/run/ai-camera/mode` contains `field`
- No service name is supplied by the client
- No parameters are accepted
- No shell is used
- Restart requests have a cooldown
- The privileged helper logs accepted and rejected requests

## Privilege boundary

The recovery agent and ESP32 bridge run as the unprivileged AI Camera
user.

A separate root-owned helper performs the single privileged operation.
The helper independently validates the request and maps it to the fixed
surveillance service.

## Explicitly prohibited

- Shell command strings
- Executable paths supplied by a client
- Uploaded scripts
- Arbitrary command arguments
- Arbitrary systemd unit names
- Remote Field/Maintenance mode switching
- Unrestricted file writes
