"""SAR UAV live object-detection demo.

Add this file alongside the existing src/poster_demo.py in the SAR-AI-Camera
repository. It reuses the existing Hailo/GStreamer pipeline and camera GUI,
but draws bounding boxes and detection labels without recording video.

Requires the Raspberry Pi 5 Hailo Apps environment used by poster_demo.py.
This file intentionally does not import any parked-car surveillance modules.
"""

import multiprocessing as mp
import os
import threading
from pathlib import Path

# Original repo's pipeline classes; leave poster_demo.py unchanged.
from poster_demo import (
    PosterDemoApp,
    PosterDemoData,
    display_loop,
    draw_label,
    push_latest_frame,
    watch_for_stop,
)

import cv2
import hailo
from gi.repository import Gst
from hailo_apps.python.core.common.buffer_utils import get_numpy_from_buffer


MIN_CONFIDENCE = float(os.getenv("SAR_DEMO_MIN_CONFIDENCE", "0.50"))
PERSON_ONLY = os.getenv("SAR_DEMO_PERSON_ONLY", "0").strip().lower() in (
    "1", "true", "yes", "on"
)

SAR_CLASSES = {
    item.strip().lower()
    for item in os.getenv(
        "SAR_DEMO_CLASSES",
        "person,car,truck,motorcycle,bus,boat"
    ).split(",")
    if item.strip()
}

def bbox_pixels(bbox, width, height):
    """Convert a Hailo normalized bounding box to clamped pixel corners."""
    x1 = round(float(bbox.xmin()) * width)
    y1 = round(float(bbox.ymin()) * height)
    x2 = round((float(bbox.xmin()) + float(bbox.width())) * width)
    y2 = round((float(bbox.ymin()) + float(bbox.height())) * height)
    if width <= 0 or height <= 0:
        return None
    x1 = min(max(0, x1), width - 1)
    y1 = min(max(0, y1), height - 1)
    x2 = min(max(0, x2), width - 1)
    y2 = min(max(0, y2), height - 1)
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2, y2)


class UAVDemoApp(PosterDemoApp):
    """Keep the partner's detection pipeline; replace only its frame overlay."""
    def get_pipeline_string(self):
        pipeline = super().get_pipeline_string()

        pipeline = pipeline.replace(
            "hailooverlay name=ui_sink_overlay",
            "identity name=ui_sink_overlay"
        )


        return pipeline
    def on_new_sample(self, sink):
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK

        buffer = sample.get_buffer()
        caps = sample.get_caps()
        if buffer is None or caps is None:
            return Gst.FlowReturn.OK

        structure = caps.get_structure(0)
        fmt = structure.get_value("format")
        width = int(structure.get_value("width"))
        height = int(structure.get_value("height"))

        try:
            frame = get_numpy_from_buffer(buffer, fmt, width, height)
        except Exception as exc:
            print(f"Frame read error: {exc}")
            return Gst.FlowReturn.OK

        # Same color conversion as the repository's original poster demo.
        frame = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)

        try:
            roi = hailo.get_roi_from_buffer(buffer)
            detections = roi.get_objects_typed(hailo.HAILO_DETECTION)
        except Exception as exc:
            print(f"Detection read error: {exc}")
            detections = []

        count = 0
        people = 0
        for detection in detections:
            label = str(detection.get_label() or "object")
            confidence = float(detection.get_confidence())
            if confidence < MIN_CONFIDENCE:
                continue
            if PERSON_ONLY and label.lower() != "person":
                continue
            if label.strip().lower() not in SAR_CLASSES:
                continue

            corners = bbox_pixels(detection.get_bbox(), width, height)
            if corners is None:
                continue
            count += 1
            if label.lower() == "person":
                people += 1
            x1, y1, x2, y2 = corners
            color = (0, 220, 0) if label.lower() == "person" else (0, 190, 255)
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            # Place label inside the frame even for boxes near the top edge.
            text_y = max(24, y1 - 8)
            draw_label(
                frame, f"{label} {confidence:.0%}", x1 + 8, text_y,
                scale=0.55, fg=(255, 255, 255), bg=(0, 0, 0), thickness=1
            )

        draw_label(
            frame, "SAR UAV | AI Camera Demo", 16, 32,
            scale=0.65, fg=(255, 255, 255), bg=(0, 0, 0), thickness=2
        )
        draw_label(
            frame, f"Objects: {count}  |  People: {people}", 16, 64,
            scale=0.55, fg=(0, 240, 120), bg=(0, 0, 0), thickness=1
        )
        push_latest_frame(self.user_data.display_queue, frame)
        return Gst.FlowReturn.OK


def display_loop(display_queue, stop_event):
    import queue
    import time

    name = "SAR UAV Camera Test"
    cv2.namedWindow(name, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(name, 960, 540)

    start = time.monotonic()

    try:
        while not stop_event.is_set():
            if time.monotonic() - start > 300:
                break

            try:
                frame = display_queue.get(timeout=0.1)
            except queue.Empty:
                cv2.waitKey(1)
                continue

            if frame is None:
                break

            frame = cv2.resize(frame, (960, 540))
            cv2.imshow(name, frame)

            key = cv2.waitKey(1) & 0xFF
            if key in (27, ord("q")):
                break
    finally:
        stop_event.set()
        cv2.destroyAllWindows()

def main():
    # The original poster_demo.py looks for .env next to the repo root.
    project_root = Path(__file__).resolve().parent.parent
    env_file = project_root / ".env"
    if env_file.exists():
        os.environ["HAILO_ENV_FILE"] = str(env_file)

    user_data = PosterDemoData()
    display_process = mp.Process(
        target=display_loop,
        args=(user_data.display_queue, user_data.stop_event),
        daemon=True,
    )
    display_process.start()

    try:
        app = UAVDemoApp(user_data)
        stop_thread = threading.Thread(
            target=watch_for_stop,
            args=(app, user_data.stop_event),
            daemon=True,
        )
        stop_thread.start()
        try:
            app.run()
        except SystemExit:
            pass
    finally:
        user_data.stop_event.set()
        try:
            user_data.display_queue.put_nowait(None)
        except Exception:
            pass
        if display_process.is_alive():
            display_process.terminate()
        display_process.join(timeout=2)


if __name__ == "__main__":
    main()
