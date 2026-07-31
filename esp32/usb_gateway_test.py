"""Temporary ESP32-to-Pi recovery gateway test with retry."""

import sys
import time
import uselect

try:
    import ujson as json
except ImportError:
    import json


PROTOCOL_VERSION = 1
STARTUP_DELAY_MS = 1000
RESPONSE_TIMEOUT_MS = 5000
RETRY_DELAY_MS = 2000


def write_line(text):
    sys.stdout.write(text + "\n")

    try:
        sys.stdout.flush()
    except AttributeError:
        pass


def wait_for_response(request_id, timeout_ms):
    poller = uselect.poll()
    poller.register(sys.stdin, uselect.POLLIN)

    deadline = time.ticks_add(
        time.ticks_ms(),
        timeout_ms,
    )

    while time.ticks_diff(deadline, time.ticks_ms()) > 0:
        remaining_ms = time.ticks_diff(
            deadline,
            time.ticks_ms(),
        )

        events = poller.poll(remaining_ms)

        if not events:
            return None

        line = sys.stdin.readline()

        if not line:
            continue

        line = line.strip()

        if not line:
            continue

        try:
            response = json.loads(line)
        except ValueError:
            continue

        if not isinstance(response, dict):
            continue

        if response.get("request_id") != request_id:
            continue

        return response

    return None


def stop_after_success():
    while True:
        time.sleep(60)


def main():
    time.sleep_ms(STARTUP_DELAY_MS)

    attempt = 0

    while True:
        attempt += 1

        request_id = "esp32-usb-test-{}-{}".format(
            time.ticks_ms(),
            attempt,
        )

        request = {
            "protocol": PROTOCOL_VERSION,
            "request_id": request_id,
            "action": "get_status",
            "parameters": {},
        }

        write_line(json.dumps(request))

        response = wait_for_response(
            request_id,
            RESPONSE_TIMEOUT_MS,
        )

        if response is None:
            write_line(
                "ESP32_TEST_RETRY attempt={} reason=timeout".format(
                    attempt
                )
            )
            time.sleep_ms(RETRY_DELAY_MS)
            continue

        if response.get("accepted") is True:
            result = response.get("result", {})
            mode = result.get("mode", "unknown")

            write_line(
                "ESP32_TEST_PASS mode={} attempts={}".format(
                    mode,
                    attempt,
                )
            )

            stop_after_success()

        write_line(
            "ESP32_TEST_RETRY attempt={} reason={}".format(
                attempt,
                response.get("error", "rejected"),
            )
        )

        time.sleep_ms(RETRY_DELAY_MS)


main()
