#!/usr/bin/env python3
from __future__ import annotations

import glob
import json
import os
import subprocess
import time
from pathlib import Path

MODE_FILE = Path("/run/ai-camera/mode")
RUNTIME_STATE = Path("/run/ai-camera/watchdog.json")
PERSISTENT_STATE = Path("/var/lib/ai-camera/watchdog-state.json")
MOUNTPOINT = Path("/mnt/ai-camera-usb")
CAMERA = Path(os.environ.get("AI_CAMERA_INPUT", "/dev/video0"))
PARKING_SERVICE = "ai-camera-parking.service"
TRANSITION_STATES = frozenset(
    {
        "activating",
        "deactivating",
        "reloading",
    }
)
POLL_SECONDS = 5
LOW_SAMPLES_TO_SHED = 2
STABLE_SAMPLES_TO_RESUME = 12
STALE_SECONDS = 30
STARTUP_GRACE_SECONDS = 50
MAX_PIPELINE_RESTARTS = 3
RESTART_WINDOW_SECONDS = 600
REBOOT_COOLDOWN_SECONDS = 3600


def run(*args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=check,
    )


def log(message: str) -> None:
    print(message, flush=True)
    run("logger", "-t", "ai-camera-watchdog", message)


def service_state(name: str) -> str:
    result = run(
        "systemctl",
        "is-active",
        name,
    )
    state = result.stdout.strip()
    return state or "unknown"


def service_active(name: str) -> bool:
    return service_state(name) == "active"


def should_start_service(state: str) -> bool:
    return (
        state != "active"
        and state not in TRANSITION_STATES
    )


def service_start(name: str) -> None:
    run("systemctl", "reset-failed", name)
    run("systemctl", "start", name)


def service_stop(name: str) -> None:
    run("systemctl", "stop", name)


def power_value() -> int:
    result = run("vcgencmd", "get_throttled")
    try:
        return int(result.stdout.strip().split("=", 1)[1], 16)
    except (IndexError, ValueError):
        return 0


def prerequisites() -> tuple[bool, str]:
    if not CAMERA.exists():
        return False, f"camera missing: {CAMERA}"
    if not os.path.ismount(MOUNTPOINT):
        return False, f"recording USB not mounted: {MOUNTPOINT}"
    if not glob.glob("/dev/hailo*"):
        return False, "Hailo device missing"
    return True, "ready"


def latest_segment_age() -> float | None:
    newest: float | None = None

    for segment_path in glob.glob(
        "/dev/shm/ai_camera_buffer/session_*/*.mkv"
    ):
        try:
            modified = os.path.getmtime(segment_path)
        except FileNotFoundError:
            # The rolling buffer may delete a segment between glob()
            # and getmtime(). That is normal and not a pipeline fault.
            continue

        if newest is None or modified > newest:
            newest = modified

    if newest is None:
        return None

    return max(0.0, time.time() - newest)


def service_active_age() -> float:
    result = run(
        "systemctl",
        "show",
        "ai-camera-parking.service",
        "--property=ActiveEnterTimestampMonotonic",
        "--value",
    )
    try:
        entered_us = int(result.stdout.strip())
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        return max(0.0, uptime - entered_us / 1_000_000.0)
    except (ValueError, OSError, IndexError):
        return 0.0


def load_persistent() -> dict:
    try:
        return json.loads(PERSISTENT_STATE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_persistent(data: dict) -> None:
    PERSISTENT_STATE.parent.mkdir(parents=True, exist_ok=True)
    temporary = PERSISTENT_STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True))
    temporary.replace(PERSISTENT_STATE)


def write_runtime(**values) -> None:
    values["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    RUNTIME_STATE.parent.mkdir(parents=True, exist_ok=True)
    temporary = RUNTIME_STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(values, indent=2, sort_keys=True))
    temporary.replace(RUNTIME_STATE)


