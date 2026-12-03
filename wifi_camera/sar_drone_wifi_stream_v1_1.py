#!/usr/bin/env python3
"""SAR Drone: Pi Camera Module 3 + YOLO11n + portable local-network MJPEG viewer.

Separate from working Pi V1/V2 scripts. Runs inference on the Pi, not the laptop.
HTTP video has no authentication or encryption; use only on a trusted local network.
V1.1 automatically binds to the private IPv4 and optional ULA IPv6 of an interface.
"""
import argparse
import csv
import ipaddress
import json
import socket
import subprocess
import threading
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import perf_counter, sleep
from urllib.parse import urlsplit

import cv2
import numpy as np

BASE = Path.home() / "sar_drone_ai"
MODEL_PATH = BASE / "models" / "best.pt"
CAPTURE_SIZE = (640, 360)
DISPLAY_SIZE = (960, 540)
HEADER_HEIGHT = 70
FOOTER_HEIGHT = 92
SAMPLE_INTERVAL = 0.20
IOU_THRESHOLD = 0.30
WINDOW_SIZE = 5
REQUIRED_MATCHES = 3

# OpenCV BGR colors: matches the original Pi V2 display.
RED = (50, 55, 235)
BLUE = (245, 160, 40)
YELLOW = (0, 210, 255)
WHITE = (245, 245, 245)
GRAY = (180, 185, 193)
BACKGROUND = (24, 26, 33)

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>SAR Drone - Pi AI Camera V1.1</title>
<style>
:root{color-scheme:dark}*{box-sizing:border-box}
body{margin:0;background:#11151a;color:#f4f4f4;font-family:system-ui,Arial,sans-serif}
main{max-width:1020px;margin:20px auto;padding:0 16px}
h1{font-size:1.25rem;margin:0 0 8px}
p{color:#c8cfd7;font-size:.9rem;line-height:1.5}
img{display:block;width:100%;height:auto;background:#282d33;border:1px solid #515d6c;border-radius:6px}
small{display:block;color:#a6b0b9;margin-top:14px}
</style></head><body><main>
<h1>SAR DRONE / RASPBERRY PI 5 LIVE AI CAMERA V1.1</h1>
<p>Live Camera Module 3 footage processed on the Raspberry Pi using the trained
YOLO11n model. Blue = stronger smoke; yellow = tentative smoke; red = fire.
Persistent candidates are experimental, not verified emergency alerts.</p>
<img src="/stream.mjpg" alt="Live annotated AI camera feed" />
<small>Viewing only in V1.1. Stop the program with Ctrl+C in the Raspberry Pi terminal.
Only use this unencrypted local stream on a trusted network.</small>
</main></body></html>""".encode("utf-8")


def overlap_iou(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    intersection = max(0, x2 - x1) * max(0, y2 - y1)
    area_a = max(0, a[2] - a[0]) * max(0, a[3] - a[1])
    area_b = max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0


def has_persistent_location(history, category):
    """Require matching locations in 3 of the 5 most recent sampled frames."""
    if len(history) < REQUIRED_MATCHES:
        return False
    anchors = [box for sample in history for box in sample[category]]
    for anchor in anchors:
        matches = sum(any(overlap_iou(anchor, box) >= IOU_THRESHOLD
                          for box in sample[category]) for sample in history)
        if matches >= REQUIRED_MATCHES:
            return True
    return False


def draw_text(image, text, point, color=WHITE, scale=0.52, thickness=1):
    cv2.putText(image, text, point, cv2.FONT_HERSHEY_SIMPLEX,
                scale, color, thickness, cv2.LINE_AA)


class SharedFrame:
    def __init__(self):
        self.condition = threading.Condition()
        self.image = None
        self.sequence = 0
        self.closed = False

    def publish(self, jpg):
        with self.condition:
            self.image = jpg
            self.sequence += 1
            self.condition.notify_all()

    def next_frame(self, previous):
        with self.condition:
            self.condition.wait_for(
                lambda: self.closed or self.sequence != previous,
                timeout=3.0,
            )
            if self.closed:
                return None, previous
            return self.image, self.sequence

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()


class IPv4ThreadingServer(ThreadingHTTPServer):
    address_family = socket.AF_INET
    daemon_threads = True
    allow_reuse_address = True


class IPv6ThreadingServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    daemon_threads = True
    allow_reuse_address = True


def private_interface_addresses(interface):
    """Look up private RFC1918 IPv4 and ULA IPv6 on an interface; no new packages."""
    try:
        output = subprocess.check_output(
            ["ip", "-j", "addr", "show", "dev", interface],
            text=True, stderr=subprocess.PIPE
        )
        records = json.loads(output)
    except (subprocess.CalledProcessError, FileNotFoundError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read network interface {interface!r}: {exc}") from exc
    if not records:
        raise RuntimeError(f"Network interface {interface!r} was not found")

    ipv4, ipv6 = None, None
    lan_blocks = (
        ipaddress.IPv4Network("10.0.0.0/8"),
        ipaddress.IPv4Network("172.16.0.0/12"),
        ipaddress.IPv4Network("192.168.0.0/16"),
    )
    ula_block = ipaddress.IPv6Network("fc00::/7")
    for entry in records[0].get("addr_info", []):
        address = entry.get("local", "")
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            continue
        if isinstance(parsed, ipaddress.IPv4Address) and any(
            parsed in block for block in lan_blocks
        ):
            ipv4 = ipv4 or address
        elif isinstance(parsed, ipaddress.IPv6Address) and parsed in ula_block:
            ipv6 = ipv6 or address
    if ipv4 is None:
        raise RuntimeError(
            f"No private IPv4 address found on {interface!r}. "
            "Connect the Pi to the same trusted LAN as Windows or choose the right interface."
        )
    return ipv4, ipv6


def make_handler(shared):
    class CameraHandler(BaseHTTPRequestHandler):
        def log_message(self, format_, *args):
            # Avoid printing a line for every streamed frame / browser refresh.
            if self.path != "/stream.mjpg":
                super().log_message(format_, *args)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(PAGE)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(PAGE)
            elif path == "/stream.mjpg":
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.send_header("Pragma", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                previous = -1
                try:
                    while not shared.closed:
                        image, seq = shared.next_frame(previous)
                        if image is None:
                            if shared.closed:
                                break
                            continue
                        if seq == previous:
                            continue
                        previous = seq
                        self.wfile.write(b"--frame\r\n")
                        self.wfile.write(b"Content-Type: image/jpeg\r\n")
                        self.wfile.write(f"Content-Length: {len(image)}\r\n\r\n".encode("ascii"))
                        self.wfile.write(image)
                        self.wfile.write(b"\r\n")
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass  # Browser tab closed or network disconnected.
            else:
                self.send_error(404, "Not found")
    return CameraHandler


def main():
    parser = argparse.ArgumentParser(description="Pi AI camera viewer on private LAN IPv4 and optional IPv6")
    parser.add_argument("--interface", default="wlan0",
                        help="Pi network interface, default wlan0 (Wi-Fi)")
    parser.add_argument("--network-check", action="store_true",
                        help="Print available local URLs without starting the camera")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--fire-confidence", type=float, default=0.25)
    parser.add_argument("--smoke-alert-confidence", type=float, default=0.25)
    parser.add_argument("--smoke-preview-confidence", type=float, default=0.10)
    args = parser.parse_args()
    if not (0 < args.smoke_preview_confidence < args.smoke_alert_confidence <= 1
            and 0 < args.fire_confidence <= 1):
        parser.error("Confidence settings must satisfy 0 < tentative < strong <= 1 and 0 < fire <= 1")
    lan_ipv4, lan_ipv6 = private_interface_addresses(args.interface)
    hostname = socket.gethostname().strip() or "raspberrypi"
    print("SAR DRONE - WIFI CAMERA V1.1 NETWORK")
    print("Interface:", args.interface)
    print("Private IPv4:", lan_ipv4)
    print("Private IPv6 ULA:", lan_ipv6 or "not available (IPv4 is enough)")
    print("TRY FROM WINDOWS:")
    print(f"  http://{hostname}.local:{args.port}/  (hostname; may depend on network)")
    print(f"  http://{lan_ipv4}:{args.port}/  (direct IPv4 fallback)")
    if lan_ipv6:
        print(f"  http://[{lan_ipv6}]:{args.port}/  (direct private IPv6 fallback)")
    if args.network_check:
        print("Network check complete. Camera/server not started.")
        return
    if not MODEL_PATH.is_file():
        raise FileNotFoundError(f"Model not found: {MODEL_PATH}")

    # Delay camera/model imports so the HTTP server can be tested without hardware.
    from picamera2 import Picamera2
    from ultralytics import YOLO

    logs_dir = BASE / "live_wifi_v1_1_logs" / datetime.now().strftime("session_%Y%m%d_%H%M%S")
    logs_dir.mkdir(parents=True, exist_ok=True)
    event_file = logs_dir / "candidate_events.csv"
    fire_conf = args.fire_confidence
    smoke_strong_conf = args.smoke_alert_confidence
    smoke_preview_conf = args.smoke_preview_confidence
    history = deque(maxlen=WINDOW_SIZE)
    active = {"fire": False, "smoke": False}
    starts = {"fire": 0, "smoke": 0}
    raw_frames = {"fire": 0, "smoke": 0, "smoke?": 0}
    frames = 0
    samples = 0
    smoothed_fps = None
    last_sample = None
    start_time = perf_counter()

    print("SAR DRONE - RASPBERRY PI LIVE WIFI AI CAMERA V1.1")
    print("Model:", MODEL_PATH)
    print("Thresholds: fire", fire_conf, "strong smoke", smoke_strong_conf,
          "tentative smoke", smoke_preview_conf)
    print("Temporal: 3 of 5 samples ~0.2 s apart, spatial IoU >= 0.30")
    print("No GUI window; browser viewer only. Press Ctrl+C on Pi to exit.")
    print("Warning: Unauthenticated HTTP stream; trusted LAN only.")
    print("Event log:", event_file)

    model = YOLO(str(MODEL_PATH))
    print("Classes:", model.names)
    shared = SharedFrame()
    handler = make_handler(shared)
    servers = []
    try:
        servers.append(IPv4ThreadingServer((lan_ipv4, args.port), handler))
        if lan_ipv6:
            try:
                servers.append(IPv6ThreadingServer((lan_ipv6, args.port), handler))
            except OSError as exc:
                print(f"Note: optional private IPv6 listener unavailable: {exc}")
                print("IPv4 streaming will still work.")
    except BaseException:
        for server in servers:
            server.server_close()
        raise
    server_threads = [threading.Thread(target=srv.serve_forever, daemon=True)
                      for srv in servers]
    camera = None
    camera_started = False
    last_canvas = None
    with event_file.open("w", newline="", encoding="utf-8") as log:
        writer = csv.writer(log)
        writer.writerow(["timestamp", "elapsed_s", "frame", "class", "event", "reason",
                         "fire_threshold", "smoke_threshold"])

        def record(category, event, reason):
            writer.writerow([datetime.now().isoformat(timespec="seconds"),
                             f"{perf_counter() - start_time:.2f}", frames, category,
                             event, reason, f"{fire_conf:.2f}", f"{smoke_strong_conf:.2f}"])
            log.flush()
            print(f"{category.upper()} persistent candidate {event} ({reason})")

        try:
            camera = Picamera2()
            camera.configure(camera.create_preview_configuration(
                main={"size": CAPTURE_SIZE, "format": "RGB888"}
            ))
            camera.start()
            camera_started = True
            sleep(2)
            for thread in server_threads:
                thread.start()
            print("STREAM IS RUNNING. View from Windows using one of the URLs above.")
            print("Pi is processing AI detections; browser is just displaying them.")

            while True:
                frame_start = perf_counter()
                frame = camera.capture_array()
                inference_conf = min(fire_conf, smoke_strong_conf, smoke_preview_conf)
                result = model.predict(source=frame, imgsz=512, conf=inference_conf,
                                       device="cpu", verbose=False)[0]
                frames += 1

                boxes = {"fire": [], "smoke": []}
                flags = {"fire": False, "smoke": False, "smoke?": False}
                annotations = []
                for box in result.boxes:
                    label = str(model.names[int(box.cls.item())]).lower()
                    score = float(box.conf.item())
                    coords = tuple(map(float, box.xyxy[0].tolist()))
                    if label == "fire" and score >= fire_conf:
                        boxes["fire"].append(coords)
                        flags["fire"] = True
                        annotations.append((coords, f"FIRE {score:.2f}", RED))
                    elif label == "smoke" and score >= smoke_strong_conf:
                        boxes["smoke"].append(coords)
                        flags["smoke"] = True
                        annotations.append((coords, f"SMOKE {score:.2f}", BLUE))
                    elif label == "smoke" and score >= smoke_preview_conf:
                        flags["smoke?"] = True
                        annotations.append((coords, f"SMOKE? {score:.2f}", YELLOW))

                for category in raw_frames:
                    raw_frames[category] += int(flags[category])

                now = perf_counter()
                if last_sample is None or now - last_sample >= SAMPLE_INTERVAL:
                    history.append(boxes)
                    samples += 1
                    last_sample = now
                    for category in ("fire", "smoke"):
                        is_active = has_persistent_location(history, category)
                        if is_active != active[category]:
                            active[category] = is_active
                            if is_active:
                                starts[category] += 1
                                record(category, "START", "3_OF_5_MATCH")
                            else:
                                record(category, "END", "NO_LONGER_3_OF_5")

                display = cv2.resize(frame, DISPLAY_SIZE)
                scale_x = DISPLAY_SIZE[0] / frame.shape[1]
                scale_y = DISPLAY_SIZE[1] / frame.shape[0]
                for coords, caption, color in annotations:
                    x1, y1, x2, y2 = coords
                    a = (int(x1 * scale_x), int(y1 * scale_y))
                    b = (int(x2 * scale_x), int(y2 * scale_y))
                    cv2.rectangle(display, a, b, color, 2)
                    draw_text(display, caption, (a[0], max(24, a[1] - 7)), color, 0.65, 2)

                canvas = np.full((HEADER_HEIGHT + DISPLAY_SIZE[1] + FOOTER_HEIGHT,
                                  DISPLAY_SIZE[0], 3), BACKGROUND, dtype=np.uint8)
                canvas[HEADER_HEIGHT:HEADER_HEIGHT + DISPLAY_SIZE[1], :] = display
                elapsed_frame = max(0.001, perf_counter() - frame_start)
                fps = 1.0 / elapsed_frame
                smoothed_fps = fps if smoothed_fps is None else 0.85 * smoothed_fps + 0.15 * fps
                draw_text(canvas, "SAR DRONE  /  LIVE WIFI AI CAMERA", (15, 27), WHITE, 0.74, 2)
                draw_text(canvas,
                          f"FPS {smoothed_fps:.1f}  |  FIRE >= {fire_conf:.2f}"
                          f"  |  SMOKE >= {smoke_strong_conf:.2f}"
                          f"  |  SMOKE? >= {smoke_preview_conf:.2f}",
                          (16, 56), GRAY, 0.55, 1)
                base = HEADER_HEIGHT + DISPLAY_SIZE[1]
                draw_text(canvas, f"RAW FRAMES  Fire: {raw_frames['fire']}   "
                          f"Strong smoke: {raw_frames['smoke']}   "
                          f"Tentative smoke: {raw_frames['smoke?']}   Samples: {samples}",
                          (15, base + 25), WHITE, 0.53, 1)
                categories = [c.upper() for c in ("fire", "smoke") if active[c]]
                status = " + ".join(categories) if categories else "NONE"
                draw_text(canvas, f"PERSISTENT CANDIDATE: {status}  |  NOT VERIFIED",
                          (15, base + 52), YELLOW if categories else GRAY, 0.58, 2)
                draw_text(canvas, "Browser viewing only  |  Experimental model  |  Ctrl+C on Pi to stop",
                          (15, base + 79), GRAY, 0.47, 1)

                last_canvas = canvas
                ok, encoded = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 75])
                if ok:
                    shared.publish(encoded.tobytes())

        except KeyboardInterrupt:
            print("Stopped by Ctrl+C.")
        finally:
            for category in ("fire", "smoke"):
                if active[category]:
                    record(category, "END", "SESSION_END")
            if last_canvas is not None:
                screenshot = logs_dir / "last_annotated_frame.jpg"
                cv2.imwrite(str(screenshot), last_canvas)
                print("Last annotated frame:", screenshot)
            shared.close()
            for server, thread in zip(servers, server_threads):
                if thread.is_alive():
                    server.shutdown()
                server.server_close()
            if camera is not None:
                if camera_started:
                    camera.stop()
                camera.close()
            print("\nSESSION COMPLETE")
            print("Frames analyzed:", frames)
            print("Temporal samples:", samples)
            print("Raw fire frames:", raw_frames["fire"])
            print("Strong smoke frames:", raw_frames["smoke"])
            print("Tentative smoke frames:", raw_frames["smoke?"])
            print("Persistent FIRE candidate starts:", starts["fire"])
            print("Persistent SMOKE candidate starts:", starts["smoke"])
            print("Event log:", event_file)
            print("Camera closed safely.")


if __name__ == "__main__":
    main()
