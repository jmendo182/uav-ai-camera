import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

os.environ["GST_PLUGIN_FEATURE_RANK"] = "vaapidecodebin:NONE"

import gi
gi.require_version("Gst", "1.0")

from gi.repository import Gst
import hailo

from clip_state import ClipState
from config import BITRATE, DEVICE, FPS, HEIGHT, RECORDINGS_DIRNAME, WIDTH
from logger import EventLogger
from utils import bytes_to_gb, ensure_dir, get_free_space_bytes, get_mountpoint

from hailo_apps.python.core.gstreamer.gstreamer_app import app_callback_class
from hailo_apps.python.core.gstreamer.gstreamer_helper_pipelines import (
    INFERENCE_PIPELINE,
    INFERENCE_PIPELINE_WRAPPER,
    OVERLAY_PIPELINE,
    TRACKER_PIPELINE,
    USER_CALLBACK_PIPELINE,
)
from hailo_apps.python.pipeline_apps.detection.detection_pipeline import (
    GStreamerDetectionApp,
)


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


class IntegratedProbeApp(GStreamerDetectionApp):
    def __init__(self, app_callback, user_data, output_path: Path):
        self.output_path = output_path
        super().__init__(app_callback, user_data)

    def get_pipeline_string(self):
        source_pipeline = self.get_source_pipeline(
            video_width=WIDTH,
            video_height=HEIGHT,
            frame_rate=FPS,
        )

        detection_pipeline = INFERENCE_PIPELINE(
            hef_path=self.hef_path,
            post_process_so=self.post_process_so,
            post_function_name=self.post_function_name,
            batch_size=self.batch_size,
            config_json=self.labels_json,
            additional_params=self.thresholds_str,
        )

        detection_pipeline_wrapper = INFERENCE_PIPELINE_WRAPPER(detection_pipeline)
        tracker_pipeline = TRACKER_PIPELINE(class_id=1)
        user_callback_pipeline = USER_CALLBACK_PIPELINE()

        recording_pipeline = (
            f"tee name=record_tee "
            f"record_tee. ! "
            f"{OVERLAY_PIPELINE(name='record_overlay')} ! "
            f"queue name=record_videoconvert_q leaky=no max-size-buffers=0 max-size-bytes=0 max-size-time=0 ! "
            f"videoconvert name=record_videoconvert n-threads=2 qos=false ! "
            f"video/x-raw,format=I420 ! "
            f"queue name=record_encoder_q leaky=no max-size-buffers=0 max-size-bytes=0 max-size-time=0 ! "
            f"openh264enc bitrate={BITRATE} rate-control=bitrate multi-thread=4 ! "
            f"h264parse ! "
            f"matroskamux ! "
            f"filesink location={self.output_path} sync=false async=false"
        )

        pipeline_string = (
            f"{source_pipeline} ! "
            f"{detection_pipeline_wrapper} ! "
            f"{tracker_pipeline} ! "
            f"{user_callback_pipeline} ! "
            f"{recording_pipeline}"
        )

        print("\n--- Integrated probe pipeline ---")
        print(pipeline_string)
        print("--------------------------------\n")
        return pipeline_string


def main():
    mountpoint = get_mountpoint(DEVICE)
    recordings_dir = mountpoint / RECORDINGS_DIRNAME
    ensure_dir(recordings_dir)

    clip_id = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    output_path = recordings_dir / f"{clip_id}_integrated_probe.mkv"

    log_path = recordings_dir / "events.jsonl"
    state_path = recordings_dir / "current_clip.json"

    event_logger = EventLogger(log_path)
    clip_state = ClipState(state_path)
    user_data = DetectionAppData(state_path, event_logger)

    started_at_epoch = time.time()
    free_gb_before = round(bytes_to_gb(get_free_space_bytes(recordings_dir)), 2)

    clip_state.write(
        clip_id=clip_id,
        filename=output_path.name,
        path=str(output_path),
        status="recording",
        started_at_epoch=started_at_epoch,
        mode="integrated_probe",
    )

    event_logger.log(
        "app_start",
        mode="integrated_probe",
        mountpoint=str(mountpoint),
        recordings_dir=str(recordings_dir),
        log_path=str(log_path),
        state_path=str(state_path),
        output_path=str(output_path),
        free_gb_before=free_gb_before,
        width=WIDTH,
        height=HEIGHT,
        fps=FPS,
        bitrate=BITRATE,
    )

    event_logger.log(
        "clip_start",
        clip_id=clip_id,
        filename=output_path.name,
        path=str(output_path),
        mode="integrated_probe",
        width=WIDTH,
        height=HEIGHT,
        fps=FPS,
        bitrate=BITRATE,
        free_gb_before=free_gb_before,
    )

    app = IntegratedProbeApp(app_callback, user_data, output_path)

    stop_reason = "unknown"

    try:
        app.run()
        stop_reason = "normal_exit"
    except KeyboardInterrupt:
        stop_reason = "keyboard_interrupt"
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 0
        stop_reason = "system_exit" if code == 0 else f"system_exit_{code}"
    except Exception as exc:
        stop_reason = "error_exit"
        event_logger.log("error", message=str(exc))
        raise
    finally:
        finished_at_epoch = time.time()
        duration_sec = round(finished_at_epoch - started_at_epoch, 2)
        file_exists = output_path.exists()
        file_size_bytes = output_path.stat().st_size if file_exists else 0
        free_gb_after = round(bytes_to_gb(get_free_space_bytes(recordings_dir)), 2)

        clip_state.write(
            clip_id=clip_id,
            filename=output_path.name,
            path=str(output_path),
            status="completed" if file_exists else "error",
            started_at_epoch=started_at_epoch,
            finished_at_epoch=finished_at_epoch,
            mode="integrated_probe",
        )

        event_logger.log(
            "clip_finish",
            clip_id=clip_id,
            filename=output_path.name,
            path=str(output_path),
            status="completed" if file_exists else "error",
            duration_sec=duration_sec,
            file_exists=file_exists,
            size_bytes=file_size_bytes,
            free_gb_after=free_gb_after,
            mode="integrated_probe",
        )

        event_logger.log(
            "app_stop",
            reason=stop_reason,
            mode="integrated_probe",
        )

        print(f"Output file: {output_path}")
        print(f"File exists: {file_exists}")
        print(f"File size: {file_size_bytes} bytes")


if __name__ == "__main__":
    main()
