# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from services import telemetry


class TelemetryTests(unittest.TestCase):
    def tearDown(self):
        telemetry.close()

    def test_persistence_filtering_routes_and_retention_use_only_temporary_data(self):
        telemetry.close()
        self.assertEqual(telemetry.recent(), [])
        self.assertEqual(telemetry.stats(), {"count": 0})
        telemetry.record("chat", {}, {}, 1)
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(telemetry, "DB_PATH", str(Path(temporary) / "traces.db")),
        ):
            telemetry.init()
            telemetry.init()
            for index, (timing, category, route) in enumerate(
                (
                    ({"llm": 2}, "SPEECH", "LLM"),
                    ({"tool": 3}, "TOOL", "outil"),
                    ({"ha": 4}, "HA", "HA"),
                    ({}, "HA", "HA"),
                    ({}, "SPEECH", "bypass"),
                )
            ):
                room = "synthetic-' OR 1=1 --" if index == 0 else "synthetic-other"
                telemetry.record(
                    "chat",
                    {
                        "room": room,
                        "heard": "synthetic",
                        "reply": "fixture",
                        "category": category,
                        "ha_ack": "no_action",
                    },
                    timing,
                    index + 1,
                )
                self.assertEqual(telemetry.recent(1)[0]["route"], route)
            self.assertEqual(len(telemetry.recent(5000)), 5)
            self.assertEqual(len(telemetry.recent(room="synthetic-' OR 1=1 --")), 1)
            self.assertEqual(telemetry.stats()["count"], 5)
            self.assertEqual(telemetry.stats()["without_llm_ratio"], 0.8)
            telemetry.close()
            telemetry.init()
            self.assertEqual(len(telemetry.recent()), 5)
            telemetry._conn.execute("UPDATE traces SET ts = 0")
            telemetry._conn.commit()
            self.assertEqual(telemetry.stats()["count"], 0)
            telemetry.close()
            telemetry.init()
            self.assertEqual(telemetry.recent(), [])
            telemetry.close()

    def test_scoped_timers_restore_context_on_success_and_failure(self):
        with telemetry.stage("ha"):
            pass
        token = telemetry._current.set({})
        try:

            @telemetry.timed("tool")
            def fail():
                raise ValueError("synthetic")

            with self.assertRaises(ValueError):
                fail()
            self.assertIn("tool", telemetry._current.get())
        finally:
            telemetry._current.reset(token)

        @telemetry.traced("chat")
        async def operation(fail=False):
            if fail:
                raise RuntimeError("synthetic operation failure")
            with telemetry.stage("llm"):
                return {"heard": "synthetic", "reply": "fixture"}

        with patch.object(telemetry, "record") as record:
            asyncio.run(operation())
            record.assert_called_once()
        with (
            patch.object(
                telemetry,
                "record",
                side_effect=sqlite3.OperationalError("synthetic confidential query"),
            ),
            self.assertLogs("homecortex.boundary") as captured,
        ):
            self.assertEqual(asyncio.run(operation())["reply"], "fixture")
        self.assertNotIn("confidential query", " ".join(captured.output))
        with self.assertRaises(RuntimeError):
            asyncio.run(operation(True))
        self.assertIsNone(telemetry._current.get())


if __name__ == "__main__":
    unittest.main()
