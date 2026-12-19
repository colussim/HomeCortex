# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import asyncio
import threading
import unittest
from unittest.mock import Mock, patch

from backends import voxtral
from tests.test_chat_stream import endpoint_fixture
from tests.test_tts_transport import load_tts


class VoiceResidencyTests(unittest.TestCase):
    def test_warmup_bypasses_cache_and_recovers_a_lost_worker(self):
        tts = load_tts(overrides={"voxtral_enabled": True, "elevenlabs_enabled": False})
        self.addCleanup(tts.close_voice)
        first, second = Mock(), Mock()
        first.poll.return_value = second.poll.return_value = None
        samples = [b"ab" * 6500, b"\0"]
        with (
            patch.object(tts, "_get_cache") as cache,
            patch.object(
                voxtral.subprocess, "Popen", side_effect=[first, second]
            ) as start,
            patch.object(voxtral, "_send") as send,
            patch.object(voxtral, "_receive", side_effect=samples * 2),
        ):
            self.assertTrue(tts.warmup())
            self.assertFalse(tts.warmup())
            start.assert_called_once()
            self.assertEqual(send.call_count, 1)
            self.assertTrue(send.call_args.args[1].startswith(b"\xffday\0"))
            first.poll.return_value = 1
            self.assertTrue(tts.warmup())
            first.wait.assert_called_once()
            self.assertEqual(start.call_count, 2)
            tts.close_voice()
            second.wait.assert_called_once()
            cache.assert_not_called()

    def test_failed_probe_does_not_poison_a_real_request(self):
        backend = voxtral.VoxtralBackend()
        self.addCleanup(backend.close)
        pcm = b"cd" * 6500
        with (
            patch.object(voxtral.subprocess, "Popen") as start,
            patch.object(voxtral, "_send"),
            patch.object(voxtral, "_receive", side_effect=[EOFError(), pcm, b"\0"]),
        ):
            with self.assertRaises(EOFError):
                backend.ensure_ready()
            blocks = []
            backend.stream("Test", "evening", blocks.append)
            self.assertEqual(blocks, [pcm])
            self.assertEqual(start.call_count, 2)

    def test_other_providers_keep_existing_warmup(self):
        tts = load_tts()
        with patch.object(tts, "_load_backend") as load:
            self.assertTrue(tts.warmup())
            load.return_value.ensure_ready.assert_not_called()
            tts.TTS_BACKEND = "none"
            self.assertFalse(tts.warmup())
            load.assert_called_once()
            tts.close_voice()


class VoiceLifespanTests(unittest.IsolatedAsyncioTestCase):
    async def test_probe_before_startup_and_shutdown_on_same_worker(self):
        async with endpoint_fixture() as (server, _):
            backend = server.tts_backend
            backend.backend_name.return_value = "voxtral"
            threads = []

            def record():
                threads.append(threading.get_ident())
                return True

            backend.warmup.side_effect = backend.close_voice.side_effect = record
            async with server._lifespan(server.app):
                self.assertEqual(len(threads), 1)
                self.assertNotEqual(threads[0], threading.get_ident())
                self.assertEqual(
                    threads[0], server.TTS_WORKER.call(threading.get_ident)
                )
            self.assertEqual(threads, [threads[0]] * 2)

    async def test_service_survives_failed_probe_and_monitor_recovers(self):
        async with endpoint_fixture() as (server, _):
            backend = server.tts_backend
            backend.backend_name.return_value = "voxtral"
            backend.warmup.side_effect = [OSError(), EOFError(), True, False]
            delays = []
            checked = asyncio.Event()

            async def pause(delay):
                delays.append(delay)
                if len(delays) == 4:
                    checked.set()
                    await asyncio.Event().wait()

            with (
                patch.object(server, "asyncio", Mock(wraps=asyncio, sleep=pause)),
                self.assertLogs("uvicorn.error", "WARNING") as logs,
            ):
                server.asyncio.TaskGroup = asyncio.TaskGroup
                async with server._lifespan(server.app):
                    await asyncio.wait_for(checked.wait(), timeout=2)
            self.assertEqual(delays, [20, 40, 10, 10])
            self.assertEqual(len(logs.output), 2)
            backend.close_voice.assert_called_once()

    async def test_other_providers_never_start_a_monitor(self):
        async with endpoint_fixture() as (server, _):
            server.tts_backend.backend_name.return_value = "piper"
            async with server._lifespan(server.app):
                server.tts_backend.warmup.assert_not_called()
            server.tts_backend.close_voice.assert_not_called()
