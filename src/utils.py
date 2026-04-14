import shutil
import subprocess
from pathlib import Path


def get_mountpoint(device: str) -> Path:
    result = subprocess.run(
        ["findmnt", "-no", "TARGET", device],
        capture_output=True,
        text=True,
        check=True,
    )
    mountpoint = result.stdout.strip()
    if not mountpoint:
        raise RuntimeError(f"No mountpoint found for {device}")
    return Path(mountpoint)


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def get_free_space_bytes(path: Path) -> int:
    usage = shutil.disk_usage(path)
    return usage.free


def bytes_to_gb(num_bytes: int) -> float:
    return num_bytes / (1024 ** 3)