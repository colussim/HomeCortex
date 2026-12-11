# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Prevent private or invalid provider fields from reaching profile reports."""

import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "profile_first", Path(__file__).parents[1] / "scripts/profile-first-response.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class NumericMetricsTests(unittest.TestCase):
    def test_only_valid_allowlisted_numeric_fields_are_exported(self):
        raw = {
            "message": {"content": "private"},
            "token": "private",
            "load_duration": 1500000,
            "eval_count": 3,
            "prompt_eval_count": True,
            "eval_duration": -1,
            "total_duration": float("nan"),
            "prompt_eval_duration": float("inf"),
        }
        self.assertEqual(
            module.numeric_metrics(raw), {"load_duration_ms": 1.5, "eval_count": 3}
        )

    def test_missing_or_zero_counters_are_explicit(self):
        self.assertEqual(module.numeric_metrics({}), {})
        self.assertEqual(
            module.numeric_metrics({"load_duration": 0, "prompt_eval_cached_count": 0}),
            {"load_duration_ms": 0, "prompt_eval_cached_count": 0},
        )
