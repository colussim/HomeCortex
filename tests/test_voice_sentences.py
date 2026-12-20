# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT


import asyncio
import base64
import json
import unittest
from pathlib import Path

import yaml

from services.chat_stream import current_stream
from services.inference_profile import is_spoken_summary
from services.voice_preview import VoiceAdmission
from services.voice_sentences import VoiceSentences, direct_answer
from tests.test_chat_stream import endpoint_fixture
from transport.voice_response import VOICE_TYPE, _first_frame, voice_response


class SentenceTests(unittest.TestCase):
    def test_only_queued_continuations_share_a_segment(self):
        stream = VoiceSentences()
        stream.enabled = True
        answer = "Opening line. Another line. Last sentence."
        stream.emit({"type": "delta", "text": answer})
        stream.finish({"reply": answer}, answer)
        self.assertEqual(stream.next_audio(False), {"sentence": "Opening line."})
        self.assertEqual(
            stream.next_audio(True), {"sentence": "Another line. Last sentence."}
        )
        self.assertEqual(stream.next_audio(True), {"result": {"reply": answer}})

    def test_continuation_never_waits_for_another_sentence_or_splits_it(self):
        stream = VoiceSentences()
        stream.enabled = True
        text = "a" * 211 + "."
        stream.emit({"type": "delta", "text": text + " Next line. "})
        self.assertEqual(stream.next_audio(True), {"sentence": text})
        self.assertEqual(stream.next_audio(True), {"sentence": "Next line."})
        stream.finish({}, text + " Next line.")
        self.assertEqual(stream.next_audio(True), {"result": {}})

    def test_direct_requests_preserve_live_tools(self):
        for language, question, live in [
            (
                "fr",
                "Qui est Victor Hugo ?",
                [
                    "Qui est à la maison ?",
                    "Raconte les actualités",
                    "Recherche Victor Hugo",
                    "Explique la température",
                    "Raconte une histoire et allume le salon",
                ],
            ),
            (
                "en",
                "Tell me a story.",
                ["Tell me the weather", "Explain the price", "Check the lights"],
            ),
        ]:
            resource = yaml.safe_load(
                (
                    Path(__file__).parents[1] / "config/lang" / f"{language}.yaml"
                ).read_text()
            )
            self.assertTrue(direct_answer(question, resource, []))
            for message in live:
                self.assertFalse(direct_answer(message, resource, []))
            self.assertFalse(
                direct_answer(question, resource, ["Victor Hugo", "story"])
            )

    def test_boundaries_and_commit(self):
        stream = VoiceSentences()

        def feed(text):
            stream.emit({"type": "delta", "text": text})

        feed("Tool announcement. ")
        stream.enabled = True
        stream.personalized = True
        feed("Personalized. ")
        stream.personalized = False
        feed("Meet Dr. Smith at 3.")
        feed("14 metres! And another")
        self.assertEqual(
            stream.events.get_nowait(), {"sentence": "Meet Dr. Smith at 3.14 metres!"}
        )
        self.assertTrue(stream.events.empty())
        stream.finish({}, "Meet Dr. Smith at 3.14 metres! And another.")
        self.assertEqual(stream.events.get_nowait(), {"sentence": "And another."})
        self.assertEqual(stream.events.get_nowait(), {"result": {}})
        stream.finish({}, "Different answer")
        self.assertTrue(stream.events.get_nowait()["interrupted"])

    def test_links_and_bounds(self):
        for text in [
            "[Reference](https://example.org). Next.",
            "a" * 8001 + ". ",
            "Hi. ",
            "See example.",
        ]:
            stream = VoiceSentences()
            stream.enabled = True
            stream.emit({"type": "delta", "text": text})
            self.assertTrue(stream.events.empty())
        stream = VoiceSentences()
        stream.enabled = True
        stream.emit({"type": "delta", "text": "A sentence. " * 18})
        self.assertEqual(stream.events.qsize(), 12)
        stream.emit({"type": "delta", "text": "Extra sentence. "})
        self.assertEqual(stream.events.qsize(), 12)


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    def test_startup_policy_at_window_limit(self):
        for complete, delay, expected in [
            (False, 0.5, "flow"),
            (False, 0.501, "guarded"),
            (False, 0.651, None),
            (True, 0.8, "settling"),
            (True, 0.65, "ready"),
        ]:
            frame = json.loads(_first_frame(complete, delay) + b'YWI="}')
            self.assertEqual(frame.get("startup"), expected)

    async def test_final_direct_reply_uses_one_synthesis_and_one_hint(self):
        async def model():
            stream = current_stream()
            stream.direct = stream.enabled = True
            stream.emit({"type": "delta", "text": "A single answer."})
            return {"status": "success", "reply": "A single answer."}

        async def speak(text, emit):
            self.assertEqual(text, "A single answer.")
            emit(b"ab")
            emit(b"cd")

        response = voice_response(model, str, speak)
        frames = [json.loads(line) async for line in response.body_iterator]
        self.assertEqual(
            frames[:-1],
            [
                {"pcm": "YWI=", "startup": "ready"},
                {"pcm": "Y2Q="},
            ],
        )
        self.assertEqual(frames[-1]["result"]["status"], "success")
        self.assertGreaterEqual(frames[-1]["timing"]["synthesis_ms"], 0)

    def test_final_speech_requires_a_bounded_confirmed_direct_answer(self):
        for enabled, personal, status, spoken in [
            (False, False, "success", "Tool reply"),
            (True, True, "success", "Personal reply"),
            (True, False, "ignored", "No reply"),
            (True, False, "success", " "),
            (True, False, "success", "a" * 8001),
        ]:
            stream = VoiceSentences()
            stream.direct = True
            stream.enabled = enabled
            stream.personalized = personal
            result = {"status": status}
            stream.finish(result, spoken)
            self.assertEqual(stream.events.get_nowait(), {"result": result})

    async def test_audio_arrives_while_model_is_paused(self):
        admission = VoiceAdmission()
        release = asyncio.Event()
        calls = []

        async def model():
            stream = current_stream()
            stream.enabled = True
            stream.emit({"type": "delta", "text": "First sentence. Second"})
            await release.wait()
            return {"reply": "First sentence. Second sentence."}

        async def speak(text, emit):
            calls.append(text)
            self.assertEqual(admission.starting, len(calls) == 1)
            emit(b"ab")

        response = voice_response(model, str, speak, admission)
        events = response.body_iterator
        frame = json.loads(await asyncio.wait_for(anext(events), 2))
        self.assertEqual(frame["pcm"], "YWI=")
        self.assertFalse(admission.starting)
        self.assertNotEqual(frame.get("startup"), "ready")
        self.assertEqual(calls, ["First sentence."])
        release.set()
        rest = [json.loads(line) async for line in events]
        self.assertEqual(calls, ["First sentence.", "Second sentence."])
        self.assertEqual(rest[-1]["result"]["reply"], " ".join(calls))

    async def test_cancel_during_generation(self):
        stopped = asyncio.Event()

        async def model():
            stream = current_stream()
            stream.enabled = True
            stream.emit({"type": "delta", "text": "First sentence. Next"})
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        async def speak(text, emit):
            emit(b"ab")

        events = voice_response(model, str, speak).body_iterator
        await anext(events)
        await events.aclose()
        self.assertTrue(stopped.is_set())

    async def test_failure_marks_result_without_replaying(self):
        admission = VoiceAdmission()

        async def model():
            stream = current_stream()
            stream.enabled = True
            stream.emit({"type": "delta", "text": "First sentence. Next"})
            return {"reply": "First sentence. Next."}

        async def speak(text, emit):
            raise OSError("Unavailable")

        with self.assertLogs(level="WARNING"):
            events = [
                json.loads(x)
                async for x in voice_response(
                    model, str, speak, admission
                ).body_iterator
            ]
        self.assertFalse(admission.starting)
        self.assertEqual(
            events,
            [{"result": {"reply": "First sentence. Next."}, "interrupted": True}],
        )

    async def test_real_route_and_tool_guard(self):
        async with endpoint_fixture() as (s, client):
            s.SATELLITES_TABLE["synthetic_one"]["is_chat"] = True
            s.tts_backend.backend_name.return_value = "voxtral"
            s.tts_backend.stream_pcm.side_effect = lambda text, emit: emit(b"ab")
            s.KIRA_TOOLS = [{"function": {"name": "web_search"}}]

            def model(messages, tools, stream):
                self.assertTrue(is_spoken_summary())
                self.assertEqual(stream.direct, early)
                stream.emit({"type": "delta", "text": "Première phrase. Une"})
                return {"content": "Première phrase. Une autre.", "raw": {}}

            s.llm.chat_stream.side_effect = model
            audio = base64.b64encode(b"RIFF1234WAVE" + bytes(8000)).decode()
            for query, early in [
                ("Raconte une histoire.", True),
                ("Cherche des sources en ligne.", False),
            ]:
                s.stt.transcribe.return_value = query
                result = await client.post(
                    "/chat/thread/voice",
                    json={"audio": audio, "conversation": "legacy", "history": []},
                    headers={"Accept": VOICE_TYPE, "X-Token": "synthetic_one"},
                )
                self.assertEqual(result.headers["content-type"], VOICE_TYPE)
                rows = [json.loads(line) for line in result.text.splitlines()]
                self.assertEqual(len(rows), 3 if early else 1)
                self.assertEqual(rows[-1]["result"]["heard"], query)
                if early:
                    self.assertGreater(
                        s.VOICE_ADMISSION.prepare_after,
                        asyncio.get_running_loop().time() + 85,
                    )
                self.assertEqual(
                    s.llm.chat_stream.call_args.args[1], None if early else s.KIRA_TOOLS
                )
            self.assertEqual(s.stt.transcribe.call_count, 2)
            self.assertFalse(is_spoken_summary())
            s.ask_home_assistant.assert_not_called()
