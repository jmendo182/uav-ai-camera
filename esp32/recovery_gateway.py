"""AI Camera BLE recovery gateway.

Security boundary:
- BLE peripheral only
- One connected client
- HMAC-authenticated requests
- Fixed allowlisted actions only
- No shell access
- No arbitrary service names
- No remote boot-mode switching
"""

import os
import sys
import time
import uselect

import bluetooth

try:
    import ujson as json
except ImportError:
    import json

from recovery_auth import (
    CHALLENGE_BYTES,
    HEADER_BYTES,
    TAG_BYTES,
    build_auth_tag,
    constant_time_equal,
    load_key,
)


PROTOCOL_VERSION = 1

DEVICE_NAME = "AI-Camera-Recovery"

SERVICE_UUID = "7f0a1000-5f6b-4d3f-9a31-11f5d4c10000"
REQUEST_UUID = "7f0a1001-5f6b-4d3f-9a31-11f5d4c10000"
RESPONSE_UUID = "7f0a1002-5f6b-4d3f-9a31-11f5d4c10000"
CHALLENGE_UUID = "7f0a1003-5f6b-4d3f-9a31-11f5d4c10000"

OPCODE_GET_STATUS = 1
OPCODE_RESTART_SURVEILLANCE = 2

REQUEST_LENGTH_BYTES = (
    HEADER_BYTES
    + CHALLENGE_BYTES
    + TAG_BYTES
)
REQUEST_BUFFER_BYTES = REQUEST_LENGTH_BYTES

BLE_FRAME_HEADER_BYTES = 4
BLE_FRAME_PAYLOAD_BYTES = 16
MAX_BLE_CHUNKS = 255
MAX_BLE_RESPONSE_BYTES = (
    BLE_FRAME_PAYLOAD_BYTES * MAX_BLE_CHUNKS
)

SERIAL_RESPONSE_TIMEOUT_MS = 12000
MAX_SERIAL_RESPONSE_BYTES = 8192

ADVERTISEMENT_INTERVAL_US = 250000
NOTIFICATION_DELAY_MS = 20
MAIN_LOOP_DELAY_MS = 20

MIN_REQUEST_INTERVAL_MS = 1000
MAX_AUTH_FAILURES = 5
AUTH_LOCKOUT_MS = 30000

_IRQ_CENTRAL_CONNECT = 1
_IRQ_CENTRAL_DISCONNECT = 2
_IRQ_GATTS_WRITE = 3

_ADV_TYPE_FLAGS = 0x01
_ADV_TYPE_COMPLETE_NAME = 0x09
_ADV_TYPE_COMPLETE_UUID128 = 0x07

_FLAG_GENERAL_DISCOVERABLE = 0x02
_FLAG_BREDR_NOT_SUPPORTED = 0x04


_RECOVERY_SERVICE = (
    bluetooth.UUID(SERVICE_UUID),
    (
        (
            bluetooth.UUID(REQUEST_UUID),
            bluetooth.FLAG_WRITE
            | bluetooth.FLAG_WRITE_NO_RESPONSE,
        ),
        (
            bluetooth.UUID(RESPONSE_UUID),
            bluetooth.FLAG_READ
            | bluetooth.FLAG_NOTIFY,
        ),
        (
            bluetooth.UUID(CHALLENGE_UUID),
            bluetooth.FLAG_READ
            | bluetooth.FLAG_NOTIFY,
        ),
    ),
)


def _advertising_data():
    service_uuid = bytes(
        bluetooth.UUID(SERVICE_UUID)
    )

    flags = (
        _FLAG_GENERAL_DISCOVERABLE
        | _FLAG_BREDR_NOT_SUPPORTED
    )

    advertising = bytearray()

    advertising.extend(
        bytes(
            (
                2,
                _ADV_TYPE_FLAGS,
                flags,
            )
        )
    )

    advertising.extend(
        bytes(
            (
                len(service_uuid) + 1,
                _ADV_TYPE_COMPLETE_UUID128,
            )
        )
    )
    advertising.extend(service_uuid)

    name = DEVICE_NAME.encode("utf-8")

    scan_response = bytearray()
    scan_response.extend(
        bytes(
            (
                len(name) + 1,
                _ADV_TYPE_COMPLETE_NAME,
            )
        )
    )
    scan_response.extend(name)

    return bytes(advertising), bytes(scan_response)


