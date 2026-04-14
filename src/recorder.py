import signal
import subprocess
import time
from datetime import datetime
from pathlib import Path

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
    ) -> None:
        self.output_dir = output_dir
        self.clip_seconds = clip_seconds
        self.width = width
        self.height = height
        self.fps = fps
        self.bitrate = bitrate
        self.min_free_space_gb = min_free_space_gb
        self.event_logger = event_logger
        self.process: subprocess.Popen | None = None
        self._stop_requested = False

    def build_output_path(self) -> Path:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        return self.output_dir / f"{timestamp}.mp4"

    def build_command(self, output_path: Path) -> list[str]:
        return [
            "rpicam-vid",
            "-n",
            "-t", str(self.clip_seconds * 1000),
            "--width", str(self.width),
            "--height", str(self.height),
            "--framerate", str(self.fps),
            "--bitrate", str(self.bitrate),
            "-o", str(output_path),
        ]

    def check_free_space(self) -> float:
        free_gb = bytes_to_gb(get_free_space_bytes(self.output_dir))
        if free_gb < self.min_free_space_gb:
            self.event_logger.log(
                "low_disk_space",
                free_gb=round(free_gb, 2),
                min_free_space_gb=self.min_free_space_gb,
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
            free_gb = self.check_free_space()
            output_path = self.build_output_path()
            cmd = self.build_command(output_path)

            self.event_logger.log(
                "clip_start",
                filename=output_path.name,
                clip_seconds=self.clip_seconds,
                width=self.width,
                height=self.height,
                fps=self.fps,
                bitrate=self.bitrate,
                free_gb=round(free_gb, 2),
            )

            print(f"Starting clip: {output_path.name}")
            print(" ".join(cmd))

            self.process = subprocess.Popen(cmd)
            return_code = self.process.wait()
            self.process = None

            if self._stop_requested:
                self.event_logger.log(
                    "clip_finish",
                    filename=output_path.name,
                    status="stopped",
                )
                break

            if return_code != 0:
                self.event_logger.log(
                    "error",
                    message="rpicam-vid exited with non-zero status",
                    filename=output_path.name,
                    return_code=return_code,
                )
                raise RuntimeError(f"rpicam-vid exited with code {return_code}")

            file_size_bytes = output_path.stat().st_size if output_path.exists() else 0

            self.event_logger.log(
                "clip_finish",
                filename=output_path.name,
                status="completed",
                return_code=return_code,
                size_bytes=file_size_bytes,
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