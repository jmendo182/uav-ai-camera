#!/usr/bin/env python3
"""Root-owned allowlisted command helper for the AI Camera."""

from __future__ import annotations

import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


PROTOCOL_VERSION = 1
MAX_REQUEST_BYTES = 4096
COMMAND_TIMEOUT_SECONDS = 8
RESTART_COOLDOWN_SECONDS = 30.0

MODE_FILE = Path("/run/ai-camera/mode")
SURVEILLANCE_SERVICE = "ai-camera-parking.service"

SOCKET_PATH = Path(
    os.environ.get(
        "AI_CAMERA_COMMAND_SOCKET",
        "/run/ai-camera-command/command.sock",
    )
)


def reject(
    request_id: str | None,
    error: str,
    **extra: Any,
) -> dict[str, Any]:
    response: dict[str, Any] = {
        "protocol": PROTOCOL_VERSION,
        "request_id": request_id,
        "accepted": False,
        "state": "rejected",
        "error": error,
        "source": "command_helper",
    }

    response.update(extra)
    return response


def read_mode() -> str:
    try:
        mode = MODE_FILE.read_text(
            encoding="utf-8"
        ).strip()
    except OSError:
        return "unknown"

    if mode in {"field", "maintenance"}:
        return mode

    return "unknown"


def restart_surveillance_service(
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        (
            "/usr/bin/systemctl",
            "--no-block",
            "restart",
            SURVEILLANCE_SERVICE,
        ),
        shell=False,
        check=False,
        capture_output=True,
        text=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )


class CommandProcessor:
    def __init__(self) -> None:
        self.last_restart_monotonic: float | None = None

    def process(
        self,
        request: Any,
    ) -> dict[str, Any]:
        if not isinstance(request, dict):
            return reject(
                None,
                "request_must_be_object",
            )

        request_id = request.get("request_id")

        if (
            not isinstance(request_id, str)
            or not request_id
        ):
            return reject(
                None,
                "invalid_request_id",
            )

        if len(request_id) > 128:
            return reject(
                None,
                "request_id_too_long",
            )

        if request.get("protocol") != PROTOCOL_VERSION:
            return reject(
                request_id,
                "unsupported_protocol",
            )

        if (
            request.get("action")
            != "restart_surveillance"
        ):
            return reject(
                request_id,
                "action_not_allowed",
            )

        parameters = request.get("parameters", {})

        if not isinstance(parameters, dict):
            return reject(
                request_id,
                "parameters_must_be_object",
            )

        if parameters:
            return reject(
                request_id,
                "parameters_not_allowed",
            )

        mode = read_mode()

        if mode != "field":
            print(
                f"Rejected {request_id}: "
                f"restart_surveillance mode={mode}",
                flush=True,
            )

            return reject(
                request_id,
                "field_mode_required",
                mode=mode,
            )

        now = time.monotonic()

        if self.last_restart_monotonic is not None:
            elapsed = (
                now
                - self.last_restart_monotonic
            )

            if elapsed < RESTART_COOLDOWN_SECONDS:
                retry_after = max(
                    1,
                    int(
                        RESTART_COOLDOWN_SECONDS
                        - elapsed
                    )
                    + 1,
                )

                print(
                    f"Rejected {request_id}: "
                    f"restart cooldown",
                    flush=True,
                )

                return reject(
                    request_id,
                    "restart_cooldown",
                    retry_after_seconds=
                        retry_after,
                )

        try:
            result = restart_surveillance_service()
        except (
            FileNotFoundError,
            subprocess.TimeoutExpired,
        ) as error:
            print(
                f"Restart dispatch failed: {error}",
                file=sys.stderr,
                flush=True,
            )

            return reject(
                request_id,
                "restart_dispatch_failed",
            )

        if result.returncode != 0:
            print(
                "Restart dispatch rejected by systemd: "
                f"returncode={result.returncode}",
                file=sys.stderr,
                flush=True,
            )

            return reject(
                request_id,
                "restart_dispatch_failed",
            )

        self.last_restart_monotonic = now

        print(
            f"Accepted {request_id}: "
            f"restart_surveillance service="
            f"{SURVEILLANCE_SERVICE}",
            flush=True,
        )

        return {
            "protocol": PROTOCOL_VERSION,
            "request_id": request_id,
            "accepted": True,
            "state": "accepted",
            "result": {
                "action":
                    "restart_surveillance",
                "service":
                    SURVEILLANCE_SERVICE,
                "mode": mode,
                "dispatch":
                    "systemd_no_block",
                "cooldown_seconds":
                    int(
                        RESTART_COOLDOWN_SECONDS
                    ),
            },
            "source": "command_helper",
        }


