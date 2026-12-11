# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Scope progress to the current request without exposing its content."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_notifier: ContextVar[Callable[[], None] | None] = ContextVar(
    "inference_progress_notifier", default=None
)


@contextmanager
def inference_progress(notifier: Callable[[], None]) -> Iterator[None]:
    token = _notifier.set(notifier)
    try:
        yield
    finally:
        _notifier.reset(token)


def notify_inference_started() -> None:
    notifier = _notifier.get()
    if notifier is not None:
        notifier()
