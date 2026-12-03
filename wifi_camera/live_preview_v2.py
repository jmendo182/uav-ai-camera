#!/usr/bin/env python3
"""SAR Drone Raspberry Pi 5 - live fire/smoke preview, Version 2.

Uses the Pi Camera Module 3 and the user's existing YOLO11n best.pt.
Runs on Pi CPU; V1 and model files are never modified.
"""
from collections import deque
from datetime import datetime
from pathlib import Path
from time import perf_counter, sleep
import csv

import cv2
import numpy as np
from picamera2 import Picamera2
from ultralytics import YOLO

BASE = Path.home() / "sar_drone_ai"
MODEL_PATH = BASE / "models" / "best.pt"
CAPTURE_SIZE = (640, 360)  # Width, height; keep inference affordable on Pi CPU.
DISPLAY_WIDTH = 960       # Upscale for viewing; does NOT increase inference resolution.
DISPLAY_HEIGHT = 540
HEADER_HEIGHT = 70
FOOTER_HEIGHT = 92
SAMPLE_INTERVAL = 0.20
IOU_THRESHOLD = 0.30
WINDOW_SIZE = 5
REQUIRED_MATCHES = 3

# All colors use OpenCV's BGR order.
RED = (50, 55, 235)
BLUE = (245, 160, 40)
YELLOW = (0, 210, 255)
WHITE = (245, 245, 245)
GRAY = (180, 185, 193)
BACKGROUND = (24, 26, 33)


