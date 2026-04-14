import signal
import subprocess
import time
from datetime import datetime
from pathlib import Path


class Recorder:
    def __init__(
        self,
        output_dir: Path,
        clip_seconds: int,
        width: int,
        height: int,
        fps: int,
        bitrate: int,
    ) -> None:
        self.output_dir = output_dir
        self.clip_seconds = clip_seconds
        self.width = width
        self.height = height
        self.fps = fps
        self.bitrate = bitrate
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

    def start(self) -> None:
        self._stop_requested = False
        print("Recorder loop starting...")

        while not self._stop_requested:
            output_path = self.build_output_path()
            cmd = self.build_command(output_path)

            print(f"Starting clip: {output_path.name}")
            print(" ".join(cmd))

            self.process = subprocess.Popen(cmd)
            return_code = self.process.wait()
            self.process = None

            if self._stop_requested:
                break

            if return_code != 0:
                raise RuntimeError(f"rpicam-vid exited with code {return_code}")

            # Small guard so filenames do not collide if a clip ends and restarts quickly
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