# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import asyncio
import hashlib
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager

Key = tuple[int, str, bytes]


class VoiceAdmission:
    """Coordinate optional work and the first audio window on the server loop."""

    def __init__(self) -> None:
        self._openings: set[asyncio.Future[None]] = set()
        self.prepare_after = 0.0

    @property
    def starting(self) -> bool:
        return bool(self._openings)

    @contextmanager
    def opening(self) -> Iterator[None]:
        pending: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._openings.add(pending)
        try:
            yield
        finally:
            self._openings.remove(pending)
            pending.set_result(None)

    async def yield_to_speech(self, timeout: float = 0.65) -> None:
        # Snapshot existing openings so later arrivals cannot extend the wait.
        if self._openings:
            await asyncio.wait(tuple(self._openings), timeout=timeout)

    def retain_prefix(self) -> None:
        # A real turn already evaluated the instruction and possibly more history.
        self.prepare_after = asyncio.get_running_loop().time() + 90


class VoicePreviews:
    """Share only identical complete waveforms on the owning event loop."""

    def __init__(self, capacity: int = 32, lifetime: float = 5.0) -> None:
        self._capacity = capacity
        self._lifetime = lifetime
        self._entries: dict[Key, asyncio.Future[str | None]] = {}

    @staticmethod
    def key(identity: int, thread: str, audio: bytes) -> Key:
        return identity, thread, hashlib.sha256(audio).digest()

    def _expire(self, key: Key, entry: asyncio.Future[str | None]) -> None:
        if self._entries.get(key) is entry:
            del self._entries[key]

    async def prepare(
        self, key: Key, transcribe: Callable[[], Awaitable[str | None]]
    ) -> None:
        if key in self._entries or len(self._entries) >= self._capacity:
            return
        loop = asyncio.get_running_loop()
        entry = self._entries[key] = loop.create_future()
        try:
            text = await transcribe()
            if text and len(text) <= 8000:
                entry.set_result(text)
                loop.call_later(self._lifetime, self._expire, key, entry)
        finally:
            if not entry.done():
                entry.set_result(None)
                self._expire(key, entry)

    async def take(self, key: Key) -> str | None:
        entry = self._entries.pop(key, None)
        return await asyncio.shield(entry) if entry is not None else None
