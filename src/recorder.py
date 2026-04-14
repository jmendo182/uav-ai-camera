import signal
import subprocess
import time
from datetime import datetime
from pathlib import Path

from clip_state import ClipState
from logger import EventLogger
from utils import bytes_to_gb, get_free_space_bytes


class Recorder:
    def __init__(
        self,
        output_dir: Path,
        clip_seconds: int,
        width: int,
        height: int,
        fps: int,
        bitrate: int,
        min_free_space_gb: float,
        event_logger: EventLogger,
        clip_state: ClipState,
    ) -> None:
        self.output_dir = output_dir
        self.clip_seconds = clip_seconds
        self.width = width
        self.height = height
        self.fps = fps
        self.bitrate = bitrate
        self.min_free_space_gb = min_free_space_gb
        self.event_logger = event_logger
        self.clip_state = clip_state
        self.process: subprocess.Popen | None = None
        self._stop_requested = False

    def build_clip_info(self) -> tuple[str, Path]:
        clip_id = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        output_path = self.output_dir / f"{clip_id}.mp4"
        return clip_id, output_path

    def build_command(self, output_path: Path) -> list[str]:
        return [
            "rpicam-vid",
            "-n",
            "-t",
            str(self.clip_seconds * 1000),
            "--width",
            str(self.width),
            "--height",
            str(self.height),
            "--framerate",
            str(self.fps),
            "--bitrate",
            str(self.bitrate),
            "-o",
            str(output_path),
        ]

    def check_free_space(self) -> float:
        free_gb = bytes_to_gb(get_free_space_bytes(self.output_dir))
        if free_gb < self.min_free_space_gb:
            self.event_logger.log(
                "low_disk_space",
                free_gb=round(free_gb, 2),
                min_free_space_gb=self.min_free_space_gb,
                output_dir=str(self.output_dir),
            )
            raise RuntimeError(
                f"Low disk space: {free_gb:.2f} GB free, "
                f"minimum required is {self.min_free_space_gb:.2f} GB"
            )
        return free_gb

    def start(self) -> None:
        self._stop_requested = False
        print("Recorder loop starting...")

        while not self._stop_requested:
            free_gb_before = self.check_free_space()
            clip_id, output_path = self.build_clip_info()
            cmd = self.build_command(output_path)
            clip_started_at = time.time()

            self.clip_state.write(
                clip_id=clip_id,
                filename=output_path.name,
                path=str(output_path),
                status="recording",
                started_at_epoch=clip_started_at,
            )

            self.event_logger.log(
                "clip_start",
                clip_id=clip_id,
                filename=output_path.name,
                path=str(output_path),
                clip_seconds_target=self.clip_seconds,
                width=self.width,
                height=self.height,
                fps=self.fps,
                bitrate=self.bitrate,
                free_gb_before=round(free_gb_before, 2),
            )

            print(f"Starting clip: {output_path.name}")
            print(" ".join(cmd))

            self.process = subprocess.Popen(cmd)
            return_code = self.process.wait()
            self.process = None

            clip_finished_at = time.time()
            duration_sec = round(clip_finished_at - clip_started_at, 2)
            file_exists = output_path.exists()
            file_size_bytes = output_path.stat().st_size if file_exists else 0
            free_gb_after = round(bytes_to_gb(get_free_space_bytes(self.output_dir)), 2)

            if self._stop_requested:
                self.clip_state.write(
                    clip_id=clip_id,
                    filename=output_path.name,
                    path=str(output_path),
                    status="stopped",
                    started_at_epoch=clip_started_at,
                    finished_at_epoch=clip_finished_at,
                )
                self.event_logger.log(
                    "clip_finish",
                    clip_id=clip_id,
                    filename=output_path.name,
                    path=str(output_path),
                    status="stopped",
                    return_code=return_code,
                    duration_sec=duration_sec,
                    file_exists=file_exists,
                    size_bytes=file_size_bytes,
                    free_gb_after=free_gb_after,
                )
                break

            if return_code != 0:
                self.clip_state.write(
                    clip_id=clip_id,
                    filename=output_path.name,
                    path=str(output_path),
                    status="error",
                    started_at_epoch=clip_started_at,
                    finished_at_epoch=clip_finished_at,
                )
                self.event_logger.log(
                    "error",
                    clip_id=clip_id,
                    filename=output_path.name,
                    path=str(output_path),
                    message="rpicam-vid exited with non-zero status",
                    return_code=return_code,
                    duration_sec=duration_sec,
                    file_exists=file_exists,
                    size_bytes=file_size_bytes,
                    free_gb_after=free_gb_after,
                )
                raise RuntimeError(f"rpicam-vid exited with code {return_code}")

            self.clip_state.write(
                clip_id=clip_id,
                filename=output_path.name,
                path=str(output_path),
                status="completed",
                started_at_epoch=clip_started_at,
                finished_at_epoch=clip_finished_at,
            )

            self.event_logger.log(
                "clip_finish",
                clip_id=clip_id,
                filename=output_path.name,
                path=str(output_path),
                status="completed",
                return_code=return_code,
                duration_sec=duration_sec,
                file_exists=file_exists,
                size_bytes=file_size_bytes,
                free_gb_after=free_gb_after,
            )

            time.sleep(1)

    def stop(self) -> None:
        self._stop_requested = True

        if self.process is None:
            return

        print("Stopping recorder...")
        self.process.send_signal(signal.SIGINT)

        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            print("Recorder did not stop in time, killing it.")
            self.process.kill()
            self.process.wait()

        self.process = None