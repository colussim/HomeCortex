# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import asyncio
import copy
import json
import threading
import types
import unittest
from contextlib import asynccontextmanager
from dataclasses import replace
from unittest.mock import Mock, patch

import httpx

from services.chat_stream import (
    ChatCancelled,
    ChatStream,
    chat_phase,
    current_stream,
    streaming_chat,
)
from services.request_scheduler import ExecutionSettings, RequestScheduler
from services.voice_sentences import VoiceSentences
from tests.test_llm_residency import load_backend
from tests.test_voice_routing_integration import load_server
from transport.chat_response import chat_response


def model_chunk(content="", *, calls=None, done=False, reason="stop"):
    return types.SimpleNamespace(
        message=types.SimpleNamespace(content=content, tool_calls=calls, thinking="private reasoning"),
        done=done, done_reason=reason,
    )


@asynccontextmanager
async def endpoint_fixture():
    server = await asyncio.to_thread(load_server)
    server.KIRA = copy.deepcopy(server.KIRA)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="https://test.invalid")
    try:
        yield server, client
    finally:
        await client.aclose()
        await server.REQUEST_SCHEDULER.aclose()
        for worker in (server.LOCAL_LLM_WORKER, server.TTS_WORKER, server.SPEECH_WORKER):
            worker.close()


class ChatStreamStateTests(unittest.TestCase):
    def test_context_resets_and_backpressure_stops_on_cancellation(self):
        stream = ChatStream()
        self.assertIsNone(current_stream())
        chat_phase("thinking")
        with streaming_chat(stream):
            self.assertIs(current_stream(), stream)
            chat_phase("searching")
        self.assertEqual(stream.receive(), {"type": "status", "phase": "searching"})
        self.assertIsNone(current_stream())
        self.assertIsNone(stream.receive())
        for _ in range(32):
            stream.emit({"type": "delta", "text": "x"})
        started = threading.Event()
        def blocked_writer():
            started.set()
            with self.assertRaises(ChatCancelled):
                stream.emit({"type": "delta", "text": "blocked"})
        thread = threading.Thread(target=blocked_writer)
        thread.start()
        self.assertTrue(started.wait(1))
        stream.cancelled.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        with self.assertRaises(ChatCancelled), streaming_chat(stream):
            self.fail("Cancelled work must not begin")
        self.assertIsNone(current_stream())

    def test_native_model_stream_excludes_reasoning_and_retains_settings(self):
        backend, sdk = load_backend()
        stream = ChatStream()
        sdk.Client.return_value.chat.return_value = iter([
            model_chunk(), model_chunk("Hello "), model_chunk("world", done=True),
        ])
        with streaming_chat(stream):
            result = backend.chat_stream([{"role": "user", "content": "Test"}], None, stream)
        self.assertEqual(result["content"], "Hello world")
        self.assertIsNone(result["tool_calls"])
        self.assertEqual([stream.receive(), stream.receive()], [
            {"type": "delta", "text": "Hello "}, {"type": "delta", "text": "world"},
        ])
        options = sdk.Client.return_value.chat.call_args.kwargs
        self.assertTrue(options["stream"])
        self.assertEqual(options["model"], "configured-model")
        self.assertEqual(options["options"]["num_ctx"], 4096)
        sdk.Client.return_value._client.close.assert_called_once()

    def test_direct_speech_keeps_paragraphs_without_changing_other_model_requests(self):
        backend, sdk = load_backend()
        direct = VoiceSentences()
        direct.enabled = direct.direct = True
        for stream, tools, keep_breaks in [
            (direct, None, True),
            (direct, [{"type": "function"}], False),
            (VoiceSentences(), None, False),
            (ChatStream(), None, False),
        ]:
            sdk.Client.return_value.chat.return_value = iter([
                model_chunk("An opening sentence."),
                model_chunk("\n\nThe explanation follows.", done=True),
            ])
            result = backend.chat_stream([], tools, stream)
            options = sdk.Client.return_value.chat.call_args.kwargs["options"]
            self.assertEqual(options["num_predict"], backend.LLM_NUM_PREDICT)
            if keep_breaks:
                self.assertNotIn("stop", options)
                self.assertEqual(stream.receive(), {"sentence": "An opening sentence."})
                self.assertEqual(result["content"], "An opening sentence.\n\nThe explanation follows.")
            else:
                self.assertEqual(options["stop"], [".\n", "\n\n"])

    def test_tool_selection_retracts_draft_and_suppresses_later_model_prose(self):
        backend, sdk = load_backend()
        call = {"function": {"name": "web_search", "arguments": {"query": "test"}}}
        sdk.Client.return_value.chat.return_value = iter([
            model_chunk("Provisional"), model_chunk(calls=[call]), model_chunk("Ignore this", done=True),
        ])
        stream = ChatStream()
        result = backend.chat_stream([], [call], stream)
        self.assertEqual(result["content"], "")
        self.assertEqual(result["tool_calls"], [call])
        self.assertEqual(stream.receive()["type"], "delta")
        self.assertEqual(stream.receive(), {"type": "reset"})
        self.assertIsNone(stream.receive())

    def test_model_failure_and_cancellation_always_close_owned_resources(self):
        for mode in ("cancel", "failure", "empty", "incomplete", "length", "oversized", "tools"):
            with self.subTest(mode=mode):
                backend, sdk = load_backend()
                stream = ChatStream()
                closed = []
                def chunks(mode=mode, stream=stream, closed=closed):
                    try:
                        if mode == "cancel":
                            stream.cancelled.set()
                        if mode == "failure":
                            raise OSError("Synthetic provider detail")
                        if mode != "empty":
                            yield model_chunk(
                                "x" * 65537 if mode == "oversized" else "text",
                                done=mode != "incomplete", reason="length" if mode == "length" else "stop",
                                calls=[{}] * 17 if mode == "tools" else None,
                            )
                    finally:
                        closed.append(True)
                sdk.Client.return_value.chat.return_value = chunks()
                with self.assertRaises((ChatCancelled, OSError, ValueError)):
                    backend.chat_stream([], None, stream)
                self.assertEqual(closed, [True])
                sdk.Client.return_value._client.close.assert_called_once()
        backend, sdk = load_backend()
        sdk.Client.return_value.chat.return_value = iter([model_chunk(done=True)])
        with self.assertRaisesRegex(ValueError, "no answer"):
            backend.chat_stream([], None, ChatStream())

    def test_other_backends_keep_buffered_fallback_and_observe_stop(self):
        backend, _ = load_backend()
        fallback = Mock()
        fallback.chat.return_value = {"content": "Buffered"}
        backend._backend_instance = fallback
        stream = ChatStream()
        self.assertEqual(backend.chat_stream([], None, stream), {"content": "Buffered"})
        fallback.chat.side_effect = lambda *_: stream.cancelled.set()
        with self.assertRaises(ChatCancelled):
            backend.chat_stream([], None, stream)


