# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Check the statistics used in diagnostic reports without importing AI models."""

import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "measure_runtime", Path(__file__).parents[1] / "scripts/measure-runtime.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SummaryTests(unittest.TestCase):
    def test_empty_samples_are_explicit(self):
        self.assertEqual(module.summarize([]), {"count": 0})

    def test_even_sample_median_and_nearest_rank_tail(self):
        report = module.summarize([90, 10, 40, 20])
        self.assertEqual(report["p50_ms"], 30)
        self.assertEqual(report["p95_ms"], 90)
        self.assertEqual(report["count"], 4)

    def test_tail_percentile_is_not_always_the_maximum(self):
        report = module.summarize(list(range(1, 101)))
        self.assertEqual(report["p95_ms"], 95)


if __name__ == "__main__":
    unittest.main()
