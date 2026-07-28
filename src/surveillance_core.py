from __future__ import annotations

import json
import os
import queue
import shutil
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


@dataclass(frozen=True)
class DetectionTransition:
    kind: str
    occurred_at: float
    person_count: int = 0
    max_confidence: float = 0.0
    last_seen_at: float | None = None
    detections: tuple[dict[str, Any], ...] = ()


class DetectionGate:
    """Debounces frame-level person detections into stable presence transitions."""

    def __init__(
        self,
        confidence_threshold: float,
        confirm_frames: int,
        gone_seconds: float,
        sample_interval_seconds: float = 1.0,
    ) -> None:
        if not 0.0 <= confidence_threshold <= 1.0:
            raise ValueError("confidence_threshold must be between 0 and 1")
        if confirm_frames < 1:
            raise ValueError("confirm_frames must be at least 1")
        if gone_seconds < 0:
            raise ValueError("gone_seconds cannot be negative")

        self.confidence_threshold = confidence_threshold
        self.confirm_frames = confirm_frames
        self.gone_seconds = gone_seconds
        self.sample_interval_seconds = sample_interval_seconds

        self._hit_streak = 0
        self._confirmed = False
        self._last_seen_at: float | None = None
        self._last_sample_at: float | None = None

    @property
    def confirmed(self) -> bool:
        return self._confirmed

    def process_frame(
        self,
        confidences: Iterable[float],
        now: float | None = None,
        detection_details: Iterable[dict[str, Any]] | None = None,
    ) -> list[DetectionTransition]:
        now = time.time() if now is None else now
        confidence_values = [float(value) for value in confidences]
        detail_values = list(detection_details or [])
        accepted = [
            value for value in confidence_values if value >= self.confidence_threshold
        ]
        accepted_details = tuple(
            detail
            for detail in detail_values
            if float(detail.get("confidence", 0.0)) >= self.confidence_threshold
        )
        transitions: list[DetectionTransition] = []

        if accepted:
            self._hit_streak += 1
            self._last_seen_at = now
            person_count = len(accepted)
            max_confidence = max(accepted)

            if not self._confirmed and self._hit_streak >= self.confirm_frames:
                self._confirmed = True
                self._last_sample_at = now
                transitions.append(
                    DetectionTransition(
                        kind="person_started",
                        occurred_at=now,
                        person_count=person_count,
                        max_confidence=max_confidence,
                        last_seen_at=now,
                        detections=accepted_details,
                    )
                )
            elif self._confirmed:
                if (
                    self._last_sample_at is None
                    or now - self._last_sample_at >= self.sample_interval_seconds
                ):
                    self._last_sample_at = now
                    transitions.append(
                        DetectionTransition(
                            kind="detection_sample",
                            occurred_at=now,
                            person_count=person_count,
                            max_confidence=max_confidence,
                            last_seen_at=now,
                            detections=accepted_details,
                        )
                    )
            return transitions

        self._hit_streak = 0
        if (
            self._confirmed
            and self._last_seen_at is not None
            and now - self._last_seen_at >= self.gone_seconds
        ):
            self._confirmed = False
            self._last_sample_at = None
            transitions.append(
                DetectionTransition(
                    kind="person_gone",
                    occurred_at=now,
                    last_seen_at=self._last_seen_at,
                )
            )

        return transitions


@dataclass(frozen=True)
class RamSegment:
    path: Path
    fragment_id: int
    started_at: float
    finished_at: float


@dataclass
class ActiveEvent:
    event_id: str
    event_dir: Path
    trigger_at: float
    person_last_seen_at: float
    close_deadline: float | None = None
    detection_ended_at: float | None = None
    copied_fragments: set[int] = field(default_factory=set)
    segment_records: list[dict[str, Any]] = field(default_factory=list)
    storage_exhausted: bool = False