class ChatResponseTests(unittest.IsolatedAsyncioTestCase):
    async def test_events_arrive_before_completion_and_final_reply_is_authoritative(self):
        release = asyncio.Event()
        def generate():
            current_stream().emit({"type": "delta", "text": "First"})
        async def operation():
            await asyncio.to_thread(generate)
            await release.wait()
            return {"reply": "First complete answer"}
        response = chat_response(operation)
        events = response.body_iterator
        self.assertIn(b"thinking", await anext(events))
        self.assertEqual(json.loads(await anext(events)), {"type": "delta", "text": "First"})
        release.set()
        final = json.loads(await anext(events))
        self.assertEqual(final["result"]["reply"], "First complete answer")
        with self.assertRaises(StopAsyncIteration):
            await anext(events)
        self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_errors_are_generic_and_cancelled_work_has_no_terminal_success(self):
        async def failure():
            raise ValueError("Private provider detail")
        with self.assertLogs("transport.chat_response", level="WARNING") as logs:
            response = chat_response(failure)
            events = [event async for event in response.body_iterator]
        self.assertNotIn("Private", str(events) + str(logs.output))
        self.assertEqual(json.loads(events[-1])["type"], "error")

    async def test_disconnect_keeps_identity_locked_until_model_unwinds(self):
        scheduler = RequestScheduler(ExecutionSettings(queue_timeout_seconds=2))
        started, release = threading.Event(), threading.Event()
        state = []
        def work():
            stream = current_stream()
            state.append(stream)
            stream.emit({"type": "delta", "text": "partial"})
            started.set()
            release.wait(2)
            stream.check()
        async def operation():
            await scheduler.run(1, work)
            return {"reply": "Should never complete"}
        events = chat_response(operation).body_iterator
        try:
            await anext(events)
            await anext(events)
            self.assertTrue(started.is_set())
            await events.aclose()
            self.assertTrue(state[0].cancelled.is_set())
            next_turn = asyncio.create_task(scheduler.run(1, lambda: "next"))
            await asyncio.sleep(0)
            self.assertFalse(next_turn.done())
            release.set()
            self.assertEqual(await asyncio.wait_for(next_turn, 2), "next")
        finally:
            release.set()
            await scheduler.aclose()

    async def test_waiting_stream_uses_empty_heartbeats(self):
        async def operation():
            await asyncio.Event().wait()
        clock = Mock()
        clock.monotonic.side_effect = [0, 6, 6]
        with patch("transport.chat_response.time", clock):
            events = chat_response(operation).body_iterator
            await anext(events)
            self.assertEqual(await anext(events), b"\n")
            await events.aclose()


class ChatEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_authentication_validation_fast_paths_and_legacy_contract(self):
        async with endpoint_fixture() as (server, client):
            for body, status in (({}, 400), ({"text": 1}, 400), ({"text": "x", "room": []}, 400),
                                 ({"text": "x", "room": "r" * 129}, 400), ({"text": "x" * 65537}, 400),
                                 ({"text": "x" * 85000}, 413), ({"text": "\ud800"}, 400)):
                response = await client.post("/chat/stream", content=json.dumps(body), headers={"X-Token": "synthetic_one"})
                self.assertEqual(response.status_code, status)
            invalid = await client.post("/chat/stream", content="{", headers={"X-Token": "synthetic_one"})
            self.assertEqual(invalid.status_code, 400)
            denied = await client.post("/chat/stream", json={"text": "Test"})
            self.assertEqual(denied.status_code, 403)
            server.llm.chat_stream.assert_not_called()
            for token in ("synthetic_one", "synthetic_admin"):
                response = await client.post("/chat/stream", json={"text": "Qui es-tu ?"}, headers={"X-Token": token})
                self.assertEqual(response.headers["content-type"], "application/x-ndjson")
                self.assertTrue(json.loads(response.text.splitlines()[-1])["result"]["reply"])
            legacy = await client.post("/chat", json={"text": "Qui es-tu ?"}, headers={"X-Token": "synthetic_one"})
            self.assertEqual(legacy.json()["status"], "success")

    async def test_ten_turn_history_corrections_tools_and_identity_isolation(self):
        async with endpoint_fixture() as (server, client):
            server.KIRA._d["conversation"]["response_reuse_enabled"] = False
            contexts = []
            def model(messages, tools, stream):
                stream.check()
                contexts.append(messages)
                text = messages[-1]["content"]
                stream.emit({"type": "delta", "text": "Synthetic "})
                return {"content": "Synthetic answer: " + text, "raw": {}, "tool_calls": None}
            server.llm.chat_stream.side_effect = model
            turns = ["Parlons des planètes", "Compare Mars et Vénus", "Et la deuxième ?", "Pourquoi ?",
                     "Non, je parlais de Mars", "Développe ce point", "Donne un exemple", "Résume", "Et la première ?", "Que comparions-nous ?"]
            for index, text in enumerate(turns):
                response = await client.post("/chat/stream", json={"text": text, "room": "study"}, headers={"X-Token": "synthetic_one"})
                events = [json.loads(line) for line in response.text.splitlines() if line]
                self.assertEqual(events[-1]["type"], "done")
                self.assertEqual(events[-1]["result"]["reply"], "Synthetic answer: " + text)
                self.assertEqual(contexts[-1][-1]["content"], text)
                self.assertEqual(len(contexts[-1][2:-1]), index * 2)
            self.assertIn(turns[4], str(contexts[-1]))
            await client.post("/chat/stream", json={"text": "Separate identity"}, headers={"X-Token": "synthetic_two"})
            self.assertEqual(contexts[-1][2:-1], [])
            self.assertNotIn(turns[0], str(contexts[-1]))
            server.llm.chat_stream.side_effect = ValueError("Private inference detail")
            failure = await client.post("/chat/stream", json={"text": "Failure test"}, headers={"X-Token": "synthetic_one"})
            self.assertNotIn("Private", failure.text)
            self.assertEqual(json.loads(failure.text.splitlines()[-1])["type"], "error")

    async def test_tools_and_cancellation_never_commit_partial_model_text(self):
        async with endpoint_fixture() as (server, client):
            server.KIRA._d["conversation"]["response_reuse_enabled"] = False
            tool = Mock(return_value={"status": "found", "answer": "Verified evidence", "sources": []})
            server.SERVICES_DYNAMIQUES["web_search"] = tool
            call = {"function": {"name": "web_search", "arguments": {"query": "synthetic"}}}
            server.llm.chat_stream.side_effect = [
                {"content": "", "tool_calls": [call], "raw": {}},
                {"content": "Information vérifiée.", "raw": {}},
            ]
            response = await client.post("/chat/stream", json={"text": "Explain this subject"}, headers={"X-Token": "synthetic_one"})
            self.assertIn('"phase": "searching"', response.text)
            self.assertEqual(json.loads(response.text.splitlines()[-1])["result"]["reply"], "Information vérifiée.")
            tool.assert_called_once()
            server.memory.save_exchange.reset_mock()
            server.llm.chat_stream.side_effect = ChatCancelled("Synthetic cancellation")
            stream = ChatStream()
            with streaming_chat(stream), self.assertRaises(asyncio.CancelledError):
                await server._dispatch(-1001, server._run_pipeline, "Another question", {"id": -1001, "room": "study"})
            server.memory.save_exchange.assert_not_called()


class ChatInstructionTests(unittest.TestCase):
    def test_chat_policy_is_separate_from_voice_and_validates_its_bound(self):
        from services.conversation_context import ConversationContext
        context = ConversationContext("Base", "{room}", "", "English", "City", spoken_instruction="Voice policy", chat_instruction="Chat policy")
        args = {"user_text": "Test", "satellite": {"room": "office"}, "history": [], "memory_context": "", "date": "today"}
        self.assertIn("Chat policy", context.messages(**args)[0]["content"])
        self.assertNotIn("Chat policy", context.messages(**args, spoken=True)[0]["content"])
        for value in (None, 2, "x" * 4097):
            with self.assertRaises(ValueError):
                replace(context, chat_instruction=value)
