# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Verify turn isolation, bounded work, cancellation and shared model ownership."""

import asyncio
import threading
import unittest
from unittest.mock import Mock

from services.request_scheduler import (
    ExecutionSettings,
    RequestBusy,
    RequestQueueTimeout,
    RequestScheduler,
    SerialWorker,
)


async def until(predicate):
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(0.005)


class SchedulerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.schedulers = []
        self.events = []

    def scheduler(self, **values):
        result = RequestScheduler(ExecutionSettings(**values))
        self.schedulers.append(result)
        return result

    def event(self):
        result = threading.Event()
        self.events.append(result)
        return result

    async def asyncTearDown(self):
        for event in self.events:
            event.set()
        for scheduler in self.schedulers:
            await scheduler.aclose()

    async def test_speech_priority_keeps_identity_and_frees_the_only_worker(self):
        scheduler = self.scheduler(request_workers=1)
        ready = asyncio.Event()
        calls = []
        first = asyncio.create_task(
            scheduler.run(1, calls.append, "turn", before_slot=ready.wait)
        )
        await until(lambda: scheduler.pending == 1)
        second = asyncio.create_task(scheduler.run(1, calls.append, "followup"))
        await asyncio.wait_for(scheduler.run(2, calls.append, "audio"), 1)
        self.assertEqual(calls, ["audio"])
        ready.set()
        await asyncio.gather(first, second)
        self.assertEqual(calls, ["audio", "turn", "followup"])

    async def test_different_identities_overlap_without_blocking_event_loop(self):
        scheduler = self.scheduler()
        first, second, release = self.event(), self.event(), self.event()

        def work(entered):
            entered.set()
            self.assertTrue(release.wait(2))
            return threading.get_ident()

        a = asyncio.create_task(scheduler.run(1, work, first))
        b = asyncio.create_task(scheduler.run(2, work, second))
        await until(lambda: first.is_set() and second.is_set())
        self.assertEqual(scheduler.pending, 2)
        release.set()
        self.assertNotEqual(await a, await b)

    async def test_same_identity_keeps_complete_turns_in_order(self):
        scheduler = self.scheduler()
        entered, release = self.event(), self.event()
        order = []

        def first():
            order.append("first-start")
            entered.set()
            release.wait(2)
            order.append("first-commit")

        a = asyncio.create_task(scheduler.run(1, first))
        await until(entered.is_set)
        b = asyncio.create_task(
            scheduler.run(1, lambda: order.append("second-context"))
        )
        await until(lambda: scheduler.pending == 2)
        self.assertEqual(order, ["first-start"])
        release.set()
        await asyncio.gather(a, b)
        self.assertEqual(order, ["first-start", "first-commit", "second-context"])

    async def test_global_and_identity_admission_reject_before_execution(self):
        scheduler = self.scheduler(
            request_workers=1, max_pending_requests=2, per_identity_pending=1
        )
        entered, release = self.event(), self.event()

        def hold():
            entered.set()
            release.wait(2)

        a = asyncio.create_task(scheduler.run(1, hold))
        await until(entered.is_set)
        rejected = Mock()
        with self.assertRaises(RequestBusy):
            await scheduler.run(1, rejected)
        b = asyncio.create_task(scheduler.run(2, lambda: None))
        await until(lambda: scheduler.pending == 2)
        with self.assertRaises(RequestBusy):
            await scheduler.run(3, rejected)
        rejected.assert_not_called()
        release.set()
        await asyncio.gather(a, b)

    async def test_queue_deadline_never_starts_expired_work(self):
        scheduler = self.scheduler(
            request_workers=1, max_pending_requests=3, queue_timeout_seconds=0.03
        )
        entered, release = self.event(), self.event()

        def hold():
            entered.set()
            release.wait(2)

        a = asyncio.create_task(scheduler.run(1, hold))
        await until(entered.is_set)
        expired = Mock()
        with self.assertRaises(RequestQueueTimeout):
            await scheduler.run(2, expired)
        expired.assert_not_called()
        self.assertEqual(scheduler.pending, 1)
        release.set()
        await a
        self.assertEqual(await scheduler.run(2, lambda: "new"), "new")

    async def test_cancelling_waiting_request_releases_admission(self):
        scheduler = self.scheduler(request_workers=1)
        entered, release = self.event(), self.event()

        def hold():
            entered.set()
            release.wait(2)

        a = asyncio.create_task(scheduler.run(1, hold))
        await until(entered.is_set)
        operation = Mock()
        waiting = asyncio.create_task(scheduler.run(1, operation))
        await until(lambda: scheduler.pending == 2)
        waiting.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiting
        await until(lambda: scheduler.pending == 1)
        operation.assert_not_called()
        release.set()
        await a

    async def test_cancelled_active_request_retains_identity_until_commit(self):
        scheduler = self.scheduler()
        entered, release = self.event(), self.event()
        order = []

        def first():
            entered.set()
            release.wait(2)
            order.append("committed")

        a = asyncio.create_task(scheduler.run(1, first))
        await until(entered.is_set)
        a.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await a
        b = asyncio.create_task(scheduler.run(1, lambda: order.append("next-turn")))
        await until(lambda: scheduler.pending == 2)
        self.assertEqual(order, [])
        release.set()
        await b
        self.assertEqual(order, ["committed", "next-turn"])

    async def test_failed_work_releases_locks_and_capacity(self):
        scheduler = self.scheduler()

        def fail():
            raise ValueError("synthetic failure")

        with self.assertRaises(ValueError):
            await scheduler.run(1, fail)
        self.assertEqual(await scheduler.run(1, lambda: "ok"), "ok")
        self.assertEqual(scheduler.pending, 0)

    async def test_close_drains_work_and_rejects_new_admission(self):
        scheduler = self.scheduler()
        entered, release = self.event(), self.event()

        def hold():
            entered.set()
            release.wait(2)

        a = asyncio.create_task(scheduler.run(1, hold))
        await until(entered.is_set)
        closing = asyncio.create_task(scheduler.aclose())
        await until(lambda: scheduler._closed)
        with self.assertRaises(RequestBusy):
            await scheduler.run(2, lambda: None)
        release.set()
        await asyncio.gather(a, closing)
        self.assertEqual(scheduler.pending, 0)


class WorkerAndSettingsTests(unittest.TestCase):
    def test_warmup_inference_and_nested_calls_use_one_thread(self):
        worker = SerialWorker("synthetic-model")
        try:
            warmup = worker.call(threading.get_ident)
            actual = worker.call(lambda: worker.call(threading.get_ident))
            self.assertEqual(warmup, actual)
            self.assertNotEqual(warmup, threading.get_ident())
        finally:
            worker.close()
        with self.assertRaises(RuntimeError):
            worker.call(lambda: None)

    def test_invalid_limits_are_rejected(self):
        for values in [
            {"request_workers": 0},
            {"request_workers": True},
            {"max_pending_requests": 1},
            {"per_identity_pending": 9},
            {"queue_timeout_seconds": 0},
            {"queue_timeout_seconds": float("nan")},
            {"queue_timeout_seconds": True},
        ]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                ExecutionSettings(**values)
