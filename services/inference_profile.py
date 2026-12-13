# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_text_chat: ContextVar[bool] = ContextVar("homecortex_text_chat", default=False)
_spoken_summary: ContextVar[bool] = ContextVar("homecortex_spoken_summary", default=False)


def is_text_chat() -> bool:
    return _text_chat.get()


def is_spoken_summary() -> bool:
    return _spoken_summary.get()


@contextmanager
def spoken_summary(enabled: bool = True) -> Iterator[None]:
    token = _spoken_summary.set(enabled)
    try:
        yield
    finally:
        _spoken_summary.reset(token)


@contextmanager
def text_chat() -> Iterator[None]:
    token = _text_chat.set(True)
    try:
        yield
    finally:
        _text_chat.reset(token)