class EventStore:
    """Serializes RAM-buffer fragments and event state to removable storage."""

    def __init__(
        self,
        recordings_root: Path,
        ram_session_dir: Path,
        prebuffer_seconds: float,
        postbuffer_seconds: float,
        min_free_space_gb: float,
        video_config: dict[str, Any],
    ) -> None:
        self.recordings_root = recordings_root
        self.normal_dir = recordings_root / "normal"
        self.protected_dir = recordings_root / "protected"
        self.ram_session_dir = ram_session_dir
        self.prebuffer_seconds = prebuffer_seconds
        self.postbuffer_seconds = postbuffer_seconds
        self.min_free_space_gb = min_free_space_gb
        self.video_config = dict(video_config)

        self._messages: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._worker = threading.Thread(
            target=self._worker_loop,
            name="event-store",
            daemon=True,
        )
        self._prebuffer: deque[RamSegment] = deque()
        self._active: ActiveEvent | None = None
        self._running = False
        self._suppressed_until_gone = False
        self._last_segment_end = 0.0

    def start(self) -> None:
        self.normal_dir.mkdir(parents=True, exist_ok=True)
        self.protected_dir.mkdir(parents=True, exist_ok=True)
        self.ram_session_dir.mkdir(parents=True, exist_ok=True)
        self._running = True
        self._worker.start()

    def submit_segment(self, segment: RamSegment) -> None:
        if self._running:
            self._messages.put(("segment", segment))

    def submit_transition(self, transition: DetectionTransition) -> None:
        if self._running:
            self._messages.put(("transition", transition))

    def stop(self, timeout: float = 15.0) -> None:
        if not self._running:
            return
        self._messages.put(("stop", None))
        self._worker.join(timeout=timeout)
        if self._worker.is_alive():
            print("Warning: event-store worker did not stop cleanly")
        self._running = False

    def _worker_loop(self) -> None:
        while True:
            kind, payload = self._messages.get()
            try:
                if kind == "segment":
                    self._handle_segment(payload)
                elif kind == "transition":
                    self._handle_transition(payload)
                elif kind == "stop":
                    self._finalize_active(status="stopped")
                    self._clear_prebuffer()
                    return
            except Exception as exc:
                print(f"Event store error while handling {kind}: {exc}")

    def _handle_transition(self, transition: DetectionTransition) -> None:
        if transition.kind == "person_started":
            if self._suppressed_until_gone:
                return
            if self._active is None:
                self._start_event(transition)
            else:
                self._active.person_last_seen_at = transition.last_seen_at or transition.occurred_at
                self._active.close_deadline = None
                self._active.detection_ended_at = None
                self._write_detection(transition)
                self._write_metadata(status="recording")
            return

        if transition.kind == "detection_sample":
            if self._active is not None:
                self._active.person_last_seen_at = transition.last_seen_at or transition.occurred_at
                self._write_detection(transition)
            return

        if transition.kind == "person_gone":
            self._suppressed_until_gone = False
            if self._active is not None:
                self._active.person_last_seen_at = (
                    transition.last_seen_at or self._active.person_last_seen_at
                )
                self._active.detection_ended_at = transition.occurred_at
                self._active.close_deadline = (
                    transition.occurred_at + self.postbuffer_seconds
                )
                self._write_detection(transition)
                self._write_metadata(status="postbuffer")
                self._maybe_finalize_after_deadline()

    def _handle_segment(self, segment: RamSegment) -> None:
        if not self._wait_for_stable_file(segment.path):
            print(f"Skipping missing or unstable RAM segment: {segment.path}")
            return

        self._last_segment_end = max(self._last_segment_end, segment.finished_at)
        self._prebuffer.append(segment)

        if self._active is not None and not self._active.storage_exhausted:
            if not self._ensure_retention_space(exclude_event_id=self._active.event_id):
                self._active.storage_exhausted = True
                self._write_metadata(status="storage_exhausted")
                print("Storage reserve could not be maintained; event recording stopped")
            else:
                self._copy_segment_to_active(segment)

        self._prune_prebuffer(reference_time=segment.finished_at)
        self._maybe_finalize_after_deadline()

    def _start_event(self, transition: DetectionTransition) -> None:
        if not self._ensure_retention_space(exclude_event_id=None):
            self._suppressed_until_gone = True
            print("Detection confirmed, but no deletable storage is available")
            return

        event_id = self._new_event_id(transition.occurred_at)
        event_dir = self.normal_dir / event_id
        (event_dir / "segments").mkdir(parents=True, exist_ok=False)

        self._active = ActiveEvent(
            event_id=event_id,
            event_dir=event_dir,
            trigger_at=transition.occurred_at,
            person_last_seen_at=transition.last_seen_at or transition.occurred_at,
        )
        self._write_detection(transition)

        cutoff = transition.occurred_at - self.prebuffer_seconds
        for segment in list(self._prebuffer):
            if segment.finished_at >= cutoff:
                self._copy_segment_to_active(segment)

        self._write_metadata(status="recording")
        print(f"Started surveillance event: {event_id}")

    def _copy_segment_to_active(self, segment: RamSegment) -> None:
        active = self._active
        if active is None or segment.fragment_id in active.copied_fragments:
            return

        index = len(active.segment_records)
        filename = f"segment-{index:05d}.mkv"
        destination = active.event_dir / "segments" / filename
        temporary = destination.with_suffix(".mkv.partial")

        shutil.copy2(segment.path, temporary)
        temporary.replace(destination)

        active.copied_fragments.add(segment.fragment_id)
        active.segment_records.append(
            {
                "filename": filename,
                "fragment_id": segment.fragment_id,
                "started_at": self._iso(segment.started_at),
                "finished_at": self._iso(segment.finished_at),
                "duration_seconds": round(segment.finished_at - segment.started_at, 3),
                "size_bytes": destination.stat().st_size,
            }
        )
        self._write_playlist(active)
        self._write_metadata(status="recording" if active.close_deadline is None else "postbuffer")

    def _maybe_finalize_after_deadline(self) -> None:
        active = self._active
        if active is None or active.close_deadline is None:
            return
        if self._last_segment_end < active.close_deadline:
            return
        self._finalize_active(status="completed")

    def _finalize_active(self, status: str) -> None:
        active = self._active
        if active is None:
            return

        if active.storage_exhausted:
            status = "storage_exhausted"

        self._write_metadata(status=status, finished_at=time.time())
        print(f"Finalized surveillance event: {active.event_id} ({status})")
        self._active = None

    def _write_detection(self, transition: DetectionTransition) -> None:
        active = self._active
        if active is None:
            return
        entry = {
            "timestamp": self._iso(transition.occurred_at),
            "kind": transition.kind,
            "person_count": transition.person_count,
            "max_confidence": round(transition.max_confidence, 4),
            "detections": list(transition.detections),
            "last_seen_at": (
                self._iso(transition.last_seen_at)
                if transition.last_seen_at is not None
                else None
            ),
        }
        with (active.event_dir / "detections.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")

    def _write_metadata(self, status: str, finished_at: float | None = None) -> None:
        active = self._active
        if active is None:
            return

        metadata = {
            "schema_version": 1,
            "event_id": active.event_id,
            "status": status,
            "protected": False,
            "trigger_at": self._iso(active.trigger_at),
            "person_last_seen_at": self._iso(active.person_last_seen_at),
            "detection_ended_at": (
                self._iso(active.detection_ended_at)
                if active.detection_ended_at is not None
                else None
            ),
            "recording_close_deadline": (
                self._iso(active.close_deadline)
                if active.close_deadline is not None
                else None
            ),
            "finished_at": self._iso(finished_at) if finished_at is not None else None,
            "prebuffer_seconds_target": self.prebuffer_seconds,
            "postbuffer_seconds_target": self.postbuffer_seconds,
            "segment_count": len(active.segment_records),
            "segments": active.segment_records,
            "video": self.video_config,
            "storage_exhausted": active.storage_exhausted,
        }
        self._atomic_json_write(active.event_dir / "event.json", metadata)

    @staticmethod
    def _write_playlist(active: ActiveEvent) -> None:
        playlist = "#EXTM3U\n" + "".join(
            f"segments/{record['filename']}\n" for record in active.segment_records
        )
        temporary = active.event_dir / "event.m3u.partial"
        temporary.write_text(playlist, encoding="utf-8")
        temporary.replace(active.event_dir / "event.m3u")

    def _ensure_retention_space(self, exclude_event_id: str | None) -> bool:
        while self._free_space_gb() < self.min_free_space_gb:
            candidates: list[Path] = []
            for event_dir in self.normal_dir.glob("event_*"):
                if not event_dir.is_dir() or event_dir.name == exclude_event_id:
                    continue
                metadata_path = event_dir / "event.json"
                if not metadata_path.exists():
                    continue
                try:
                    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if metadata.get("status") in {"recording", "postbuffer"}:
                    continue
                candidates.append(event_dir)

            if not candidates:
                return False

            oldest = min(candidates, key=lambda path: path.stat().st_mtime)
            print(f"Deleting oldest unprotected event: {oldest.name}")
            shutil.rmtree(oldest)

        return True

    def _prune_prebuffer(self, reference_time: float) -> None:
        cutoff = reference_time - self.prebuffer_seconds - 3.0
        while self._prebuffer and self._prebuffer[0].finished_at < cutoff:
            old = self._prebuffer.popleft()
            try:
                old.path.unlink(missing_ok=True)
            except OSError as exc:
                print(f"Could not delete old RAM segment {old.path}: {exc}")

    def _clear_prebuffer(self) -> None:
        while self._prebuffer:
            segment = self._prebuffer.popleft()
            segment.path.unlink(missing_ok=True)
        try:
            shutil.rmtree(self.ram_session_dir)
        except FileNotFoundError:
            pass
        except OSError as exc:
            print(f"Could not remove RAM session directory: {exc}")

    @staticmethod
    def _wait_for_stable_file(path: Path, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        previous_size = -1
        stable_checks = 0

        while time.monotonic() < deadline:
            try:
                size = path.stat().st_size
            except FileNotFoundError:
                time.sleep(0.1)
                continue

            if size > 0 and size == previous_size:
                stable_checks += 1
                if stable_checks >= 3:
                    return True
            else:
                stable_checks = 0
                previous_size = size
            time.sleep(0.1)

        return path.exists() and path.stat().st_size > 0

    def _free_space_gb(self) -> float:
        return shutil.disk_usage(self.recordings_root).free / (1024 ** 3)

    @staticmethod
    def _new_event_id(timestamp: float) -> str:
        local = datetime.fromtimestamp(timestamp)
        milliseconds = int((timestamp % 1) * 1000)
        return f"event_{local:%Y%m%d_%H%M%S}_{milliseconds:03d}"

    @staticmethod
    def _iso(timestamp: float | None) -> str | None:
        if timestamp is None:
            return None
        return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()

    @staticmethod
    def _atomic_json_write(path: Path, data: dict[str, Any]) -> None:
        temporary = path.with_suffix(path.suffix + ".partial")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
