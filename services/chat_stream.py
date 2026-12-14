# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import asyncio
import queue
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any


class ChatCancelled(asyncio.CancelledError):
    pass


class ChatStream:
    def __init__(self) -> None:
        self.events: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=32)
        self.cancelled = threading.Event()

    def check(self) -> None:
        if self.cancelled.is_set():
            raise ChatCancelled("Chat generation was cancelled")

    def emit(self, event: dict[str, Any]) -> None:
        while True:
            self.check()
            try:
                self.events.put(event, timeout=0.1)
                return
            except queue.Full:
                continue

    def receive(self) -> dict[str, Any] | None:
        try:
            return self.events.get(timeout=0.25)
        except queue.Empty:
            return None


_current: ContextVar[ChatStream | None] = ContextVar("homecortex_chat_stream", default=None)


def current_stream() -> ChatStream | None:
    return _current.get()


def chat_phase(phase: str) -> None:
    stream = current_stream()
    if stream is not None:
        stream.emit({"type": "status", "phase": phase})


@contextmanager
def streaming_chat(stream: ChatStream) -> Iterator[None]:
    token = _current.set(stream)
    try:
        stream.check()
        yield
    finally:
        _current.reset(token)
