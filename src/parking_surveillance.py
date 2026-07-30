from __future__ import annotations

import fcntl
import os
import shutil
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

os.environ["GST_PLUGIN_FEATURE_RANK"] = "vaapidecodebin:NONE"

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

import hailo

from config import (
    BITRATE,
    DETECTION_LOG_INTERVAL_SECONDS,
    DEVICE,
    FPS,
    HEIGHT,
    MIN_FREE_SPACE_GB,
    PERSON_CONFIDENCE,
    PERSON_CONFIRM_FRAMES,
    PERSON_GONE_SECONDS,
    POSTBUFFER_SECONDS,
    PREBUFFER_SECONDS,
    RAM_BUFFER_ROOT,
    RAM_SEGMENT_SECONDS,
    RECORDINGS_DIRNAME,
    WIDTH,
)
from surveillance_core import DetectionGate, EventStore, RamSegment
from utils import get_mountpoint

from hailo_apps.python.core.gstreamer.gstreamer_app import app_callback_class
from hailo_apps.python.core.gstreamer.gstreamer_helper_pipelines import (
    INFERENCE_PIPELINE,
    INFERENCE_PIPELINE_WRAPPER,
    TRACKER_PIPELINE,
    USER_CALLBACK_PIPELINE,
)
from hailo_apps.python.pipeline_apps.detection.detection_pipeline import (
    GStreamerDetectionApp,
)


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.environ.get(name, str(default))))
    except ValueError:
        return max(minimum, default)


CAPTURE_WIDTH = _env_int("AI_CAMERA_CAPTURE_WIDTH", 1280)
CAPTURE_HEIGHT = _env_int("AI_CAMERA_CAPTURE_HEIGHT", 720)
ENCODER_THREADS = _env_int("AI_CAMERA_ENCODER_THREADS", 2)
IDLE_INFERENCE_FPS = min(FPS, _env_int("AI_CAMERA_IDLE_INFERENCE_FPS", 2))
CANDIDATE_INFERENCE_FPS = min(
    FPS, _env_int("AI_CAMERA_CANDIDATE_INFERENCE_FPS", FPS)
)
EVENT_INFERENCE_FPS = min(FPS, _env_int("AI_CAMERA_EVENT_INFERENCE_FPS", 3))


class ParkingSurveillanceData(app_callback_class):
    def __init__(self, event_store: EventStore) -> None:
        super().__init__()
        self.event_store = event_store
        self.detection_gate = DetectionGate(
            confidence_threshold=PERSON_CONFIDENCE,
            confirm_frames=PERSON_CONFIRM_FRAMES,
            gone_seconds=PERSON_GONE_SECONDS,
            sample_interval_seconds=DETECTION_LOG_INTERVAL_SECONDS,
        )
        self._inference_rate_callback = None
        self._requested_inference_fps = IDLE_INFERENCE_FPS

    def set_inference_rate_callback(self, callback) -> None:
        self._inference_rate_callback = callback
        callback(self._requested_inference_fps)

    def request_inference_rate(self, fps: int) -> None:
        fps = max(1, min(FPS, int(fps)))
        if fps == self._requested_inference_fps:
            return
        self._requested_inference_fps = fps
        if self._inference_rate_callback is not None:
            self._inference_rate_callback(fps)


def _detection_detail(detection: Any) -> dict[str, Any]:
    bbox = detection.get_bbox()
    track_id = None
    unique_ids = detection.get_objects_typed(hailo.HAILO_UNIQUE_ID)
    if len(unique_ids) == 1:
        track_id = int(unique_ids[0].get_id())

    return {
        "confidence": round(float(detection.get_confidence()), 4),
        "track_id": track_id,
        "bbox": {
            "xmin": round(float(bbox.xmin()), 4),
            "ymin": round(float(bbox.ymin()), 4),
            "width": round(float(bbox.width()), 4),
            "height": round(float(bbox.height()), 4),
        },
    }


