from __future__ import annotations

import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "field_watchdog.py"
)

SPEC = importlib.util.spec_from_file_location(
    "field_watchdog",
    SCRIPT_PATH,
)

if SPEC is None or SPEC.loader is None:
    raise RuntimeError(
        "Unable to load field_watchdog.py"
    )

field_watchdog = importlib.util.module_from_spec(
    SPEC
)
SPEC.loader.exec_module(field_watchdog)


class FieldWatchdogServiceStateTests(
    unittest.TestCase
):
    def test_service_state_preserves_transition(
        self,
    ) -> None:
        completed = subprocess.CompletedProcess(
            args=["systemctl"],
            returncode=3,
            stdout="deactivating\n",
        )

        with patch.object(
            field_watchdog,
            "run",
            return_value=completed,
        ):
            self.assertEqual(
                field_watchdog.service_state(
                    "ai-camera-parking.service"
                ),
                "deactivating",
            )

    def test_empty_service_state_is_unknown(
        self,
    ) -> None:
        completed = subprocess.CompletedProcess(
            args=["systemctl"],
            returncode=1,
            stdout="",
        )

        with patch.object(
            field_watchdog,
            "run",
            return_value=completed,
        ):
            self.assertEqual(
                field_watchdog.service_state(
                    "ai-camera-parking.service"
                ),
                "unknown",
            )

    def test_transition_states_are_not_started(
        self,
    ) -> None:
        for state in (
            "active",
            "activating",
            "deactivating",
            "reloading",
        ):
            with self.subTest(state=state):
                self.assertFalse(
                    field_watchdog.should_start_service(
                        state
                    )
                )

    def test_stopped_or_failed_states_are_started(
        self,
    ) -> None:
        for state in (
            "inactive",
            "failed",
            "unknown",
        ):
            with self.subTest(state=state):
                self.assertTrue(
                    field_watchdog.should_start_service(
                        state
                    )
                )


if __name__ == "__main__":
    unittest.main()
