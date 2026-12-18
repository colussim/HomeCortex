# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Separate transient conversation state from authenticated memory ownership."""

from contextvars import ContextVar
from dataclasses import dataclass

type Scope = int | tuple[int, str]


@dataclass(frozen=True)
class ThreadContext:
    name: str
    history: list[dict[str, str]]


current_thread: ContextVar[ThreadContext | None] = ContextVar(
    "chat_thread", default=None
)


def scope(identity: int) -> Scope:
    thread = current_thread.get()
    return identity if thread is None else (identity, thread.name)


def owner(key: Scope) -> int:
    return key if isinstance(key, int) else key[0]
