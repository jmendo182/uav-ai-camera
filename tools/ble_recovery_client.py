#!/usr/bin/env python3
"""BLE client for the AI Camera Stage 4A recovery gateway."""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import sys
from pathlib import Path
from typing import Any

from bleak import BleakClient, BleakScanner


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
ESP32_SOURCE_DIRECTORY = REPOSITORY_ROOT / "esp32"

sys.path.insert(
    0,
    str(ESP32_SOURCE_DIRECTORY),
)

from recovery_auth import (  # noqa: E402
    CHALLENGE_BYTES,
    HEADER_BYTES,
    TAG_BYTES,
    build_auth_tag,
    load_key,
)


PROTOCOL_VERSION = 1
OPCODE_GET_STATUS = 1

DEVICE_NAME = "AI-Camera-Recovery"

SERVICE_UUID = "7f0a1000-5f6b-4d3f-9a31-11f5d4c10000"
REQUEST_UUID = "7f0a1001-5f6b-4d3f-9a31-11f5d4c10000"
RESPONSE_UUID = "7f0a1002-5f6b-4d3f-9a31-11f5d4c10000"
CHALLENGE_UUID = "7f0a1003-5f6b-4d3f-9a31-11f5d4c10000"

SCAN_TIMEOUT_SECONDS = 15.0
RESPONSE_TIMEOUT_SECONDS = 20.0

DEFAULT_KEY_PATH = (
    Path.home()
    / ".config"
    / "ai-camera"
    / "ble_recovery.key"
)

FRAME_HEADER_BYTES = 4
MAX_CHUNKS = 255


class ResponseAssembler:
    """Validate and reassemble BLE notification frames."""

    def __init__(self, message_id: int) -> None:
        self.message_id = message_id
        self.chunk_count: int | None = None
        self.chunks: dict[int, bytes] = {}
        self.complete = asyncio.Event()
        self.error: str | None = None

    def notification(
        self,
        _characteristic: Any,
        data: bytearray,
    ) -> None:
        frame = bytes(data)

        if len(frame) < FRAME_HEADER_BYTES:
            self.error = "frame_too_short"
            self.complete.set()
            return

        version = frame[0]
        message_id = frame[1]
        chunk_index = frame[2]
        chunk_count = frame[3]
        payload = frame[FRAME_HEADER_BYTES:]

        if version != PROTOCOL_VERSION:
            self.error = "unsupported_protocol"
            self.complete.set()
            return

        if message_id != self.message_id:
            return

        if chunk_count < 1 or chunk_count > MAX_CHUNKS:
            self.error = "invalid_chunk_count"
            self.complete.set()
            return

        if chunk_index >= chunk_count:
            self.error = "invalid_chunk_index"
            self.complete.set()
            return

        if self.chunk_count is None:
            self.chunk_count = chunk_count
        elif self.chunk_count != chunk_count:
            self.error = "chunk_count_changed"
            self.complete.set()
            return

        self.chunks[chunk_index] = payload

        if len(self.chunks) == self.chunk_count:
            self.complete.set()

    def payload(self) -> bytes:
        if self.error is not None:
            raise RuntimeError(self.error)

        if self.chunk_count is None:
            raise RuntimeError("response_missing")

        missing = [
            index
            for index in range(self.chunk_count)
            if index not in self.chunks
        ]

        if missing:
            raise RuntimeError(
                f"missing_chunks:{','.join(map(str, missing))}"
            )

        return b"".join(
            self.chunks[index]
            for index in range(self.chunk_count)
        )


async def find_gateway(
    timeout: float,
):
    def matches(_device, advertisement) -> bool:
        local_name = advertisement.local_name or ""
        service_uuids = {
            value.lower()
            for value in advertisement.service_uuids
        }

        return (
            local_name == DEVICE_NAME
            or SERVICE_UUID.lower() in service_uuids
        )

    return await BleakScanner.find_device_by_filter(
        matches,
        timeout=timeout,
    )


