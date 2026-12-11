# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Verify numeric timing privacy and propagation through real resource workers."""

import asyncio
import unittest

from services.request_scheduler import ExecutionSettings, RequestScheduler, SerialWorker
from services.stage_timing import StageTimings, observation, record, record_model, timed


class StageTimingTests(unittest.TestCase):
    def test_model_counters_discard_private_and_invalid_fields(self):
        with observation() as timings:
            record_model(
                {
                    "load_duration": 1000000,
                    "prompt_eval_duration": float("inf"),
                    "eval_duration": True,
                    "message": "private",
                    "token": "private",
                }
            )
            record_model(None)
        self.assertIn("llm_load;dur=1.000", timings.header())
        self.assertNotIn("llm_generate", timings.header())
        self.assertNotIn("llm_prompt", timings.header())
        self.assertNotIn("private", timings.header())

    def test_only_allowlisted_finite_numeric_durations_reach_header(self):
        timings = StageTimings()
        for value in (-1, float("nan"), float("inf"), True, "private"):
            with self.assertRaises(ValueError):
                timings.record("llm", value)
        with self.assertRaises(ValueError):
            timings.record("private room or token", 0)
        timings.record("llm", 1.5)
        timings.record("llm", 2)
        self.assertEqual(timings.header(), "llm;dur=3.500")

    def test_nested_requests_and_exceptions_reset_context(self):
        @timed("tts")
        def fail():
            raise RuntimeError("synthetic")

        with observation() as outer:
            record("llm", 1)
            with self.assertRaises(RuntimeError), observation() as inner:
                fail()
            record("whisper", 2)
        self.assertIn("tts;dur=", inner.header())
        self.assertNotIn("tts;dur=", outer.header())
        before = outer.header()
        record("llm", 9)
        self.assertEqual(before, outer.header())

    def test_context_crosses_both_workers_without_crossing_identities(self):
        async def run():
            scheduler = RequestScheduler(ExecutionSettings())
            worker = SerialWorker("synthetic-timing")

            async def request(identity):
                with observation() as timings:
                    await scheduler.run(identity, worker.call, record, "llm", identity)
                return timings.header()

            try:
                results = await asyncio.gather(request(1), request(2))
                self.assertIn("llm;dur=1.000", results[0])
                self.assertIn("llm;dur=2.000", results[1])
                self.assertIn("queue;dur=", results[0])
            finally:
                await scheduler.aclose()
                worker.close()

        asyncio.run(run())