def main() -> int:
    low_streak = 0
    stable_streak = 0
    brownout_hold = False
    restart_times: list[float] = []
    pipeline_state = "starting"

    while True:
        mode = MODE_FILE.read_text().strip() if MODE_FILE.exists() else "unknown"
        if mode != "field":
            write_runtime(mode=mode, pipeline="inactive", reason="not in field mode")
            time.sleep(POLL_SECONDS)
            continue

        value = power_value()
        active_undervoltage = bool(value & 0x1)
        active_throttling = bool(value & 0x4)
        power_bad = active_undervoltage or active_throttling

        if power_bad:
            low_streak += 1
            stable_streak = 0
        else:
            low_streak = 0
            stable_streak += 1

        ready, reason = prerequisites()

        if low_streak >= LOW_SAMPLES_TO_SHED:
            if not brownout_hold:
                log(f"Active power warning 0x{value:x}; shedding camera/Hailo load")
                service_stop("ai-camera-parking.service")
                run("sync")
                brownout_hold = True
            pipeline_state = "brownout hold"
        elif brownout_hold:
            if power_bad:
                stable_streak = 0
            if stable_streak >= STABLE_SAMPLES_TO_RESUME and ready:
                log("Power stable for 60 seconds; restarting surveillance")
                service_start("ai-camera-parking.service")
                brownout_hold = False
                stable_streak = 0
                pipeline_state = "recovering"
            else:
                pipeline_state = "waiting for stable power"
        elif not ready:
            if service_active("ai-camera-parking.service"):
                service_stop("ai-camera-parking.service")
            pipeline_state = "waiting"
        else:
            parking_state = service_state(
                PARKING_SERVICE
            )

            if parking_state in TRANSITION_STATES:
                pipeline_state = (
                    f"service {parking_state}"
                )
            elif should_start_service(
                parking_state
            ):
                log(
                    "Surveillance service "
                    f"{parking_state} with prerequisites "
                    "ready; starting it"
                )
                service_start(
                    PARKING_SERVICE
                )
                pipeline_state = "starting"
            else:
                age = latest_segment_age()
                active_age = service_active_age()
                stale = (
                    age is not None and age > STALE_SECONDS
                ) or (
                    age is None and active_age > STARTUP_GRACE_SECONDS
                )
                if stale:
                    now = time.time()
                    restart_times = [
                        value for value in restart_times
                        if now - value <= RESTART_WINDOW_SECONDS
                    ]
                    restart_times.append(now)
                    log(
                        "Video buffer stopped advancing; restarting surveillance "
                        f"({len(restart_times)}/{MAX_PIPELINE_RESTARTS})"
                    )
                    run("systemctl", "restart", "ai-camera-parking.service")
                    pipeline_state = "restarting"
                    if len(restart_times) >= MAX_PIPELINE_RESTARTS:
                        persistent = load_persistent()
                        last_reboot = float(persistent.get("last_forced_reboot", 0))
                        if now - last_reboot >= REBOOT_COOLDOWN_SECONDS:
                            persistent["last_forced_reboot"] = now
                            save_persistent(persistent)
                            log("Repeated pipeline stalls; performing one controlled reboot")
                            run("sync")
                            run("systemctl", "reboot")
                            return 0
                        log("Reboot cooldown active; holding instead of reboot looping")
                        service_stop("ai-camera-parking.service")
                        time.sleep(300)
                        restart_times.clear()
                else:
                    pipeline_state = "healthy"
                    if age is not None and age < 10:
                        restart_times.clear()

        segment_age = latest_segment_age()
        write_runtime(
            mode=mode,
            pipeline=pipeline_state,
            prerequisite=reason,
            camera_service=service_state(
                PARKING_SERVICE
            ),
            throttle_code=f"0x{value:x}",
            active_undervoltage=active_undervoltage,
            active_throttling=active_throttling,
            brownout_hold=brownout_hold,
            stable_samples=stable_streak,
            recent_pipeline_restarts=len(restart_times),
            latest_segment_age_seconds=(
                None if segment_age is None else round(segment_age, 1)
            ),
        )
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
