#!/usr/bin/env python3

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


REPOSITORY_ROOT = (
    Path(__file__).resolve().parents[1]
)

sys.path.insert(
    0,
    str(REPOSITORY_ROOT / "src"),
)

import ai_camera_command_helper as helper


def request(
    parameters: dict | None = None,
) -> dict:
    return {
        "protocol": 1,
        "request_id": "test-request",
        "action": "restart_surveillance",
        "parameters":
            parameters
            if parameters is not None
            else {},
    }


class CommandProcessorTests(
    unittest.TestCase
):
    def test_rejects_maintenance_mode(
        self,
    ) -> None:
        processor = helper.CommandProcessor()

        with patch.object(
            helper,
            "read_mode",
            return_value="maintenance",
        ):
            response = processor.process(
                request()
            )

        self.assertFalse(
            response["accepted"]
        )

        self.assertEqual(
            "field_mode_required",
            response["error"],
        )

    def test_rejects_parameters(
        self,
    ) -> None:
        processor = helper.CommandProcessor()

        response = processor.process(
            request(
                {
                    "service":
                        "something.service"
                }
            )
        )

        self.assertFalse(
            response["accepted"]
        )

        self.assertEqual(
            "parameters_not_allowed",
            response["error"],
        )

    def test_dispatches_only_fixed_service(
        self,
    ) -> None:
        processor = helper.CommandProcessor()

        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="",
            stderr="",
        )

        with (
            patch.object(
                helper,
                "read_mode",
                return_value="field",
            ),
            patch.object(
                helper,
                "restart_surveillance_service",
                return_value=completed,
            ) as restart,
            patch.object(
                helper.time,
                "monotonic",
                return_value=100.0,
            ),
        ):
            response = processor.process(
                request()
            )

        self.assertTrue(
            response["accepted"]
        )

        self.assertEqual(
            "ai-camera-parking.service",
            response["result"]["service"],
        )

        restart.assert_called_once_with()

    def test_restart_cooldown(
        self,
    ) -> None:
        processor = helper.CommandProcessor()

        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="",
            stderr="",
        )

        with (
            patch.object(
                helper,
                "read_mode",
                return_value="field",
            ),
            patch.object(
                helper,
                "restart_surveillance_service",
                return_value=completed,
            ),
            patch.object(
                helper.time,
                "monotonic",
                side_effect=(
                    100.0,
                    105.0,
                ),
            ),
        ):
            first = processor.process(
                request()
            )

            second = processor.process(
                {
                    **request(),
                    "request_id":
                        "second-request",
                }
            )

        self.assertTrue(
            first["accepted"]
        )

        self.assertFalse(
            second["accepted"]
        )

        self.assertEqual(
            "restart_cooldown",
            second["error"],
        )


if __name__ == "__main__":
    unittest.main()
