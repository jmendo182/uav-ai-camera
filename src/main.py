import signal
import sys
from pathlib import Path

from config import (
    BITRATE,
    DEVICE,
    FPS,
    HEIGHT,
    RECORDINGS_DIRNAME,
    SEGMENT_MS,
    WIDTH,
)
from recorder import Recorder
from utils import bytes_to_gb, ensure_dir, get_free_space_bytes, get_mountpoint


def main() -> int:
    try:
        mountpoint = get_mountpoint(DEVICE)
    except Exception as exc:
        print(f"Error: could not find USB drive mountpoint for {DEVICE}: {exc}")
        return 1

    recordings_dir = mountpoint / RECORDINGS_DIRNAME
    ensure_dir(recordings_dir)

    free_gb = bytes_to_gb(get_free_space_bytes(recordings_dir))
    print(f"USB mountpoint: {mountpoint}")
    print(f"Recordings dir: {recordings_dir}")
    print(f"Free space: {free_gb:.2f} GB")

    recorder = Recorder(
        output_dir=recordings_dir,
        segment_ms=SEGMENT_MS,
        width=WIDTH,
        height=HEIGHT,
        fps=FPS,
        bitrate=BITRATE,
    )

    def handle_signal(signum, frame):
        recorder.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    try:
        recorder.start()
        return recorder.wait()
    except KeyboardInterrupt:
        recorder.stop()
        return 0
    except Exception as exc:
        print(f"Fatal error: {exc}")
        recorder.stop()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())