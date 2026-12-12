# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import asyncio
import unittest

from services.inference_profile import is_text_chat, text_chat
from services.request_scheduler import ExecutionSettings, RequestScheduler, SerialWorker


class InferenceProfileTests(unittest.IsolatedAsyncioTestCase):
    async def test_nested_scope_resets_after_provider_failure(self):
        self.assertFalse(is_text_chat())
        with text_chat():
            with self.assertRaisesRegex(RuntimeError, "Synthetic failure"), text_chat():
                self.assertTrue(is_text_chat())
                raise RuntimeError("Synthetic failure")
            self.assertTrue(is_text_chat())
        self.assertFalse(is_text_chat())

    async def test_simultaneous_voice_keeps_default_and_workers_copy_chat_scope(self):
        entered, release = asyncio.Event(), asyncio.Event()
        worker = SerialWorker("synthetic-profile")
        scheduler = RequestScheduler(ExecutionSettings.load())

        async def chat_turn():
            with text_chat():
                entered.set()
                await release.wait()
                return await scheduler.run("chat", worker.call, is_text_chat)

        task = asyncio.create_task(chat_turn())
        try:
            await asyncio.wait_for(entered.wait(), 2)
            self.assertFalse(await scheduler.run("voice", worker.call, is_text_chat))
            release.set()
            self.assertTrue(await task)
            self.assertFalse(await scheduler.run("voice", worker.call, is_text_chat))
        finally:
            release.set()
            await task
            await scheduler.aclose()
            worker.close()

    async def test_cancelled_chat_task_restores_caller_scope(self):
        entered = asyncio.Event()

        async def chat_turn():
            with text_chat():
                entered.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(chat_turn())
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(is_text_chat())
