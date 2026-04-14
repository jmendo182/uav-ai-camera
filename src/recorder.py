import signal
import subprocess
from pathlib import Path


class Recorder:
    def __init__(
        self,
        output_dir: Path,
        segment_ms: int,
        width: int,
        height: int,
        fps: int,
        bitrate: int,
    ) -> None:
        self.output_dir = output_dir
        self.segment_ms = segment_ms
        self.width = width
        self.height = height
        self.fps = fps
        self.bitrate = bitrate
        self.process: subprocess.Popen | None = None

    def build_command(self) -> list[str]:
        output_pattern = str(self.output_dir / "clip_%04d.h264")
        return [
            "rpicam-vid",
            "-n",
            "-t", "0",
            "--segment", str(self.segment_ms),
            "--inline",
            "--width", str(self.width),
            "--height", str(self.height),
            "--framerate", str(self.fps),
            "--bitrate", str(self.bitrate),
            "--intra", str(max(1, self.fps)),
            "-o", output_pattern,
        ]

    def start(self) -> None:
        if self.process is not None:
            raise RuntimeError("Recorder is already running")

        cmd = self.build_command()
        print("Starting recorder:")
        print(" ".join(cmd))
        self.process = subprocess.Popen(cmd)

    def stop(self) -> None:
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

    def wait(self) -> int:
        if self.process is None:
            raise RuntimeError("Recorder is not running")
        return self.process.wait()