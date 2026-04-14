from clip_state import ClipState
from config import (
    BITRATE,
    CLIP_SECONDS,
    DEVICE,
    FPS,
    HEIGHT,
    MIN_FREE_SPACE_GB,
    RECORDINGS_DIRNAME,
    WIDTH,
)
from logger import EventLogger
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

    log_path = recordings_dir / "events.jsonl"
    state_path = recordings_dir / "current_clip.json"

    event_logger = EventLogger(log_path)
    clip_state = ClipState(state_path)

    free_gb = round(bytes_to_gb(get_free_space_bytes(recordings_dir)), 2)

    print(f"USB mountpoint: {mountpoint}")
    print(f"Recordings dir: {recordings_dir}")
    print(f"Free space: {free_gb:.2f} GB")

    event_logger.log(
        "app_start",
        mountpoint=str(mountpoint),
        recordings_dir=str(recordings_dir),
        log_path=str(log_path),
        state_path=str(state_path),
        free_gb=free_gb,
        min_free_space_gb=MIN_FREE_SPACE_GB,
        clip_seconds=CLIP_SECONDS,
        width=WIDTH,
        height=HEIGHT,
        fps=FPS,
        bitrate=BITRATE,
    )

    recorder = Recorder(
        output_dir=recordings_dir,
        clip_seconds=CLIP_SECONDS,
        width=WIDTH,
        height=HEIGHT,
        fps=FPS,
        bitrate=BITRATE,
        min_free_space_gb=MIN_FREE_SPACE_GB,
        event_logger=event_logger,
        clip_state=clip_state,
    )

    try:
        recorder.start()
        event_logger.log("app_stop", reason="normal_exit")
        return 0
    except KeyboardInterrupt:
        recorder.stop()
        event_logger.log("app_stop", reason="keyboard_interrupt")
        return 0
    except Exception as exc:
        event_logger.log("error", message=str(exc))
        recorder.stop()
        event_logger.log("app_stop", reason="error_exit")
        print(f"Fatal error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())