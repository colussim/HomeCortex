# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_text_chat: ContextVar[bool] = ContextVar("homecortex_text_chat", default=False)


def is_text_chat() -> bool:
    return _text_chat.get()


@contextmanager
def text_chat() -> Iterator[None]:
    token = _text_chat.set(True)
    try:
        yield
    finally:
        _text_chat.reset(token)
