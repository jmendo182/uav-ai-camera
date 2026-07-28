import json
import tempfile
import unittest
from pathlib import Path

from surveillance_core import DetectionGate, DetectionTransition, EventStore, RamSegment


class DetectionGateTests(unittest.TestCase):
    def test_confirms_then_declares_gone(self):
        gate = DetectionGate(0.5, 3, 2.0, sample_interval_seconds=1.0)

        self.assertEqual(gate.process_frame([0.7], now=0.0), [])
        self.assertEqual(gate.process_frame([0.7], now=0.1), [])
        started = gate.process_frame([0.7], now=0.2)
        self.assertEqual([event.kind for event in started], ["person_started"])

        self.assertEqual(gate.process_frame([], now=1.9), [])
        gone = gate.process_frame([], now=2.3)
        self.assertEqual([event.kind for event in gone], ["person_gone"])
        self.assertAlmostEqual(gone[0].last_seen_at, 0.2)

    def test_below_threshold_does_not_confirm(self):
        gate = DetectionGate(0.5, 2, 2.0)
        self.assertEqual(gate.process_frame([0.49], now=0.0), [])
        self.assertEqual(gate.process_frame([0.49], now=0.1), [])
        self.assertFalse(gate.confirmed)


class EventStoreTests(unittest.TestCase):
    def test_prebuffer_and_postbuffer_segments_are_saved(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            usb = root / "usb"
            ram = root / "ram"
            usb.mkdir()
            ram.mkdir()

            store = EventStore(
                recordings_root=usb,
                ram_session_dir=ram,
                prebuffer_seconds=30.0,
                postbuffer_seconds=30.0,
                min_free_space_gb=0.0,
                video_config={"width": 1920, "height": 1080, "fps": 30},
            )
            # Exercise handlers synchronously to keep this unit test deterministic.
            for fragment_id, start in enumerate((60.0, 61.0, 62.0)):
                path = ram / f"buffer-{fragment_id}.mkv"
                path.write_bytes(b"video" + bytes([fragment_id]))
                store._handle_segment(RamSegment(path, fragment_id, start, start + 1.0))

            store._handle_transition(
                DetectionTransition(
                    kind="person_started",
                    occurred_at=63.0,
                    person_count=1,
                    max_confidence=0.9,
                    last_seen_at=63.0,
                )
            )
            self.assertIsNotNone(store._active)
            self.assertEqual(len(store._active.segment_records), 3)

            store._handle_transition(
                DetectionTransition(
                    kind="person_gone",
                    occurred_at=65.0,
                    last_seen_at=63.0,
                )
            )

            final_path = ram / "buffer-3.mkv"
            final_path.write_bytes(b"video3")
            store._handle_segment(RamSegment(final_path, 3, 94.0, 96.0))
            self.assertIsNone(store._active)

            events = list((usb / "normal").glob("event_*"))
            self.assertEqual(len(events), 1)
            metadata = json.loads((events[0] / "event.json").read_text())
            self.assertEqual(metadata["status"], "completed")
            self.assertEqual(metadata["segment_count"], 4)


if __name__ == "__main__":
    unittest.main()
