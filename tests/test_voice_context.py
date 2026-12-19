# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import copy
import json
import tempfile
import unittest
from pathlib import Path

import yaml

from services.chat_stream import streaming_chat
from services.voice_context import VoiceFocus, general_topic
from services.voice_sentences import VoiceSentences
from tests.test_chat_stream import endpoint_fixture
from tests.test_memory_persistence import load_memory


def resources(language="fr"):
    path = Path(__file__).parents[1] / "config/lang" / (language + ".yaml")
    return yaml.safe_load(path.read_text())


def transcript():
    result = []
    for i in range(10):
        result.extend(
            [
                {"role": "user", "content": f"Stage {i}"},
                {
                    "role": "assistant",
                    "content": "Hills and fields. " * 34 + f"Canoe at stage {i}.",
                },
            ]
        )
    return result


class VoiceContextTests(unittest.TestCase):
    def test_general_topics_exclude_ambiguous_requests(self):
        rules = resources("en")
        markers = rules["semantic_memory"]["personal_markers"]
        for question, expected in [
            ("Tell me a story about a fox", True),
            ("Explain gravity!", True),
            ("Tell me about me", False),
            ("Tell me why I like storms", False),
            ("Tell me about Sam", False),
            ("Describe my trip", False),
            ("Describe exactly what happened", False),
            ("Tell me a story. Sam likes cats.", False),
            ("Continue", False),
            ("Describe " + "snow " * 50, False),
            ("An assertion", False),
        ]:
            with self.subTest(question=question):
                self.assertEqual(
                    general_topic(question, rules, ["Sam"], markers), expected
                )

    def test_selection_keeps_original_notes_scope_and_latest_changes(self):
        with tempfile.TemporaryDirectory() as d:
            store = load_memory(Path(d) / "memory.db")
            store.init()
            try:
                store.save_fact("Canoe information", source="user")
                store.save_fact("Canoe inference", source="auto")
                store.save_explicit_note(1, "Canoë bleu")
                store.save_explicit_note(2, "Canoë rouge")
                for i in range(8):
                    store.save_explicit_note(1, f"Unrelated colour {i}")
                before = store.list_explicit_notes(1)
                selection = VoiceFocus(
                    "Quelle est la couleur de mon canoe ?", [], resources()
                )
                current = store.build_memory_context(1, focus=selection)
                self.assertIn("Canoë bleu", current)
                self.assertIn("Canoe information", current)
                self.assertIn("recorded_at", current)
                for excluded in ("Unrelated", "rouge", "inference"):
                    self.assertNotIn(excluded, current)
                self.assertEqual(before, store.list_explicit_notes(1))
                store.close()
                store.init()
                self.assertEqual(before, store.list_explicit_notes(1))
                self.assertEqual(
                    current, store.build_memory_context(1, focus=selection)
                )
                self.assertNotIn("bleu", store.build_memory_context(2, focus=selection))
            finally:
                store.close()

    def test_topic_ranking_and_followup_are_request_scoped(self):
        data = resources("en")
        items = [f"Blue {i}" for i in range(8)] + ["Blue canoe"]
        selected = VoiceFocus("Describe a blue canoe", [], data).facts(items)
        self.assertEqual(selected, items[:5] + items[-1:])
        self.assertEqual(VoiceFocus("Explain gravity", [], data).facts(items), [])
        self.assertEqual(VoiceFocus("Who am I?", [], data).facts(items), items[:3])
        self.assertEqual(
            VoiceFocus("Continue", transcript(), data).facts(items), ["Blue canoe"]
        )
        self.assertEqual(VoiceFocus("Continue", [], data).facts(items), [])

    def test_extracts_evidence_in_original_roles_and_leaves_transcript_intact(self):
        rows = transcript()
        original = copy.deepcopy(rows)
        focus = VoiceFocus("Describe the canoe", rows, resources("en"))
        short = focus.history(rows)
        self.assertEqual(short[-4:], rows[-4:])
        self.assertEqual([m["role"] for m in rows], [m["role"] for m in short])
        for i in range(8):
            self.assertIn(f"Canoe at stage {i}.", short[2 * i + 1]["content"])
            self.assertLess(len(short[2 * i + 1]["content"]), 200)
        self.assertEqual(rows, original)
        self.assertEqual(focus.history(rows[:2]), rows[:2])
        self.assertEqual(
            VoiceFocus("Quote exactly", rows, resources("en")).history(rows), rows
        )

    def test_bounds_continuous_text(self):
        rows = transcript()
        for row in rows[-3:]:
            row["content"] = "road " * 1600
        rows[-2]["content"] += " canoe"
        rows[-1]["content"] = " " * 2000
        result = VoiceFocus("Canoe", [], resources("en")).history(rows)
        self.assertIn("canoe", result[-2]["content"])
        self.assertLessEqual(len(result[-3]["content"]), 1204)
        self.assertEqual(result[-1]["content"], "…")


class VoiceRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_general_spoken_requests_skip_semantic_inference(self):
        async with endpoint_fixture() as (server, _):
            server.KIRA._d.setdefault("memory", {})["natural"] = {
                "enabled": True,
                "semantic": True,
                "shared_channels": [-1001, -1002],
            }
            server.PERSONAS._d["family"] = {"names": ["camille"]}
            satellite = {"id": -1001, "room": "Test"}
            extract = server.llm.extract_memory
            extract.return_value = {"content": json.dumps({"evidence": []})}
            with streaming_chat(VoiceSentences()):
                for query in [
                    "Explique-moi les arcs-en-ciel.",
                    "Raconte-moi une histoire de renard.",
                ]:
                    self.assertIsNone(server._natural_memory_response(query, satellite))
                extract.assert_not_called()
                for query in [
                    "Explique pourquoi j'aime les chats.",
                    "Raconte une aventure de Camille.",
                    "Explique mon choix.",
                    "Raconte une histoire. Je joue du piano.",
                ]:
                    extract.reset_mock()
                    server._natural_memory_response(query, satellite)
                    extract.assert_called_once()
                extract.reset_mock()
                server._natural_memory_response(
                    "Explique la gravité", dict(satellite, speaker="Sam")
                )
                extract.assert_called_once()
            extract.reset_mock()
            server._natural_memory_response("Explique la gravité", satellite)
            extract.assert_called_once()

    async def test_shared_prefix_excludes_volatile_context_and_never_reuses_notes(self):
        async with endpoint_fixture() as (server, _):
            history = transcript()[:2]

            def prompt(room, date, facts="", speaker=""):
                return server.CONVERSATION_CONTEXT.messages(
                    user_text="Explain more",
                    satellite={"room": room, "speaker": speaker},
                    history=history,
                    memory_context=facts,
                    date=date,
                    spoken=True,
                    direct_instruction="Speak naturally.",
                )

            first = prompt("Hall", "Morning")
            second = prompt("Office", "Evening")
            self.assertEqual(first[:-2], second[:-2])
            self.assertEqual(second[1:-2], history)
            self.assertEqual(
                json.loads(second[-2]["content"]),
                {"room": "Office", "location": "Office", "date": "Evening"},
            )
            self.assertEqual(second[-1], {"role": "user", "content": "Explain more"})
            self.assertIn("Do not recover removed memories", first[0]["content"])
            self.assertIn(
                "Fresh note", prompt("Hall", "Morning", "Fresh note")[1]["content"]
            )
            self.assertIn(
                "SPEAKER", prompt("Hall", "Morning", speaker="Sam")[1]["content"]
            )
            self.assertEqual(first, prompt("Hall", "Morning"))

    async def test_specialization_keeps_memory_rules_and_protects_identity(self):
        async with endpoint_fixture() as (server, _):
            rows = transcript()
            reduced, focus, instruction = server._voice_prompt(
                "Raconte-moi une histoire", rows, True
            )
            self.assertIsNotNone(focus)
            self.assertNotEqual(reduced, rows)
            self.assertTrue(instruction)
            messages = server.CONVERSATION_CONTEXT.messages(
                user_text="Sample",
                satellite={"room": "Test"},
                history=reduced,
                memory_context="Private example",
                date="Today",
                spoken=True,
                direct_instruction=instruction,
            )
            self.assertTrue(messages[0]["content"].startswith(instruction))
            self.assertIn("Do not recover removed memories", messages[0]["content"])
            self.assertNotIn("Private example", messages[0]["content"])
            self.assertEqual(
                json.loads(messages[1]["content"].split("\n", 1)[1])["MEMORY"],
                "Private example",
            )
            for query, direct in [
                ("Qui suis-je ?", True),
                ("Describe", False),
                ("Raconte exactement", True),
            ]:
                _, _, prefix = server._voice_prompt(query, rows, direct)
                self.assertFalse(prefix)
