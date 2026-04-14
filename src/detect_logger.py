import json
import os
from pathlib import Path
from typing import Any

os.environ["GST_PLUGIN_FEATURE_RANK"] = "vaapidecodebin:NONE"

import gi
gi.require_version("Gst", "1.0")

from gi.repository import Gst
import hailo

from hailo_apps.python.core.gstreamer.gstreamer_app import app_callback_class
from hailo_apps.python.pipeline_apps.detection.detection_pipeline import (
    GStreamerDetectionApp,
)

from logger import EventLogger


class DetectionAppData(app_callback_class):
    def __init__(self, state_path: Path, event_logger: EventLogger):
        super().__init__()
        self.state_path = state_path
        self.event_logger = event_logger

    def read_clip_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {}
        try:
            with self.state_path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}


def app_callback(element, buffer, user_data: DetectionAppData):
    if buffer is None:
        return Gst.PadProbeReturn.OK

    frame_idx = user_data.increment()

    try:
        roi = hailo.get_roi_from_buffer(buffer)
        detections = roi.get_objects_typed(hailo.HAILO_DETECTION)
    except Exception as exc:
        user_data.event_logger.log(
            "error",
            message=f"Failed to read detections from buffer: {exc}",
        )
        return Gst.PadProbeReturn.OK

    clip_state = user_data.read_clip_state()
    clip_id = clip_state.get("clip_id")
    filename = clip_state.get("filename")
    path = clip_state.get("path")
    clip_status = clip_state.get("status")

    for detection in detections:
        label = detection.get_label()
        confidence = float(detection.get_confidence())

        if label != "person":
            continue

        track_id = None
        unique_ids = detection.get_objects_typed(hailo.HAILO_UNIQUE_ID)
        if len(unique_ids) == 1:
            track_id = unique_ids[0].get_id()

        bbox = detection.get_bbox()

        user_data.event_logger.log(
            "detection",
            clip_id=clip_id,
            filename=filename,
            path=path,
            clip_status=clip_status,
            label=label,
            confidence=round(confidence, 4),
            track_id=track_id,
            frame_idx=frame_idx,
            bbox={
                "xmin": round(float(bbox.xmin()), 4),
                "ymin": round(float(bbox.ymin()), 4),
                "width": round(float(bbox.width()), 4),
                "height": round(float(bbox.height()), 4),
            },
        )

    return Gst.PadProbeReturn.OK


def main():
    recordings_dir = Path(os.environ["AI_CAMERA_RECORDINGS_DIR"])
    state_path = recordings_dir / "current_clip.json"
    log_path = recordings_dir / "events.jsonl"

    event_logger = EventLogger(log_path)
    user_data = DetectionAppData(state_path, event_logger)

    app = GStreamerDetectionApp(app_callback, user_data)
    app.run()


if __name__ == "__main__":
    main()