def overlap_iou(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    intersection = max(0, x2 - x1) * max(0, y2 - y1)
    area_a = max(0, a[2] - a[0]) * max(0, a[3] - a[1])
    area_b = max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0


def has_persistent_location(history, category):
    """3 of up to 5 *different samples* must contain a box at similar location."""
    if len(history) < REQUIRED_MATCHES:
        return False
    anchors = [box for sample in history for box in sample[category]]
    for anchor in anchors:
        matches = sum(
            any(overlap_iou(anchor, box) >= IOU_THRESHOLD for box in sample[category])
            for sample in history
        )
        if matches >= REQUIRED_MATCHES:
            return True
    return False


def draw_text(image, text, point, color=WHITE, scale=0.52, thickness=1):
    cv2.putText(image, text, point, cv2.FONT_HERSHEY_SIMPLEX,
                scale, color, thickness, cv2.LINE_AA)


def main():
    if not MODEL_PATH.is_file():
        raise FileNotFoundError(f"Model not found: {MODEL_PATH}")

    logs_dir = BASE / "live_v2_logs" / datetime.now().strftime("session_%Y%m%d_%H%M%S")
    logs_dir.mkdir(parents=True, exist_ok=True)
    event_file = logs_dir / "candidate_events.csv"

    fire_conf = 0.25
    smoke_preview_conf = 0.10
    smoke_strong_conf = 0.25
    show_tentative = True
    history = deque(maxlen=WINDOW_SIZE)
    active = {"fire": False, "smoke": False}
    candidate_starts = {"fire": 0, "smoke": 0}
    raw_frames = {"fire": 0, "smoke": 0, "smoke?": 0}
    frames = 0
    samples = 0
    last_sample = None
    smoothed_fps = None
    start = perf_counter()
    window_title = "SAR DRONE - RASPBERRY PI AI CAMERA V2"

    print("SAR DRONE - RASPBERRY PI LIVE AI CAMERA V2")
    print("-----------------------------------------")
    print("Model:", MODEL_PATH)
    print("Fire >= 0.25 | Strong smoke >= 0.25 | Tentative smoke >= 0.10")
    print("Temporal: 3 of 5 samples, about 0.2 seconds apart, spatial IoU >= 0.30")
    print("F/G: fire -/+ | J/K: smoke -/+ | 1: 0.25 | 2: 0.50")
    print("P: tentative on/off | S: screenshot | Q: quit")
    print("Event log:", event_file)
    print("Experimental candidates; not verified emergency alerts.")

    model = YOLO(str(MODEL_PATH))
    print("Model classes:", model.names)

    with event_file.open("w", newline="", encoding="utf-8") as log:
        writer = csv.writer(log)
        writer.writerow(["timestamp", "elapsed_s", "frame", "class", "event", "reason",
                         "fire_threshold", "smoke_threshold"])

        def record(category, event, reason):
            writer.writerow([datetime.now().isoformat(timespec="seconds"),
                             f"{perf_counter() - start:.2f}", frames, category,
                             event, reason, f"{fire_conf:.2f}", f"{smoke_strong_conf:.2f}"])
            log.flush()
            print(f"{category.upper()} persistent candidate {event} ({reason})")

        def reset_temporal(reason):
            nonlocal last_sample
            for category in ("fire", "smoke"):
                if active[category]:
                    record(category, "END", reason)
                active[category] = False
            history.clear()
            last_sample = None

        camera = Picamera2()
        running = False
        try:
            camera.configure(camera.create_preview_configuration(
                main={"size": CAPTURE_SIZE, "format": "RGB888"}
            ))
            camera.start()
            running = True
            sleep(2)

            cv2.namedWindow(window_title, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(window_title,
                             DISPLAY_WIDTH, HEADER_HEIGHT + DISPLAY_HEIGHT + FOOTER_HEIGHT)
            print("Live preview open on HDMI monitor.")

            while True:
                frame_start = perf_counter()
                frame = camera.capture_array()
                # Picamera2 RGB888 capture produces BGR byte order for OpenCV/YOLO.
                threshold_for_inference = min(fire_conf, smoke_preview_conf, smoke_strong_conf)
                result = model.predict(
                    source=frame, imgsz=512, conf=threshold_for_inference,
                    device="cpu", verbose=False
                )[0]
                frames += 1

                boxes = {"fire": [], "smoke": []}
                counts_this_frame = {"fire": False, "smoke": False, "smoke?": False}
                annotations = []
                for box in result.boxes:
                    label = model.names[int(box.cls.item())].lower()
                    score = float(box.conf.item())
                    coords = tuple(map(float, box.xyxy[0].tolist()))
                    if label == "fire" and score >= fire_conf:
                        boxes["fire"].append(coords)
                        counts_this_frame["fire"] = True
                        annotations.append((coords, f"FIRE {score:.2f}", RED))
                    elif label == "smoke" and score >= smoke_strong_conf:
                        boxes["smoke"].append(coords)
                        counts_this_frame["smoke"] = True
                        annotations.append((coords, f"SMOKE {score:.2f}", BLUE))
                    elif label == "smoke" and score >= smoke_preview_conf:
                        counts_this_frame["smoke?"] = True
                        if show_tentative:
                            annotations.append((coords, f"SMOKE? {score:.2f}", YELLOW))

                for category in raw_frames:
                    raw_frames[category] += int(counts_this_frame[category])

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
                                candidate_starts[category] += 1
                                record(category, "START", "3_OF_5_MATCH")
                            else:
                                record(category, "END", "NO_LONGER_3_OF_5")

                # Display is 960x540, while inference continues at 640x360.
                display = cv2.resize(frame, (DISPLAY_WIDTH, DISPLAY_HEIGHT))
                scale_x = DISPLAY_WIDTH / frame.shape[1]
                scale_y = DISPLAY_HEIGHT / frame.shape[0]
                for coords, caption, color in annotations:
                    x1, y1, x2, y2 = coords
                    a = (int(x1 * scale_x), int(y1 * scale_y))
                    b = (int(x2 * scale_x), int(y2 * scale_y))
                    cv2.rectangle(display, a, b, color, 2)
                    ty = max(24, a[1] - 7)
                    draw_text(display, caption, (a[0], ty), color, 0.65, 2)

                canvas = np.full((HEADER_HEIGHT + DISPLAY_HEIGHT + FOOTER_HEIGHT,
                                  DISPLAY_WIDTH, 3), BACKGROUND, dtype=np.uint8)
                canvas[HEADER_HEIGHT:HEADER_HEIGHT + DISPLAY_HEIGHT, :] = display

                elapsed_frame = max(0.001, perf_counter() - frame_start)
                instant_fps = 1.0 / elapsed_frame
                smoothed_fps = (instant_fps if smoothed_fps is None
                                else 0.85 * smoothed_fps + 0.15 * instant_fps)

                draw_text(canvas, "SAR DRONE  /  LIVE AI CAMERA V2", (15, 27), WHITE, 0.76, 2)
                draw_text(canvas, f"FPS {smoothed_fps:.1f}  |  FIRE >= {fire_conf:.2f}"
                          f"  |  SMOKE >= {smoke_strong_conf:.2f}"
                          f"  |  SMOKE? >= {smoke_preview_conf:.2f}",
                          (16, 56), GRAY, 0.55, 1)

                base = HEADER_HEIGHT + DISPLAY_HEIGHT
                draw_text(canvas,
                          f"RAW FRAMES  Fire: {raw_frames['fire']}   "
                          f"Strong smoke: {raw_frames['smoke']}   "
                          f"Tentative smoke: {raw_frames['smoke?']}   Samples: {samples}",
                          (15, base + 25), WHITE, 0.53, 1)
                categories = [c.upper() for c in ("fire", "smoke") if active[c]]
                status = " + ".join(categories) if categories else "NONE"
                draw_text(canvas, f"PERSISTENT CANDIDATE: {status}  |  NOT VERIFIED",
                          (15, base + 52), YELLOW if categories else GRAY, 0.58, 2)
                draw_text(canvas, "F/G fire  J/K smoke  1/2 presets  P tentative  S screenshot  Q quit",
                          (15, base + 79), GRAY, 0.47, 1)

                cv2.imshow(window_title, canvas)
                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                if key == ord("s"):
                    path = logs_dir / f"screenshot_{datetime.now():%H%M%S_%f}.jpg"
                    cv2.imwrite(str(path), canvas)
                    print("Screenshot saved:", path)
                elif key == ord("p"):
                    show_tentative = not show_tentative
                    print("Tentative boxes visible:", show_tentative)
                elif key in (ord("1"), ord("2"), ord("f"), ord("g"), ord("j"), ord("k")):
                    prior = (fire_conf, smoke_strong_conf)
                    if key == ord("1"):
                        fire_conf, smoke_strong_conf = 0.25, 0.25
                    elif key == ord("2"):
                        fire_conf, smoke_strong_conf = 0.50, 0.50
                    elif key == ord("f"):
                        fire_conf = max(0.05, round(fire_conf - 0.05, 2))
                    elif key == ord("g"):
                        fire_conf = min(0.95, round(fire_conf + 0.05, 2))
                    elif key == ord("j"):
                        smoke_strong_conf = max(smoke_preview_conf + 0.05,
                                                round(smoke_strong_conf - 0.05, 2))
                    elif key == ord("k"):
                        smoke_strong_conf = min(0.95, round(smoke_strong_conf + 0.05, 2))
                    if (fire_conf, smoke_strong_conf) != prior:
                        reset_temporal("THRESHOLD_CHANGE")
                    print(f"Thresholds: fire={fire_conf:.2f}, strong smoke={smoke_strong_conf:.2f}")

        except KeyboardInterrupt:
            print("Stopped by Ctrl+C.")
        finally:
            reset_temporal("SESSION_END")
            if running:
                camera.stop()
            camera.close()
            cv2.destroyAllWindows()
            print("\nSESSION COMPLETE")
            print("Frames analyzed:", frames)
            print("Temporal samples:", samples)
            print("Raw fire frames:", raw_frames["fire"])
            print("Strong smoke frames:", raw_frames["smoke"])
            print("Tentative smoke frames:", raw_frames["smoke?"])
            print("Persistent FIRE candidate starts:", candidate_starts["fire"])
            print("Persistent SMOKE candidate starts:", candidate_starts["smoke"])
            print("Event log:", event_file)
            print("Camera closed safely.")


if __name__ == "__main__":
    main()
