# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Collect request-scoped numeric stage durations without retaining user data."""

import contextvars
import math
import threading
import time
from contextlib import contextmanager
from functools import wraps

_active: contextvars.ContextVar[StageTimings | None] = contextvars.ContextVar("homecortex_stage_timing", default=None)
_names = frozenset(
    {
        "server",
        "queue",
        "whisper",
        "llm",
        "llm_load",
        "llm_prompt",
        "llm_generate",
        "tts",
        "tts_http",
        "tts_convert",
        "tts_cache",
        "cache_hit",
        "cache_miss",
    }
)


class StageTimings:
    def __init__(self):
        self._values = {}
        self._lock = threading.Lock()

    def record(self, name, duration_ms):
        if name not in _names:
            raise ValueError("Unsupported timing stage")
        if (
            type(duration_ms) not in (int, float)
            or not math.isfinite(duration_ms)
            or duration_ms < 0
        ):
            raise ValueError("Timing must be finite and nonnegative")
        with self._lock:
            self._values[name] = self._values.get(name, 0) + duration_ms

    def header(self):
        with self._lock:
            return ", ".join(
                f"{name};dur={value:.3f}"
                for name, value in sorted(self._values.items())
            )


def record(name, duration_ms):
    active = _active.get()
    if active is not None:
        active.record(name, duration_ms)


def record_model(raw):
    """Read only finite provider duration counters; never retain model text."""
    if not hasattr(raw, "get"):
        return
    for stage, field in (
        ("llm_load", "load_duration"),
        ("llm_prompt", "prompt_eval_duration"),
        ("llm_generate", "eval_duration"),
    ):
        value = raw.get(field)
        if type(value) in (int, float) and math.isfinite(value) and value >= 0:
            record(stage, value / 1e6)


@contextmanager
def span(name):
    started = time.perf_counter()
    try:
        yield
    finally:
        record(name, (time.perf_counter() - started) * 1000)


@contextmanager
def observation():
    timings = StageTimings()
    token = _active.set(timings)
    try:
        with span("server"):
            yield timings
    finally:
        _active.reset(token)


def timed(name):
    if name not in _names:
        raise ValueError("Unsupported timing stage")

    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            with span(name):
                return function(*args, **kwargs)

        return wrapped

    return decorate
