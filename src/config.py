import os
from pathlib import Path


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def _env_float(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


# Storage
DEVICE = os.environ.get("AI_CAMERA_DEVICE", "/dev/sda1")
RECORDINGS_DIRNAME = os.environ.get("AI_CAMERA_RECORDINGS_DIRNAME", "parking_surveillance")
MIN_FREE_SPACE_GB = _env_float("AI_CAMERA_MIN_FREE_SPACE_GB", 10.0)
RAM_BUFFER_ROOT = Path(os.environ.get("AI_CAMERA_RAM_BUFFER_ROOT", "/dev/shm/ai_camera_buffer"))

# Video
WIDTH = _env_int("AI_CAMERA_WIDTH", 1920)
HEIGHT = _env_int("AI_CAMERA_HEIGHT", 1080)
FPS = _env_int("AI_CAMERA_FPS", 30)
BITRATE = _env_int("AI_CAMERA_BITRATE", 8_000_000)

# Legacy recorder setting retained for src/main.py.
CLIP_SECONDS = _env_int("AI_CAMERA_CLIP_SECONDS", 60)

# Parking-surveillance event behavior
PREBUFFER_SECONDS = _env_float("AI_CAMERA_PREBUFFER_SECONDS", 30.0)
POSTBUFFER_SECONDS = _env_float("AI_CAMERA_POSTBUFFER_SECONDS", 30.0)
PERSON_GONE_SECONDS = _env_float("AI_CAMERA_PERSON_GONE_SECONDS", 2.0)
PERSON_CONFIDENCE = _env_float("AI_CAMERA_PERSON_CONFIDENCE", 0.50)
PERSON_CONFIRM_FRAMES = _env_int("AI_CAMERA_PERSON_CONFIRM_FRAMES", 3)
DETECTION_LOG_INTERVAL_SECONDS = _env_float(
    "AI_CAMERA_DETECTION_LOG_INTERVAL_SECONDS", 1.0
)
RAM_SEGMENT_SECONDS = _env_float("AI_CAMERA_RAM_SEGMENT_SECONDS", 1.0)