def receive_line(
    connection: socket.socket,
) -> bytes:
    data = bytearray()

    while len(data) <= MAX_REQUEST_BYTES:
        chunk = connection.recv(4096)

        if not chunk:
            break

        data.extend(chunk)

        newline_position = data.find(b"\n")

        if newline_position >= 0:
            return bytes(
                data[:newline_position]
            )

    if len(data) > MAX_REQUEST_BYTES:
        raise ValueError(
            "request_too_large"
        )

    return bytes(data)


def send_response(
    connection: socket.socket,
    response: dict[str, Any],
) -> None:
    payload = (
        json.dumps(
            response,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        + b"\n"
    )

    connection.sendall(payload)


def prepare_socket_path(
    path: Path,
) -> None:
    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    try:
        existing = path.lstat()
    except FileNotFoundError:
        return

    if not stat.S_ISSOCK(
        existing.st_mode
    ):
        raise RuntimeError(
            "Refusing to replace "
            f"non-socket path: {path}"
        )

    path.unlink()


def handle_connection(
    connection: socket.socket,
    processor: CommandProcessor,
) -> None:
    request_id: str | None = None

    try:
        raw_request = receive_line(
            connection
        )

        if not raw_request:
            response = reject(
                None,
                "empty_request",
            )
        else:
            request = json.loads(
                raw_request.decode("utf-8")
            )

            if isinstance(request, dict):
                value = request.get(
                    "request_id"
                )

                if isinstance(value, str):
                    request_id = value

            response = processor.process(
                request
            )

    except UnicodeDecodeError:
        response = reject(
            request_id,
            "request_not_utf8",
        )
    except json.JSONDecodeError:
        response = reject(
            request_id,
            "invalid_json",
        )
    except ValueError as error:
        response = reject(
            request_id,
            str(error),
        )
    except Exception as error:
        print(
            f"Unexpected helper error: {error}",
            file=sys.stderr,
            flush=True,
        )

        response = reject(
            request_id,
            "internal_error",
        )

    send_response(
        connection,
        response,
    )


def main() -> int:
    prepare_socket_path(
        SOCKET_PATH
    )

    stopping = False
    processor = CommandProcessor()

    def stop_helper(
        _signal_number: int,
        _frame: object,
    ) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(
        signal.SIGINT,
        stop_helper,
    )

    signal.signal(
        signal.SIGTERM,
        stop_helper,
    )

    with socket.socket(
        socket.AF_UNIX,
        socket.SOCK_STREAM,
    ) as server:
        server.bind(str(SOCKET_PATH))
        os.chmod(SOCKET_PATH, 0o660)
        server.listen(4)
        server.settimeout(1)

        print(
            "AI Camera command helper listening "
            f"on {SOCKET_PATH}",
            flush=True,
        )

        print(
            "Allowed actions: "
            "restart_surveillance",
            flush=True,
        )

        try:
            while not stopping:
                try:
                    connection, _ = (
                        server.accept()
                    )
                except socket.timeout:
                    continue

                with connection:
                    handle_connection(
                        connection,
                        processor,
                    )
        finally:
            try:
                SOCKET_PATH.unlink()
            except FileNotFoundError:
                pass

    print(
        "AI Camera command helper stopped.",
        flush=True,
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
