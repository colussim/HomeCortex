# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import asyncio
import base64
import io
import unittest
import wave
from unittest.mock import AsyncMock

from services.voice_preview import VoicePreviews
from tests.test_chat_stream import endpoint_fixture
from transport.thread_request import valid_preview


def recording(rate: int = 16000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "NONE"))
        audio.writeframes(bytes(8000))
    return out.getvalue()


class PreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_isolation_and_expiry(self):
        previews = VoicePreviews(1, 0.01)
        key = previews.key(1, "thread", b"one")
        transcribe = AsyncMock(return_value="hello")
        await previews.prepare(key, transcribe)
        for other in [
            (2, "thread", b"one"),
            (1, "other", b"one"),
            (1, "thread", b"two"),
        ]:
            foreign = previews.key(*other)
            await previews.prepare(foreign, transcribe)
            self.assertIsNone(await previews.take(foreign))
        await previews.prepare(key, transcribe)
        transcribe.assert_awaited_once()
        self.assertEqual(await previews.take(key), "hello")
        self.assertIsNone(await previews.take(key))
        await previews.prepare(key, transcribe)
        await asyncio.sleep(0.025)
        self.assertIsNone(await previews.take(key))

    async def test_pending_failure_and_cancel(self):
        previews = VoicePreviews()
        key = previews.key(1, "thread", b"one")
        for value in (None, "", "x" * 8001):
            await previews.prepare(key, AsyncMock(return_value=value))
            self.assertIsNone(await previews.take(key))
        with self.assertRaises(RuntimeError):
            await previews.prepare(key, AsyncMock(side_effect=RuntimeError))
        for cancel in (False, True):
            work = asyncio.create_task(
                previews.prepare(key, lambda: asyncio.sleep(0.02, "result"))
            )
            await asyncio.sleep(0)
            consumer = asyncio.create_task(previews.take(key))
            await asyncio.sleep(0)
            if cancel:
                work.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await work
                self.assertIsNone(await consumer)
            else:
                self.assertEqual(await consumer, "result")
                await work

    async def test_preview_cannot_execute(self):
        audio = recording()
        self.assertTrue(valid_preview(audio))
        for invalid in (audio[:-1], audio[:60], recording(8000), audio + bytes(960044)):
            self.assertFalse(valid_preview(invalid))
        async with endpoint_fixture() as (s, client):
            headers = {"X-Token": "synthetic_one"}
            final = "/chat/thread/voice"
            url = final + "/preview"
            body = {
                "conversation": "legacy",
                "history": [],
                "audio": base64.b64encode(audio).decode(),
            }
            self.assertEqual(
                (await client.post(url, json=body, headers=headers)).status_code, 403
            )
            s.SATELLITES_TABLE["synthetic_one"]["is_chat"] = True
            for bad in (
                {"history": [{"text": "a", "reply": "b"}]},
                {"audio": base64.b64encode(recording(8000)).decode()},
            ):
                self.assertEqual(
                    (
                        await client.post(url, json=body | bad, headers=headers)
                    ).status_code,
                    400,
                )
            s.stt.transcribe.assert_not_called()
            s.stt.transcribe.side_effect = RuntimeError("Unavailable")
            failed = await client.post(url, json=body, headers=headers)
            self.assertEqual(failed.status_code, 503)
            s.stt.transcribe.reset_mock(side_effect=True)
            s.stt.transcribe.return_value = "Quelle heure est-il ?"
            response = await client.post(url, json=body, headers=headers)
            self.assertEqual(response.status_code, 204)
            self.assertEqual(response.content, b"")
            s.ask_home_assistant.assert_not_called()
            s.llm.chat_stream.assert_not_called()
            s.stt.transcribe.assert_called_once()
            result = await client.post(final, json=body, headers=headers)
            self.assertEqual(result.json()["heard"], s.stt.transcribe.return_value)
            s.stt.transcribe.assert_called_once()
            await client.post(url, json=body, headers=headers)
            body["audio"] = base64.b64encode(audio[:-1] + b"x").decode()
            await client.post(final, json=body, headers=headers)
            self.assertEqual(s.stt.transcribe.call_count, 3)