def app_callback(element, buffer, user_data: ParkingSurveillanceData):
    if buffer is None:
        return Gst.PadProbeReturn.OK

    user_data.increment()
    now = time.time()

    try:
        roi = hailo.get_roi_from_buffer(buffer)
        detections = roi.get_objects_typed(hailo.HAILO_DETECTION)
    except Exception as exc:
        print(f"Detection parse error: {exc}")
        return Gst.PadProbeReturn.OK

    person_details = [
        _detection_detail(detection)
        for detection in detections
        if detection.get_label() == "person"
    ]
    confidences = [detail["confidence"] for detail in person_details]

    transitions = user_data.detection_gate.process_frame(
        confidences=confidences,
        now=now,
        detection_details=person_details,
    )

    has_candidate = any(value >= PERSON_CONFIDENCE for value in confidences)
    if user_data.detection_gate.confirmed:
        user_data.request_inference_rate(EVENT_INFERENCE_FPS)
    elif has_candidate:
        user_data.request_inference_rate(CANDIDATE_INFERENCE_FPS)
    else:
        user_data.request_inference_rate(IDLE_INFERENCE_FPS)

    for transition in transitions:
        user_data.event_store.submit_transition(transition)
        if transition.kind == "person_started":
            print(
                "Person confirmed: "
                f"count={transition.person_count} "
                f"confidence={transition.max_confidence:.2f}"
            )
        elif transition.kind == "person_gone":
            print(
                "Person considered gone; "
                f"capturing {POSTBUFFER_SECONDS:.0f}s post-event buffer"
            )

    return Gst.PadProbeReturn.OK


