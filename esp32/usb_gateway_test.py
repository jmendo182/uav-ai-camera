"""Temporary ESP32-to-Pi recovery gateway test."""

import sys
import time
import uselect

try:
    import ujson as json
except ImportError:
    import json


PROTOCOL_VERSION = 1
STARTUP_DELAY_MS = 4000
RESPONSE_TIMEOUT_MS = 10000


def wait_for_line(timeout_ms):
    poller = uselect.poll()
    poller.register(sys.stdin, uselect.POLLIN)

    events = poller.poll(timeout_ms)

    if not events:
        return None

    return sys.stdin.readline()


def stop_after_result():
    while True:
        time.sleep(60)


def main():
    # The Pi bridge opens the serial port and may reset the ESP32.
    # Wait until the bridge has finished clearing startup messages.
    time.sleep_ms(STARTUP_DELAY_MS)

    request_id = "esp32-usb-test-{}".format(
        time.ticks_ms()
    )

    request = {
        "protocol": PROTOCOL_VERSION,
        "request_id": request_id,
        "action": "get_status",
        "parameters": {},
    }

    sys.stdout.write(json.dumps(request) + "\n")

    deadline = time.ticks_add(
        time.ticks_ms(),
        RESPONSE_TIMEOUT_MS,
    )

    while time.ticks_diff(deadline, time.ticks_ms()) > 0:
        remaining_ms = time.ticks_diff(
            deadline,
            time.ticks_ms(),
        )

        line = wait_for_line(remaining_ms)

        if line is None:
            break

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

        if response.get("accepted") is True:
            result = response.get("result", {})
            mode = result.get("mode", "unknown")

            sys.stdout.write(
                "ESP32_TEST_PASS mode={}\n".format(mode)
            )
        else:
            sys.stdout.write(
                "ESP32_TEST_FAIL error={}\n".format(
                    response.get("error", "unknown")
                )
            )

        stop_after_result()

    sys.stdout.write("ESP32_TEST_FAIL timeout\n")
    stop_after_result()


main()
