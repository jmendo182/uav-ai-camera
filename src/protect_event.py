from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from config import DEVICE, RECORDINGS_DIRNAME
from utils import get_mountpoint


def resolve_event(normal_dir: Path, requested: str) -> Path:
    exact = normal_dir / requested
    if exact.is_dir():
        return exact

    matches = [path for path in normal_dir.glob(f"{requested}*") if path.is_dir()]
    if not matches:
        raise RuntimeError(f"No normal event matches: {requested}")
    if len(matches) > 1:
        names = ", ".join(path.name for path in matches)
        raise RuntimeError(f"Event prefix is ambiguous: {names}")
    return matches[0]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Protect a completed parking-surveillance event from retention cleanup."
    )
    parser.add_argument("event", help="Full event ID or a unique event-ID prefix")
    args = parser.parse_args()

    mountpoint = get_mountpoint(DEVICE)
    root = mountpoint / RECORDINGS_DIRNAME
    normal_dir = root / "normal"
    protected_dir = root / "protected"
    protected_dir.mkdir(parents=True, exist_ok=True)

    source = resolve_event(normal_dir, args.event)
    metadata_path = source / "event.json"
    if not metadata_path.exists():
        raise RuntimeError(f"Missing event metadata: {metadata_path}")

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if metadata.get("status") in {"recording", "postbuffer"}:
        raise RuntimeError("The event is still active and cannot be protected yet")

    destination = protected_dir / source.name
    if destination.exists():
        raise RuntimeError(f"Protected event already exists: {destination}")

    metadata["protected"] = True
    temporary = metadata_path.with_suffix(".json.partial")
    temporary.write_text(json.dumps(metadata, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(metadata_path)

    shutil.move(str(source), str(destination))
    print(destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