class ParkingSurveillanceApp(GStreamerDetectionApp):
    def __init__(
        self,
        user_data: ParkingSurveillanceData,
        ram_session_dir: Path,
    ) -> None:
        self.user_data = user_data
        self.ram_session_dir = ram_session_dir
        self.segment_duration_ns = int(RAM_SEGMENT_SECONDS * 1_000_000_000)
        self._segment_lock = threading.Lock()
        self._current_segment: dict[str, Any] | None = None
        self._connected_sink_id: int | None = None
        self._inference_rate_element = None
        super().__init__(app_callback, user_data)
        self.batch_size = _env_int(
            "AI_CAMERA_HAILO_BATCH_SIZE", int(self.batch_size), minimum=1
        )

    def get_pipeline_string(self):
        source_pipeline = self.get_source_pipeline(
            video_width=CAPTURE_WIDTH,
            video_height=CAPTURE_HEIGHT,
            frame_rate=FPS,
            sync=True,
        )

        # The installed Hailo USB-camera helper hardcodes MJPEG capture
        # to 30 FPS. Replace that source cap so AI_CAMERA_FPS controls
        # the camera, decoding, inference, and recording rates.
        source_pipeline = source_pipeline.replace(
            "image/jpeg, framerate=30/1",
            f"image/jpeg, framerate={FPS}/1",
        )

        detection_pipeline = INFERENCE_PIPELINE(
            hef_path=self.hef_path,
            post_process_so=self.post_process_so,
            post_function_name=self.post_function_name,
            batch_size=_env_int(
                "AI_CAMERA_HAILO_BATCH_SIZE",
                int(self.batch_size),
                minimum=1,
            ),
            config_json=self.labels_json,
            additional_params=self.thresholds_str,
        )

        detection_wrapper = INFERENCE_PIPELINE_WRAPPER(detection_pipeline)
        tracker_pipeline = TRACKER_PIPELINE(class_id=1)
        callback_pipeline = USER_CALLBACK_PIPELINE()
        placeholder = self.ram_session_dir / "buffer-%05d.mkv"

        # No overlay element is used: event recordings remain clean video.
        recording_pipeline = (
            "queue name=parking_record_q leaky=no "
            "max-size-buffers=0 max-size-bytes=0 max-size-time=0 ! "
            "videoconvert name=parking_videoconvert n-threads=2 qos=false ! "
            "video/x-raw,format=I420 ! "
            "queue name=parking_encoder_q leaky=no "
            "max-size-buffers=0 max-size-bytes=0 max-size-time=0 ! "
            f"openh264enc bitrate={BITRATE} rate-control=bitrate "
            f"multi-thread={ENCODER_THREADS} gop-size={FPS} enable-frame-skip=false ! "
            "h264parse config-interval=-1 ! "
            "splitmuxsink name=parking_ram_sink "
            "muxer-factory=matroskamux "
            f"location={placeholder} "
            f"max-size-time={self.segment_duration_ns} "
            "max-size-bytes=0 send-keyframe-requests=true "
            "async-finalize=true"
        )

        # Recording stays at the configured camera FPS while the Hailo branch
        # dynamically changes between idle, candidate, and active-event rates.
        pipeline = (
            f"{source_pipeline} ! "
            "videoscale name=parking_output_scale n-threads=1 qos=false ! "
            f"video/x-raw,width={WIDTH},height={HEIGHT} ! "
            "tee name=parking_source_tee "
            "parking_source_tee. ! queue name=parking_record_branch_q "
            "leaky=no max-size-buffers=5 max-size-bytes=0 max-size-time=0 ! "
            f"{recording_pipeline} "
            "parking_source_tee. ! queue name=parking_inference_branch_q "
            "leaky=downstream max-size-buffers=2 max-size-bytes=0 max-size-time=0 ! "
            "videorate name=parking_inference_videorate drop-only=true "
            f"max-rate={IDLE_INFERENCE_FPS} ! "
            f"{detection_wrapper} ! "
            f"{tracker_pipeline} ! "
            f"{callback_pipeline} ! "
            "fakesink name=parking_detection_sink sync=false async=false"
        )

        print("\n--- Parking surveillance pipeline ---")
        print(pipeline)
        print("-------------------------------------\n")
        return pipeline

    def create_pipeline(self):
        super().create_pipeline()
        self._connect_record_sink()

    def _on_pipeline_rebuilt(self):
        self._connect_record_sink()

    def _connect_record_sink(self) -> None:
        if self.pipeline is None:
            return
        sink = self.pipeline.get_by_name("parking_ram_sink")
        if sink is None:
            raise RuntimeError("parking_ram_sink not found in GStreamer pipeline")

        sink_identity = id(sink)
        if self._connected_sink_id == sink_identity:
            return
        sink.connect("format-location", self.on_format_location)
        self._connected_sink_id = sink_identity

        rate_element = self.pipeline.get_by_name("parking_inference_videorate")
        if rate_element is None:
            raise RuntimeError("parking_inference_videorate not found")
        self._inference_rate_element = rate_element
        self.user_data.set_inference_rate_callback(self.set_inference_rate)
        print("Connected RAM splitmuxsink callback")

    def set_inference_rate(self, fps: int) -> None:
        if self._inference_rate_element is None:
            return
        fps = max(1, min(FPS, int(fps)))
        current = int(self._inference_rate_element.get_property("max-rate"))
        if current == fps:
            return
        self._inference_rate_element.set_property("max-rate", fps)
        print(f"Inference rate changed: {current} -> {fps} FPS")

    def on_format_location(self, splitmux, fragment_id: int):
        now = time.time()
        output_path = self.ram_session_dir / f"buffer-{int(fragment_id):08d}.mkv"

        with self._segment_lock:
            previous = self._current_segment
            self._current_segment = {
                "path": output_path,
                "fragment_id": int(fragment_id),
                "started_at": now,
            }

        if previous is not None:
            self.user_data.event_store.submit_segment(
                RamSegment(
                    path=Path(previous["path"]),
                    fragment_id=int(previous["fragment_id"]),
                    started_at=float(previous["started_at"]),
                    finished_at=now,
                )
            )

        return str(output_path)

    def finalize_current_segment(self) -> None:
        with self._segment_lock:
            current = self._current_segment
            self._current_segment = None

        if current is None:
            return

        self.user_data.event_store.submit_segment(
            RamSegment(
                path=Path(current["path"]),
                fragment_id=int(current["fragment_id"]),
                started_at=float(current["started_at"]),
                finished_at=time.time(),
            )
        )


