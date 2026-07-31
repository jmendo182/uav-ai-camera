#!/usr/bin/env python3
"""Local client for the AI Camera recovery agent."""

from __future__ import annotations

import argparse
import json
import socket
import sys
import uuid
from pathlib import Path


PROTOCOL_VERSION = 1
MAX_RESPONSE_BYTES = 64 * 1024

SOCKET_PATH = Path(
    "/run/ai-camera-recovery/recovery.sock"
)


def receive_line(connection: socket.socket) -> bytes:
    data = bytearray()

    while len(data) <= MAX_RESPONSE_BYTES:
        chunk = connection.recv(4096)

        if not chunk:
            break

        data.extend(chunk)

        newline_position = data.find(b"\n")
        if newline_position >= 0:
            return bytes(data[:newline_position])

    if len(data) > MAX_RESPONSE_BYTES:
        raise RuntimeError("Recovery response exceeded size limit")

    return bytes(data)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Send an allowlisted request "
            "to the local recovery agent."
        )
    )

    parser.add_argument(
        "action",
        nargs="?",
        default="get_status",
        choices=(
            "get_status",
            "restart_surveillance",
        ),
    )

    return parser.parse_args()


def main() -> int:
    args = parse_args()

    request = {
        "protocol": PROTOCOL_VERSION,
        "request_id": str(uuid.uuid4()),
        "action": args.action,
        "parameters": {},
    }

    payload = json.dumps(request).encode("utf-8") + b"\n"

    try:
        with socket.socket(
            socket.AF_UNIX,
            socket.SOCK_STREAM,
        ) as connection:
            connection.settimeout(10)
            connection.connect(str(SOCKET_PATH))
            connection.sendall(payload)
            raw_response = receive_line(connection)

        if not raw_response:
            raise RuntimeError("Recovery agent returned no response")

        response = json.loads(raw_response.decode("utf-8"))

    except (
        FileNotFoundError,
        ConnectionRefusedError,
        socket.timeout,
        OSError,
        RuntimeError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as error:
        print(f"Recovery request failed: {error}", file=sys.stderr)
        return 1

    print(json.dumps(response, indent=2, sort_keys=True))

    return 0 if response.get("accepted") is True else 2


if __name__ == "__main__":
    raise SystemExit(main())
