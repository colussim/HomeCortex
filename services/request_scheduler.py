# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Bound blocking request work while preserving each conversation's turn order."""

import asyncio
import contextvars
import logging
import math
import threading
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import Any

from services.stage_timing import record


class RequestBusy(RuntimeError):
    """The request was rejected before executing any application work."""


class RequestQueueTimeout(RequestBusy):
    """The request expired while waiting, before application work began."""


@dataclass(frozen=True)
class ExecutionSettings:
    request_workers: int = 2
    max_pending_requests: int = 8
    per_identity_pending: int = 2
    queue_timeout_seconds: float = 15

    def __post_init__(self):
        for value in (
            self.request_workers,
            self.max_pending_requests,
            self.per_identity_pending,
        ):
            if type(value) is not int or value < 1:
                raise ValueError("Request concurrency limits must be positive integers")
        if (
            self.request_workers > self.max_pending_requests
            or self.per_identity_pending > self.max_pending_requests
        ):
            raise ValueError(
                "Worker and identity limits cannot exceed admission capacity"
            )
        if (
            type(self.queue_timeout_seconds) not in (int, float)
            or not math.isfinite(self.queue_timeout_seconds)
            or self.queue_timeout_seconds <= 0
        ):
            raise ValueError("Queue timeout must be finite and positive")

    @classmethod
    def load(cls, path="config/kira.yaml"):
        import yaml

        with open(path, encoding="utf-8") as stream:
            config = yaml.safe_load(stream) or {}
        values = config.get("performance", {})
        if not isinstance(values, dict):
            raise TypeError("performance must be a configuration mapping")
        return cls(
            **{
                name: values[name]
                for name in cls.__dataclass_fields__
                if name in values
            }
        )


@dataclass
class _Identity:
    lock: asyncio.Lock
    pending: int = 0


@dataclass
class _Job:
    started: bool = False
    detached: bool = False


class RequestScheduler:
    def __init__(self, settings: ExecutionSettings):
        self.settings = settings
        self._executor = ThreadPoolExecutor(
            max_workers=settings.request_workers,
            thread_name_prefix="homecortex-request",
        )
        self._slots = asyncio.Semaphore(settings.request_workers)
        self._identities: dict[int, _Identity] = {}
        self._jobs: set[asyncio.Task] = set()
        self._pending = 0
        self._closed = False

    @property
    def pending(self):
        return self._pending

    async def run(
        self, identity: Any, function: Callable[..., Any], *args: Any,
        before_slot: Callable[[], Awaitable[None]] | None = None, **kwargs: Any,
    ) -> Any:
        if self._closed or self._pending >= self.settings.max_pending_requests:
            raise RequestBusy("Request admission capacity reached")
        entry = self._identities.get(identity)
        if entry is None:
            entry = self._identities[identity] = _Identity(asyncio.Lock())
        if entry.pending >= self.settings.per_identity_pending:
            raise RequestBusy("Conversation admission capacity reached")
        entry.pending += 1
        self._pending += 1
        state = _Job()
        context = contextvars.copy_context()
        task = asyncio.create_task(
            self._execute(
                entry, state, partial(context.run, partial(function, *args, **kwargs)), before_slot
            )
        )
        self._jobs.add(task)

        def finished(completed):
            self._jobs.discard(completed)
            self._pending -= 1
            entry.pending -= 1
            if entry.pending == 0:
                self._identities.pop(identity, None)
            if not completed.cancelled():
                error = completed.exception()
                if error is not None and state.detached:
                    logging.getLogger(__name__).warning(
                        "Detached request failed",
                        extra={"error_type": type(error).__name__},
                    )

        task.add_done_callback(finished)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # A running thread cannot safely be stopped or allowed to lose its lock.
            # Waiting work can still be cancelled without causing delayed actions.
            state.detached = True
            if not state.started:
                task.cancel()
            raise

    async def _execute(
        self, entry: _Identity, state: _Job, operation: Callable[[], Any],
        before_slot: Callable[[], Awaitable[None]] | None,
    ) -> Any:
        identity_acquired = slot_acquired = False
        started = time.perf_counter()
        try:
            try:
                async with asyncio.timeout(self.settings.queue_timeout_seconds):
                    await entry.lock.acquire()
                    identity_acquired = True
                    # Preserve turn order without occupying a worker needed for audio.
                    if before_slot is not None:
                        await before_slot()
                    await self._slots.acquire()
                    slot_acquired = True
            except TimeoutError as error:
                raise RequestQueueTimeout("Request expired before execution") from error
            state.started = True
            working = time.perf_counter()
            record("queue", (working - started) * 1000)
            result = await asyncio.get_running_loop().run_in_executor(
                self._executor, operation
            )
            logging.getLogger("uvicorn.error").info(
                "Request scheduling completed: wait_ms=%.2f, work_ms=%.2f",
                (working - started) * 1000,
                (time.perf_counter() - working) * 1000,
            )
            return result
        finally:
            if slot_acquired:
                self._slots.release()
            if identity_acquired:
                entry.lock.release()

    async def aclose(self):
        self._closed = True
        if self._jobs:
            await asyncio.gather(*tuple(self._jobs), return_exceptions=True)
        self.close()

    def close(self):
        self._closed = True
        self._executor.shutdown(wait=True, cancel_futures=False)


class SerialWorker:
    """Own a shared model/cache on one thread, including its startup warm-up."""

    def __init__(self, name):
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self._thread_id = None

    def call(self, function, *args, **kwargs):
        if self._thread_id == threading.get_ident():
            return function(*args, **kwargs)

        context = contextvars.copy_context()

        def execute():
            self._thread_id = threading.get_ident()
            return context.run(function, *args, **kwargs)

        return self._executor.submit(execute).result()

    def close(self):
        self._executor.shutdown(wait=True, cancel_futures=False)
