#!/usr/bin/env python3
"""Restricted ESP32-to-recovery-agent USB bridge."""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path
from typing import Any

import serial
from serial import SerialException


PROTOCOL_VERSION = 1

ESP32_PORT = Path(
    "/dev/serial/by-id/"
    "usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0"
)

RECOVERY_SOCKET = Path(
    "/run/ai-camera-recovery/recovery.sock"
)

BAUD_RATE = 115200
SERIAL_TIMEOUT_SECONDS = 0.5
RECOVERY_TIMEOUT_SECONDS = 10
RECONNECT_DELAY_SECONDS = 2

MAX_SERIAL_LINE_BYTES = 16 * 1024
MAX_RECOVERY_RESPONSE_BYTES = 256 * 1024

ALLOWED_ACTIONS = {
    "get_status",
    "restart_surveillance",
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
        "source": "esp32_bridge",
    }


def validate_request(request: Any) -> dict[str, Any] | None:
    if not isinstance(request, dict):
        return reject(None, "request_must_be_object")

    request_id = request.get("request_id")

    if not isinstance(request_id, str) or not request_id:
        return reject(None, "invalid_request_id")

    if len(request_id) > 128:
        return reject(None, "request_id_too_long")

    if request.get("protocol") != PROTOCOL_VERSION:
        return reject(request_id, "unsupported_protocol")

    action = request.get("action")

    if action not in ALLOWED_ACTIONS:
        return reject(request_id, "action_not_allowed")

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

    return None


def receive_socket_line(
    connection: socket.socket,
) -> bytes:
    data = bytearray()

    while len(data) <= MAX_RECOVERY_RESPONSE_BYTES:
        chunk = connection.recv(4096)

        if not chunk:
            break

        data.extend(chunk)

        newline_position = data.find(b"\n")

        if newline_position >= 0:
            return bytes(data[:newline_position])

    if len(data) > MAX_RECOVERY_RESPONSE_BYTES:
        raise RuntimeError(
            "Recovery response exceeded size limit"
        )

    return bytes(data)


def forward_to_recovery_agent(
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
        connection.settimeout(
            RECOVERY_TIMEOUT_SECONDS
        )
        connection.connect(str(RECOVERY_SOCKET))
        connection.sendall(payload)

        raw_response = receive_socket_line(
            connection
        )

    if not raw_response:
        raise RuntimeError(
            "Recovery agent returned no response"
        )

    response = json.loads(
        raw_response.decode("utf-8")
    )

    if not isinstance(response, dict):
        raise RuntimeError(
            "Recovery response was not an object"
        )

    return response


def send_serial_response(
    connection: serial.Serial,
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

    connection.write(payload)
    connection.flush()


def process_serial_line(
    connection: serial.Serial,
    raw_line: bytes,
) -> None:
    if len(raw_line) > MAX_SERIAL_LINE_BYTES:
        send_serial_response(
            connection,
            reject(None, "request_too_large"),
        )
        return

    try:
        text = raw_line.decode("utf-8").strip()
    except UnicodeDecodeError:
        send_serial_response(
            connection,
            reject(None, "request_not_utf8"),
        )
        return

    if not text:
        return

    try:
        request = json.loads(text)
    except json.JSONDecodeError:
        print(
            f"Ignored non-JSON serial line: {text!r}",
            flush=True,
        )
        return

    validation_error = validate_request(request)

    if validation_error is not None:
        send_serial_response(
            connection,
            validation_error,
        )
        return

    request_id = request["request_id"]
    action = request["action"]

    print(
        f"ESP32 request {request_id}: {action}",
        flush=True,
    )

    try:
        response = forward_to_recovery_agent(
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
            f"Recovery forwarding failed: {error}",
            flush=True,
        )

        response = reject(
            request_id,
            "recovery_agent_unavailable",
        )

    send_serial_response(
        connection,
        response,
    )

    print(
        f"ESP32 request {request_id}: response sent",
        flush=True,
    )


def communicate() -> None:
    with serial.Serial(
        str(ESP32_PORT),
        baudrate=BAUD_RATE,
        timeout=SERIAL_TIMEOUT_SECONDS,
        write_timeout=5,
    ) as connection:
        print(
            f"ESP32 connected at {ESP32_PORT}",
            flush=True,
        )

        while True:
            raw_line = connection.readline()

            if not raw_line:
                continue

            process_serial_line(
                connection,
                raw_line,
            )


def main() -> int:
    print(
        "AI Camera ESP32 bridge starting",
        flush=True,
    )
    print(
        "Allowed actions: "
        "get_status, restart_surveillance",
        flush=True,
    )

    while True:
        try:
            communicate()
        except KeyboardInterrupt:
            print(
                "ESP32 bridge stopped.",
                flush=True,
            )
            return 0
        except (
            FileNotFoundError,
            SerialException,
            OSError,
        ) as error:
            print(
                f"ESP32 unavailable: {error}",
                flush=True,
            )
            print(
                f"Retrying in "
                f"{RECONNECT_DELAY_SECONDS} seconds...",
                flush=True,
            )
            time.sleep(RECONNECT_DELAY_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