_ADVERTISING_DATA, _SCAN_RESPONSE_DATA = (
    _advertising_data()
)


def _write_serial_line(text):
    sys.stdout.write(text)
    sys.stdout.write("\n")

    try:
        sys.stdout.flush()
    except AttributeError:
        pass


def _error_response(message_id, error):
    return {
        "protocol": PROTOCOL_VERSION,
        "message_id": message_id,
        "accepted": False,
        "state": "rejected",
        "error": error,
        "source": "esp32_ble_gateway",
    }


class RecoveryGateway:
    def __init__(self):
        self._ble = bluetooth.BLE()
        self._ble.active(True)
        self._ble.config(gap_name=DEVICE_NAME)

        (
            (
                self._request_handle,
                self._response_handle,
                self._challenge_handle,
            ),
        ) = self._ble.gatts_register_services(
            (_RECOVERY_SERVICE,)
        )

        self._ble.gatts_set_buffer(
            self._request_handle,
            REQUEST_BUFFER_BYTES,
            False,
        )

        self._auth_key = load_key()
        self._challenge = os.urandom(
            CHALLENGE_BYTES
        )
        self._auth_failures = 0
        self._lockout_until_ms = None
        self._last_request_ms = None

        self._connection_handle = None
        self._pending_request = None

        self._serial_poller = uselect.poll()
        self._serial_poller.register(
            sys.stdin,
            uselect.POLLIN,
        )

        self._write_challenge()
        self._ble.irq(self._irq)
        self._advertise()

        _write_serial_line(
            "BLE_GATEWAY_READY name={} auth=hmac-sha256".format(
                DEVICE_NAME
            )
        )

    def _write_challenge(self):
        self._ble.gatts_write(
            self._challenge_handle,
            self._challenge,
        )

    def _rotate_challenge(
        self,
        connection_handle=None,
    ):
        self._challenge = os.urandom(
            CHALLENGE_BYTES
        )
        self._write_challenge()

        if (
            connection_handle is None
            or connection_handle
            != self._connection_handle
        ):
            return

        try:
            self._ble.gatts_notify(
                connection_handle,
                self._challenge_handle,
                self._challenge,
            )
        except OSError:
            pass

    def _advertise(self):
        self._ble.gap_advertise(
            ADVERTISEMENT_INTERVAL_US,
            adv_data=_ADVERTISING_DATA,
            resp_data=_SCAN_RESPONSE_DATA,
            connectable=True,
        )

    def _irq(self, event, data):
        if event == _IRQ_CENTRAL_CONNECT:
            (
                connection_handle,
                _address_type,
                _address,
            ) = data

            if self._connection_handle is None:
                self._connection_handle = (
                    connection_handle
                )
                self._rotate_challenge(
                    connection_handle
                )
            else:
                # Stage 4A permits only one BLE client.
                self._ble.gap_disconnect(
                    connection_handle
                )

            return

        if event == _IRQ_CENTRAL_DISCONNECT:
            (
                connection_handle,
                _address_type,
                _address,
            ) = data

            if (
                connection_handle
                == self._connection_handle
            ):
                self._connection_handle = None
                self._pending_request = None
                self._rotate_challenge()
                self._advertise()

            return

        if event == _IRQ_GATTS_WRITE:
            (
                connection_handle,
                value_handle,
            ) = data

            if (
                connection_handle
                != self._connection_handle
            ):
                return

            if value_handle != self._request_handle:
                return

            raw_request = bytes(
                self._ble.gatts_read(
                    self._request_handle
                )
            )

            # Keep at most one queued request. Requests are
            # processed serially to preserve request/response
            # ordering over the USB link.
            if self._pending_request is None:
                self._pending_request = (
                    connection_handle,
                    raw_request,
                )

    def _validate_request(
        self,
        raw_request,
        expected_challenge,
    ):
        message_id = 0

        if len(raw_request) >= 2:
            message_id = raw_request[1]

        if len(raw_request) != REQUEST_LENGTH_BYTES:
            return (
                message_id,
                None,
                "invalid_request_length",
                False,
            )

        header = raw_request[:HEADER_BYTES]

        challenge_start = HEADER_BYTES
        challenge_end = (
            challenge_start
            + CHALLENGE_BYTES
        )
        tag_end = challenge_end + TAG_BYTES

        supplied_challenge = raw_request[
            challenge_start:challenge_end
        ]
        supplied_tag = raw_request[
            challenge_end:tag_end
        ]

        expected_tag = build_auth_tag(
            self._auth_key,
            header,
            expected_challenge,
        )

        if not constant_time_equal(
            supplied_challenge,
            expected_challenge,
        ):
            return (
                message_id,
                None,
                "authentication_failed",
                True,
            )

        if not constant_time_equal(
            supplied_tag,
            expected_tag,
        ):
            return (
                message_id,
                None,
                "authentication_failed",
                True,
            )

        version = header[0]
        message_id = header[1]
        opcode = header[2]
        flags = header[3]

        if version != PROTOCOL_VERSION:
            return (
                message_id,
                None,
                "unsupported_protocol",
                False,
            )

        if opcode not in (
            OPCODE_GET_STATUS,
            OPCODE_RESTART_SURVEILLANCE,
        ):
            return (
                message_id,
                None,
                "action_not_allowed",
                False,
            )

        if flags != 0:
            return (
                message_id,
                None,
                "unsupported_flags",
                False,
            )

        return (
            message_id,
            opcode,
            None,
            False,
        )

    def _rate_limit_error(self):
        now = time.ticks_ms()

        if self._lockout_until_ms is not None:
            if (
                time.ticks_diff(
                    self._lockout_until_ms,
                    now,
                )
                > 0
            ):
                return "temporarily_locked"

            self._lockout_until_ms = None
            self._auth_failures = 0

        if self._last_request_ms is not None:
            elapsed = time.ticks_diff(
                now,
                self._last_request_ms,
            )

            if elapsed < MIN_REQUEST_INTERVAL_MS:
                return "rate_limited"

        self._last_request_ms = now
        return None

    def _record_auth_failure(self):
        self._auth_failures += 1

        if self._auth_failures < MAX_AUTH_FAILURES:
            return False

        self._lockout_until_ms = time.ticks_add(
            time.ticks_ms(),
            AUTH_LOCKOUT_MS,
        )

        return True

    def _record_auth_success(self):
        self._auth_failures = 0
        self._lockout_until_ms = None

    def _wait_for_serial_response(
        self,
        request_id,
    ):
        deadline = time.ticks_add(
            time.ticks_ms(),
            SERIAL_RESPONSE_TIMEOUT_MS,
        )

        while (
            time.ticks_diff(
                deadline,
                time.ticks_ms(),
            )
            > 0
        ):
            remaining_ms = time.ticks_diff(
                deadline,
                time.ticks_ms(),
            )

            events = self._serial_poller.poll(
                remaining_ms
            )

            if not events:
                return None

            line = sys.stdin.readline()

            if not line:
                continue

            if len(line) > MAX_SERIAL_RESPONSE_BYTES:
                return None

            line = line.strip()

            if not line:
                continue

            try:
                response = json.loads(line)
            except ValueError:
                continue

            if not isinstance(response, dict):
                continue

            if (
                response.get("request_id")
                != request_id
            ):
                continue

            return response

        return None

    def _forward_action(
        self,
        message_id,
        action,
    ):
        request_id = "ble-{}-{}".format(
            message_id,
            time.ticks_ms(),
        )

        request = {
            "protocol": PROTOCOL_VERSION,
            "request_id": request_id,
            "action": action,
            "parameters": {},
        }

        _write_serial_line(
            json.dumps(request)
        )

        response = self._wait_for_serial_response(
            request_id
        )

        if response is None:
            return _error_response(
                message_id,
                "recovery_agent_timeout",
            )

        return response

    def _send_response(
        self,
        connection_handle,
        message_id,
        response,
    ):
        if (
            connection_handle
            != self._connection_handle
        ):
            return

        try:
            payload = json.dumps(
                response
            ).encode("utf-8")
        except (TypeError, ValueError):
            payload = json.dumps(
                _error_response(
                    message_id,
                    "response_encoding_failed",
                )
            ).encode("utf-8")

        if len(payload) > MAX_BLE_RESPONSE_BYTES:
            payload = json.dumps(
                _error_response(
                    message_id,
                    "response_too_large",
                )
            ).encode("utf-8")

        chunk_count = (
            len(payload)
            + BLE_FRAME_PAYLOAD_BYTES
            - 1
        ) // BLE_FRAME_PAYLOAD_BYTES

        if chunk_count < 1:
            chunk_count = 1

        for chunk_index in range(chunk_count):
            if (
                connection_handle
                != self._connection_handle
            ):
                return

            start = (
                chunk_index
                * BLE_FRAME_PAYLOAD_BYTES
            )
            end = (
                start
                + BLE_FRAME_PAYLOAD_BYTES
            )

            frame = bytes(
                (
                    PROTOCOL_VERSION,
                    message_id,
                    chunk_index,
                    chunk_count,
                )
            ) + payload[start:end]

            try:
                self._ble.gatts_write(
                    self._response_handle,
                    frame,
                )

                self._ble.gatts_notify(
                    connection_handle,
                    self._response_handle,
                    frame,
                )
            except OSError:
                return

            time.sleep_ms(
                NOTIFICATION_DELAY_MS
            )

    def _process_request(
        self,
        connection_handle,
        raw_request,
    ):
        message_id = 0

        if len(raw_request) >= 2:
            message_id = raw_request[1]

        expected_challenge = self._challenge

        # Every request attempt consumes the current
        # challenge, including rejected requests.
        self._rotate_challenge(
            connection_handle
        )

        rate_error = self._rate_limit_error()

        if rate_error is not None:
            self._send_response(
                connection_handle,
                message_id,
                _error_response(
                    message_id,
                    rate_error,
                ),
            )
            return

        (
            message_id,
            opcode,
            error,
            auth_failed,
        ) = self._validate_request(
            raw_request,
            expected_challenge,
        )

        if auth_failed:
            locked = self._record_auth_failure()

            if locked:
                error = "temporarily_locked"

            self._send_response(
                connection_handle,
                message_id,
                _error_response(
                    message_id,
                    error,
                ),
            )
            return

        if error is not None:
            self._send_response(
                connection_handle,
                message_id,
                _error_response(
                    message_id,
                    error,
                ),
            )
            return

        self._record_auth_success()

        if opcode == OPCODE_GET_STATUS:
            action = "get_status"
        elif opcode == OPCODE_RESTART_SURVEILLANCE:
            action = "restart_surveillance"
        else:
            self._send_response(
                connection_handle,
                message_id,
                _error_response(
                    message_id,
                    "action_not_allowed",
                ),
            )
            return

        response = self._forward_action(
            message_id,
            action,
        )

        self._send_response(
            connection_handle,
            message_id,
            response,
        )

    def run(self):
        while True:
            if self._pending_request is not None:
                (
                    connection_handle,
                    raw_request,
                ) = self._pending_request

                self._pending_request = None

                self._process_request(
                    connection_handle,
                    raw_request,
                )

            time.sleep_ms(
                MAIN_LOOP_DELAY_MS
            )


def main():
    gateway = RecoveryGateway()
    gateway.run()


main()
