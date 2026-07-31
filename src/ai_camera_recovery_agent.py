#!/usr/bin/env python3
"""Restricted recovery agent for the AI Camera."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any


PROTOCOL_VERSION = 1
MAX_REQUEST_BYTES = 16 * 1024
COMMAND_TIMEOUT_SECONDS = 5

MODE_FILE = Path("/run/ai-camera/mode")

SERVICES = (
    "ai-camera-mode-select.service",
    "ai-camera-parking.service",
    "ai-camera.service",
    "ai-camera-field-watchdog.service",
    "ai-camera-health-log.service",
    "ai-camera-command-helper.service",
)

SOCKET_PATH = Path(
    os.environ.get(
        "AI_CAMERA_RECOVERY_SOCKET",
        f"/run/user/{os.getuid()}/ai-camera-recovery.sock",
    )
)

COMMAND_SOCKET_PATH = Path(
    os.environ.get(
        "AI_CAMERA_COMMAND_SOCKET",
        "/run/ai-camera-command/command.sock",
    )
)


def run_command(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        shell=False,
        check=False,
        capture_output=True,
        text=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )


def read_mode() -> str:
    try:
        mode = MODE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"

    if mode in {"field", "maintenance"}:
        return mode

    return "unknown"


def read_uptime_seconds() -> float | None:
    try:
        text = Path("/proc/uptime").read_text(encoding="utf-8")
        return round(float(text.split()[0]), 1)
    except (OSError, ValueError, IndexError):
        return None


def service_status(name: str) -> dict[str, str]:
    try:
        result = run_command(
            "/usr/bin/systemctl",
            "show",
            name,
            "--no-page",
            "--property=LoadState,ActiveState,SubState,UnitFileState",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {
            "load": "unknown",
            "active": "unknown",
            "sub": "unknown",
            "enabled": "unknown",
        }

    values: dict[str, str] = {}

    for line in result.stdout.splitlines():
        key, separator, value = line.partition("=")

        if separator:
            values[key] = value

    return {
        "load": values.get("LoadState", "unknown"),
        "active": values.get("ActiveState", "unknown"),
        "sub": values.get("SubState", "unknown"),
        "enabled": values.get("UnitFileState", "unknown"),
    }


def read_power_status() -> dict[str, Any]:
    command = shutil.which("vcgencmd")

    if command is None:
        return {
            "available": False,
            "raw": None,
        }

    try:
        result = run_command(command, "get_throttled")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {
            "available": False,
            "raw": None,
        }

    raw = result.stdout.strip()

    if result.returncode != 0 or "=" not in raw:
        return {
            "available": False,
            "raw": raw or None,
        }

    try:
        value = int(raw.split("=", 1)[1], 16)
    except ValueError:
        return {
            "available": False,
            "raw": raw,
        }

    return {
        "available": True,
        "raw": raw,
        "active_undervoltage": bool(value & 0x1),
        "active_frequency_capped": bool(value & 0x2),
        "active_throttling": bool(value & 0x4),
        "undervoltage_has_occurred": bool(value & 0x10000),
        "frequency_capping_has_occurred": bool(value & 0x20000),
        "throttling_has_occurred": bool(value & 0x40000),
    }


def build_status() -> dict[str, Any]:
    return {
        "mode": read_mode(),
        "hostname": socket.gethostname(),
        "uptime_seconds": read_uptime_seconds(),
        "services": {
            name: service_status(name)
            for name in SERVICES
        },
        "power": read_power_status(),
        "agent": {
            "pid": os.getpid(),
            "uid": os.getuid(),
            "protocol": PROTOCOL_VERSION,
            "read_only": False,
            "control_model": "allowlisted",
            "allowed_actions": [
                "get_status",
                "restart_surveillance",
            ],
        },
    }


def reject(
    request_id: str | None,
    error: str,
) -> dict[str, Any]:
    return {
        "protocol": PROTOCOL_VERSION,
        "request_id": request_id,
        "accepted": False,
        "state": "rejected",
        "error": error,
    }


def forward_to_command_helper(
    request: dict[str, Any],
) -> dict[str, Any]:
    payload = (
        json.dumps(
            request,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
    )

    with socket.socket(
        socket.AF_UNIX,
        socket.SOCK_STREAM,
    ) as connection:
        connection.settimeout(10)
        connection.connect(
            str(COMMAND_SOCKET_PATH)
        )
        connection.sendall(payload)

        raw_response = receive_line(
            connection
        )

    if not raw_response:
        raise RuntimeError(
            "Command helper returned no response"
        )

    response = json.loads(
        raw_response.decode("utf-8")
    )

    if not isinstance(response, dict):
        raise RuntimeError(
            "Command-helper response was not an object"
        )

    return response


def process_request(request: Any) -> dict[str, Any]:
    if not isinstance(request, dict):
        return reject(None, "request_must_be_object")

    request_id = request.get("request_id")

    if not isinstance(request_id, str) or not request_id:
        return reject(None, "invalid_request_id")

    if len(request_id) > 128:
        return reject(None, "request_id_too_long")

    if request.get("protocol") != PROTOCOL_VERSION:
        return reject(request_id, "unsupported_protocol")

    parameters = request.get("parameters", {})

    if not isinstance(parameters, dict):
        return reject(request_id, "parameters_must_be_object")

    if parameters:
        return reject(
            request_id,
            "parameters_not_allowed",
        )

    action = request.get("action")

    if action == "get_status":
        return {
            "protocol": PROTOCOL_VERSION,
            "request_id": request_id,
            "accepted": True,
            "state": "completed",
            "result": build_status(),
        }

    if action == "restart_surveillance":
        try:
            return forward_to_command_helper(
                request
            )
        except (
            FileNotFoundError,
            ConnectionRefusedError,
            socket.timeout,
            OSError,
            RuntimeError,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ) as error:
            print(
                "Command-helper forwarding failed: "
                f"{error}",
                file=sys.stderr,
                flush=True,
            )

            return reject(
                request_id,
                "command_helper_unavailable",
            )

    return reject(
        request_id,
        "action_not_allowed",
    )


def receive_line(connection: socket.socket) -> bytes:
    data = bytearray()

    while len(data) <= MAX_REQUEST_BYTES:
        chunk = connection.recv(4096)

        if not chunk:
            break

        data.extend(chunk)

        newline_position = data.find(b"\n")

        if newline_position >= 0:
            return bytes(data[:newline_position])

    if len(data) > MAX_REQUEST_BYTES:
        raise ValueError("request_too_large")

    return bytes(data)


def send_response(
    connection: socket.socket,
    response: dict[str, Any],
) -> None:
    payload = json.dumps(
        response,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8") + b"\n"

    connection.sendall(payload)


def prepare_socket_path(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    try:
        existing = path.lstat()
    except FileNotFoundError:
        return

    if not stat.S_ISSOCK(existing.st_mode):
        raise RuntimeError(
            f"Refusing to replace non-socket path: {path}"
        )

    path.unlink()


def handle_connection(connection: socket.socket) -> None:
    request_id: str | None = None

    try:
        raw_request = receive_line(connection)

        if not raw_request:
            response = reject(None, "empty_request")
        else:
            request = json.loads(raw_request.decode("utf-8"))

            if isinstance(request, dict):
                value = request.get("request_id")
                if isinstance(value, str):
                    request_id = value

            response = process_request(request)

    except UnicodeDecodeError:
        response = reject(request_id, "request_not_utf8")
    except json.JSONDecodeError:
        response = reject(request_id, "invalid_json")
    except ValueError as error:
        response = reject(request_id, str(error))
    except subprocess.TimeoutExpired:
        response = reject(request_id, "system_command_timeout")
    except Exception as error:
        print(
            f"Unexpected request error: {error}",
            file=sys.stderr,
            flush=True,
        )
        response = reject(request_id, "internal_error")

    send_response(connection, response)


def main() -> int:
    prepare_socket_path(SOCKET_PATH)

    stopping = False

    def stop_agent(
        _signal_number: int,
        _frame: object,
    ) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, stop_agent)
    signal.signal(signal.SIGTERM, stop_agent)

    with socket.socket(
        socket.AF_UNIX,
        socket.SOCK_STREAM,
    ) as server:
        server.bind(str(SOCKET_PATH))
        os.chmod(SOCKET_PATH, 0o600)
        server.listen(4)
        server.settimeout(1)

        print(
            f"AI Camera recovery agent listening on {SOCKET_PATH}",
            flush=True,
        )
        print(
            "Allowed actions: "
            "get_status, restart_surveillance",
            flush=True,
        )

        try:
            while not stopping:
                try:
                    connection, _ = server.accept()
                except socket.timeout:
                    continue

                with connection:
                    try:
                        handle_connection(connection)
                    except OSError as error:
                        print(
                            f"Connection error: {error}",
                            file=sys.stderr,
                            flush=True,
                        )
        finally:
            try:
                SOCKET_PATH.unlink()
            except FileNotFoundError:
                pass

    print("Recovery agent stopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