def _prepare_ram_session() -> Path:
    RAM_BUFFER_ROOT.mkdir(parents=True, exist_ok=True)
    # The process lock guarantees there is no live session to preserve. Clean up
    # RAM fragments left behind by an earlier crash or forced termination.
    for stale_session in RAM_BUFFER_ROOT.glob("session_*"):
        if stale_session.is_dir():
            shutil.rmtree(stale_session, ignore_errors=True)
    session_name = f"session_{datetime.now():%Y%m%d_%H%M%S}_{os.getpid()}"
    session_dir = RAM_BUFFER_ROOT / session_name
    session_dir.mkdir(parents=False, exist_ok=False)
    return session_dir


def _acquire_process_lock():
    lock_path = Path(f"/tmp/ai-camera-parking-{os.getuid()}.lock")
    handle = lock_path.open("w", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise RuntimeError("Another parking-surveillance process is already running") from exc
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def main() -> int:
    lock_handle = None
    event_store: EventStore | None = None
    app: ParkingSurveillanceApp | None = None
    ram_session_dir: Path | None = None

    try:
        lock_handle = _acquire_process_lock()
        mountpoint = get_mountpoint(DEVICE)
        recordings_root = mountpoint / RECORDINGS_DIRNAME
        recordings_root.mkdir(parents=True, exist_ok=True)
        ram_session_dir = _prepare_ram_session()

        disk_usage = shutil.disk_usage(recordings_root)
        total_gb = disk_usage.total / (1024 ** 3)
        free_gb = disk_usage.free / (1024 ** 3)

        print(f"USB device: {DEVICE}")
        print(f"USB mountpoint: {mountpoint}")
        print(f"Event root: {recordings_root}")
        print(f"RAM buffer: {ram_session_dir}")
        print(f"Storage: {free_gb:.2f} GB free of {total_gb:.2f} GB")
        print(
            f"Video: {WIDTH}x{HEIGHT} at {FPS} FPS, "
            f"bitrate {BITRATE / 1_000_000:.1f} Mbps"
        )
        print(
            f"Trigger: person >= {PERSON_CONFIDENCE:.0%} for "
            f"{PERSON_CONFIRM_FRAMES} consecutive frames"
        )
        print(
            f"Event window: {PREBUFFER_SECONDS:.0f}s before, "
            f"{PERSON_GONE_SECONDS:.0f}s absence debounce, "
            f"{POSTBUFFER_SECONDS:.0f}s after"
        )

        if total_gb <= MIN_FREE_SPACE_GB:
            print(
                "Warning: USB capacity is not larger than the configured "
                f"{MIN_FREE_SPACE_GB:.1f} GB reserve; events will be suppressed"
            )

        video_config = {
            "width": WIDTH,
            "height": HEIGHT,
            "fps": FPS,
            "bitrate_bps": BITRATE,
            "container": "Matroska",
            "codec": "H.264",
            "clean_video": True,
            "segment_seconds_target": RAM_SEGMENT_SECONDS,
        }
        event_store = EventStore(
            recordings_root=recordings_root,
            ram_session_dir=ram_session_dir,
            prebuffer_seconds=PREBUFFER_SECONDS,
            postbuffer_seconds=POSTBUFFER_SECONDS,
            min_free_space_gb=MIN_FREE_SPACE_GB,
            video_config=video_config,
        )
        event_store.start()

        user_data = ParkingSurveillanceData(event_store)
        app = ParkingSurveillanceApp(user_data, ram_session_dir)
        app.run()
        return 0
    except KeyboardInterrupt:
        print("Parking surveillance interrupted")
        return 0
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 0
    except Exception as exc:
        print(f"Fatal parking-surveillance error: {exc}", file=sys.stderr)
        return 1
    finally:
        if app is not None:
            app.finalize_current_segment()
        if event_store is not None:
            event_store.stop()
        elif ram_session_dir is not None:
            shutil.rmtree(ram_session_dir, ignore_errors=True)
        if lock_handle is not None:
            try:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
            finally:
                lock_handle.close()


if __name__ == "__main__":
    raise SystemExit(main())