async def request_status(
    scan_timeout: float,
    response_timeout: float,
    key_path: Path,
) -> dict[str, Any]:
    key_path = key_path.expanduser()

    try:
        authentication_key = load_key(
            str(key_path)
        )
    except (OSError, ValueError) as error:
        raise RuntimeError(
            f"authentication_key_unavailable:{error}"
        ) from error

    print(
        f"Scanning for {DEVICE_NAME} "
        f"for up to {scan_timeout:.0f} seconds..."
    )

    device = await find_gateway(scan_timeout)

    if device is None:
        raise RuntimeError("gateway_not_found")

    print(
        "Gateway found:",
        device.name or DEVICE_NAME,
        device.address,
    )

    message_id = secrets.randbelow(255) + 1

    header = bytes(
        (
            PROTOCOL_VERSION,
            message_id,
            OPCODE_GET_STATUS,
            0,
        )
    )

    if len(header) != HEADER_BYTES:
        raise RuntimeError(
            "invalid_request_header"
        )

    assembler = ResponseAssembler(message_id)

    client = BleakClient(device)

    try:
        await client.connect()

        print("BLE connected:", client.is_connected)

        challenge = bytes(
            await client.read_gatt_char(
                CHALLENGE_UUID
            )
        )

        if len(challenge) != CHALLENGE_BYTES:
            raise RuntimeError(
                "invalid_gateway_challenge"
            )

        authentication_tag = build_auth_tag(
            authentication_key,
            header,
            challenge,
        )

        if len(authentication_tag) != TAG_BYTES:
            raise RuntimeError(
                "invalid_authentication_tag"
            )

        request = (
            header
            + challenge
            + authentication_tag
        )

        if len(request) != (
            HEADER_BYTES
            + CHALLENGE_BYTES
            + TAG_BYTES
        ):
            raise RuntimeError(
                "invalid_authenticated_request"
            )

        await client.start_notify(
            RESPONSE_UUID,
            assembler.notification,
        )

        await client.write_gatt_char(
            REQUEST_UUID,
            request,
            response=True,
        )

        try:
            await asyncio.wait_for(
                assembler.complete.wait(),
                timeout=response_timeout,
            )
        except asyncio.TimeoutError as error:
            raise RuntimeError(
                "response_timeout"
            ) from error
    finally:
        try:
            await client.stop_notify(
                RESPONSE_UUID
            )
        except Exception:
            pass

        try:
            await client.disconnect()
        except EOFError:
            print(
                "BLE disconnect warning: "
                "BlueZ D-Bus closed early",
                file=sys.stderr,
            )
        except Exception as error:
            print(
                "BLE disconnect warning: "
                f"{type(error).__name__}: {error}",
                file=sys.stderr,
            )

    raw_payload = assembler.payload()

    try:
        response = json.loads(
            raw_payload.decode("utf-8")
        )
    except UnicodeDecodeError as error:
        raise RuntimeError(
            "response_not_utf8"
        ) from error
    except json.JSONDecodeError as error:
        raise RuntimeError(
            "response_not_json"
        ) from error

    if not isinstance(response, dict):
        raise RuntimeError(
            "response_not_object"
        )

    return response


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Request read-only AI Camera status "
            "through the ESP32 BLE gateway."
        )
    )

    parser.add_argument(
        "--scan-timeout",
        type=float,
        default=SCAN_TIMEOUT_SECONDS,
    )
    parser.add_argument(
        "--response-timeout",
        type=float,
        default=RESPONSE_TIMEOUT_SECONDS,
    )

    parser.add_argument(
        "--key",
        type=Path,
        default=DEFAULT_KEY_PATH,
        help=(
            "Path to the raw 32-byte BLE "
            "recovery authentication key."
        ),
    )

    return parser.parse_args()


async def async_main() -> int:
    args = parse_args()

    try:
        response = await request_status(
            scan_timeout=args.scan_timeout,
            response_timeout=args.response_timeout,
            key_path=args.key,
        )
    except (
        RuntimeError,
        OSError,
    ) as error:
        print(
            f"BLE recovery request failed: {error}",
            file=sys.stderr,
        )
        return 1

    print(
        json.dumps(
            response,
            indent=2,
            sort_keys=True,
        )
    )

    if response.get("accepted") is True:
        return 0

    return 2


def main() -> int:
    try:
        return asyncio.run(async_main())
    except KeyboardInterrupt:
        print(
            "BLE recovery client interrupted.",
            file=sys.stderr,
        )
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
