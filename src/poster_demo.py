import os
import queue
import threading
import multiprocessing as mp
import subprocess
from pathlib import Path

os.environ["GST_PLUGIN_FEATURE_RANK"] = "vaapidecodebin:NONE"

import gi
gi.require_version("Gst", "1.0")

from gi.repository import Gst
import cv2
import hailo

from hailo_apps.python.core.common.buffer_utils import get_numpy_from_buffer
from hailo_apps.python.core.gstreamer.gstreamer_app import app_callback_class, dummy_callback
from hailo_apps.python.core.gstreamer.gstreamer_helper_pipelines import (
    INFERENCE_PIPELINE,
    INFERENCE_PIPELINE_WRAPPER,
    TRACKER_PIPELINE,
    USER_CALLBACK_PIPELINE,
    UI_APPSINK_PIPELINE,
)
from hailo_apps.python.pipeline_apps.detection.detection_pipeline import (
    GStreamerDetectionApp,
)


WINDOW_NAME = "AI Camera Demo"


class PosterDemoData(app_callback_class):
    def __init__(self):
        super().__init__()
        self.display_queue = mp.Queue(maxsize=2)
        self.stop_event = mp.Event()


def get_screen_size():
    try:
        output = subprocess.check_output(["xrandr"], text=True, stderr=subprocess.DEVNULL)
        for line in output.splitlines():
            if " connected primary " in line or " connected " in line:
                parts = line.split()
                for part in parts:
                    if "x" in part and "+" in part:
                        res = part.split("+")[0]
                        w, h = res.split("x")
                        return int(w), int(h)
    except Exception:
        pass
    return 1920, 1080


def cover_resize(frame, target_w, target_h):
    src_h, src_w = frame.shape[:2]
    if src_w == 0 or src_h == 0:
        return frame

    scale = max(target_w / src_w, target_h / src_h)
    new_w = int(src_w * scale)
    new_h = int(src_h * scale)

    resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR)

    x0 = max((new_w - target_w) // 2, 0)
    y0 = max((new_h - target_h) // 2, 0)
    cropped = resized[y0:y0 + target_h, x0:x0 + target_w]

    if cropped.shape[1] != target_w or cropped.shape[0] != target_h:
        cropped = cv2.resize(cropped, (target_w, target_h), interpolation=cv2.INTER_LINEAR)

    return cropped


def draw_label(frame, text, x, y, scale=0.8, fg=(255, 255, 255), bg=(0, 0, 0), thickness=2):
    ((text_w, text_h), _) = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thickness)
    pad = 8
    cv2.rectangle(
        frame,
        (x - pad, y - text_h - pad),
        (x + text_w + pad, y + pad),
        bg,
        -1,
    )
    cv2.putText(
        frame,
        text,
        (x, y),
        cv2.FONT_HERSHEY_SIMPLEX,
        scale,
        fg,
        thickness,
        cv2.LINE_AA,
    )


def push_latest_frame(display_queue, frame):
    try:
        if display_queue.full():
            try:
                display_queue.get_nowait()
            except queue.Empty:
                pass
        display_queue.put_nowait(frame)
    except queue.Full:
        pass


def display_loop(display_queue, stop_event):
    screen_w, screen_h = get_screen_size()

    cv2.namedWindow(WINDOW_NAME, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WINDOW_NAME, screen_w, screen_h)
    cv2.moveWindow(WINDOW_NAME, 0, 0)
    cv2.setWindowProperty(WINDOW_NAME, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

    while True:
        if stop_event.is_set():
            break

        frame = display_queue.get()
        if frame is None:
            break

        frame = cover_resize(frame, screen_w, screen_h)
        cv2.imshow(WINDOW_NAME, frame)

        key = cv2.waitKey(1) & 0xFF
        if key in (27, ord("q")):
            stop_event.set()
            break

        try:
            visible = cv2.getWindowProperty(WINDOW_NAME, cv2.WND_PROP_VISIBLE)
            if visible < 1:
                stop_event.set()
                break
        except cv2.error:
            stop_event.set()
            break

    cv2.destroyAllWindows()


class PosterDemoApp(GStreamerDetectionApp):
    def __init__(self, user_data):
        self.user_data = user_data
        super().__init__(dummy_callback, user_data)
        self.options_menu.ui = True
        self._connect_ui_sink()

    def get_pipeline_string(self):
        source_pipeline = self.get_source_pipeline(
            video_width=self.video_width,
            video_height=self.video_height,
            frame_rate=self.frame_rate,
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
        ui_pipeline = UI_APPSINK_PIPELINE(name="ui_sink", sync="false")

        return (
            f"{source_pipeline} ! "
            f"{detection_pipeline_wrapper} ! "
            f"{tracker_pipeline} ! "
            f"{user_callback_pipeline} ! "
            f"{ui_pipeline}"
        )

    def _connect_ui_sink(self):
        appsink = self.pipeline.get_by_name("ui_sink")
        if appsink is None:
            raise RuntimeError("ui_sink not found in pipeline")
        appsink.connect("new-sample", self.on_new_sample)

    def _on_pipeline_rebuilt(self):
        self._connect_ui_sink()

    def on_new_sample(self, sink):
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK

        buffer = sample.get_buffer()
        caps = sample.get_caps()
        structure = caps.get_structure(0)

        fmt = structure.get_value("format")
        width = structure.get_value("width")
        height = structure.get_value("height")

        try:
            frame = get_numpy_from_buffer(buffer, fmt, width, height)
        except Exception as exc:
            print(f"Frame read error: {exc}")
            return Gst.FlowReturn.OK

        try:
            roi = hailo.get_roi_from_buffer(buffer)
            detections = roi.get_objects_typed(hailo.HAILO_DETECTION)
        except Exception as exc:
            print(f"Detection parse error: {exc}")
            detections = []

        summary = []
        for detection in detections:
            label = detection.get_label() or "unknown"
            confidence = float(detection.get_confidence())
            summary.append((confidence, label))

        summary.sort(key=lambda item: item[0], reverse=True)
        top = summary[:5]

        frame = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)

        draw_label(frame, "AI Camera Demo", 20, 35, scale=0.9, fg=(255, 255, 255), bg=(0, 0, 0))
        draw_label(frame, "AI Vision", 20, 80, scale=0.8, fg=(0, 255, 0), bg=(0, 0, 0))

        y = 120
        if top:
            for confidence, label in top:
                draw_label(
                    frame,
                    f"{label}  {confidence * 100:.0f}%",
                    20,
                    y,
                    scale=0.7,
                    fg=(255, 255, 255),
                    bg=(0, 0, 0),
                )
                y += 40
        else:
            draw_label(frame, "no detections", 20, y, scale=0.7, fg=(255, 255, 255), bg=(0, 0, 0))

        push_latest_frame(self.user_data.display_queue, frame)
        return Gst.FlowReturn.OK


def watch_for_stop(app, stop_event):
    stop_event.wait()
    try:
        app.shutdown()
    except Exception as exc:
        print(f"Shutdown error: {exc}")


def main():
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

    app = PosterDemoApp(user_data)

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
