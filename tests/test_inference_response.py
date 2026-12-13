# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Verify early progress, unchanged fast responses and request isolation."""

import asyncio
import json
import unittest

from starlette.exceptions import HTTPException
from starlette.responses import StreamingResponse

from services.inference_progress import inference_progress, notify_inference_started
from transport.inference_response import inference_response


class InferenceResponseTests(unittest.IsolatedAsyncioTestCase):
    async def test_fast_commands_and_legacy_clients_have_no_progress(self):
        async def fast():
            return {"status": "success", "reply": "Synthetic acknowledgement"}

        for enabled in [True, False]:
            result = await inference_response(fast, enabled=enabled, language="fr")
            self.assertEqual(result["status"], "success")

        async def legacy():
            notify_inference_started()
            return {"status": "success"}

        self.assertEqual(
            await inference_response(legacy, enabled=False, language="fr"),
            {"status": "success"},
        )

    async def test_fast_inference_finishes_inside_the_quiet_progress_window(self):
        async def work():
            notify_inference_started()
            await asyncio.sleep(0.005)
            return {"status": "success", "reply": "Synthetic fast answer"}

        response = await inference_response(work, enabled=True, language="fr", delay_seconds=0.05)
        self.assertEqual(response["reply"], "Synthetic fast answer")

    async def test_slow_inference_and_cancellation_during_the_quiet_window(self):
        entered, finished = asyncio.Event(), asyncio.Event()

        async def work():
            notify_inference_started()
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                finished.set()

        response = await inference_response(work, enabled=True, language="en", delay_seconds=0.005)
        self.assertEqual(response.headers["X-Kira-Progress"], "thinking-en")
        reader = asyncio.create_task(anext(response.body_iterator))
        await asyncio.sleep(0)
        reader.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await reader
        await finished.wait()
        entered.clear()
        finished.clear()
        task = asyncio.create_task(inference_response(work, enabled=True, language="fr", delay_seconds=1))
        await entered.wait()
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(finished.wait(), 1)

    async def test_headers_arrive_before_the_answer_without_changing_json(self):
        release = asyncio.Event()

        async def work():
            await asyncio.to_thread(notify_inference_started)
            await release.wait()
            return {"status": "success", "reply": "Synthetic reasoning answer"}

        response = await inference_response(work, enabled=True, language="fr")
        self.assertIsInstance(response, StreamingResponse)
        self.assertEqual(response.headers["X-Kira-Progress"], "thinking-fr")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        sent = asyncio.Queue()

        async def send(message):
            await sent.put(message)

        async def receive():
            await asyncio.Event().wait()

        task = asyncio.create_task(
            response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
        )
        started = await asyncio.wait_for(sent.get(), 1)
        self.assertEqual(started["type"], "http.response.start")
        self.assertTrue(sent.empty())
        self.assertFalse(task.done())
        release.set()
        body = await asyncio.wait_for(sent.get(), 1)
        self.assertEqual(
            json.loads(body["body"])["reply"], "Synthetic reasoning answer"
        )
        await task

    async def test_language_and_request_context_are_independent(self):
        release = asyncio.Event()

        async def work():
            notify_inference_started()
            await release.wait()
            return {"status": "success"}

        responses = await asyncio.gather(
            inference_response(work, enabled=True, language="fr"),
            inference_response(work, enabled=True, language="en"),
            inference_response(work, enabled=True, language="unsupported"),
        )
        self.assertEqual(
            [response.headers["X-Kira-Progress"] for response in responses],
            ["thinking-fr", "thinking-en", "thinking-en"],
        )
        release.set()
        for response in responses:
            self.assertEqual(
                json.loads(await anext(response.body_iterator))["status"], "success"
            )
        calls = []
        with self.assertRaises(ValueError), inference_progress(lambda: calls.append(True)):
            notify_inference_started()
            raise ValueError("Synthetic failure")
        notify_inference_started()
        self.assertEqual(calls, [True])

    async def test_errors_before_headers_keep_the_http_error(self):
        async def rejected():
            raise HTTPException(status_code=503, detail="Synthetic overload")

        with self.assertRaises(HTTPException) as caught:
            await inference_response(rejected, enabled=True, language="fr")
        self.assertEqual(caught.exception.status_code, 503)

    async def test_errors_after_progress_do_not_expose_provider_details(self):
        release = asyncio.Event()

        async def failed():
            notify_inference_started()
            await release.wait()
            raise HTTPException(
                status_code=500, detail="Synthetic private provider detail"
            )

        response = await inference_response(failed, enabled=True, language="en")
        release.set()
        with self.assertLogs("transport.inference_response", level="WARNING"):
            body = await anext(response.body_iterator)
        self.assertEqual(
            json.loads(body), {"status": "error", "error_code": "processing_failed"}
        )
        self.assertNotIn(b"provider", body)

    async def test_disconnect_cancels_the_response_producer(self):
        finished = asyncio.Event()

        async def work():
            notify_inference_started()
            try:
                await asyncio.Event().wait()
            finally:
                finished.set()

        response = await inference_response(work, enabled=True, language="fr")
        reader = asyncio.create_task(anext(response.body_iterator))
        await asyncio.sleep(0)
        reader.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await reader
        await asyncio.wait_for(finished.wait(), 1)

    async def test_cancellation_before_routing_does_not_leave_a_producer(self):
        entered, finished = asyncio.Event(), asyncio.Event()

        async def work():
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                finished.set()

        request = asyncio.create_task(
            inference_response(work, enabled=True, language="fr")
        )
        await entered.wait()
        request.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await request
        await asyncio.wait_for(finished.wait(), 1)


if __name__ == "__main__":
    unittest.main()
