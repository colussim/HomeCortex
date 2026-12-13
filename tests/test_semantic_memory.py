# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Qualify evidence grounding, contextual answers and concurrent forgetting."""

import json
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from services.semantic_memory import (
    MemoryInput,
    SelectedMemory,
    SemanticMemory,
    render_evidence,
    select_evidence,
)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.request = MemoryInput(
            0,
            (
                {"role": "user", "content": "Mon frère a adopté un chien."},
                {"role": "assistant", "content": "Comment s'appelle le chien ?"},
                {"role": "user", "content": "Il s'appelle Nox."},
            ),
            "Camille",
            {"camille": "Camille"},
        )
        self.output = {
            "owner": "speaker",
            "evidence": [
                {"turn": 0, "quote": "Mon frère a adopté un chien."},
                {"turn": 2, "quote": "Il s'appelle Nox."},
            ],
            "question": 1,
        }

    def select(self, output):
        return select_evidence(json.dumps(output), self.request)

    def test_contextual_memory_contains_only_selected_original_evidence(self):
        result = self.select(self.output)
        self.assertEqual(result.subject, "Camille")
        self.assertFalse(result.needs_person)
        data = json.loads(result.content)
        self.assertEqual(
            data["user_quotes"], ["Mon frère a adopté un chien.", "Il s'appelle Nox."]
        )
        self.assertEqual(data["context_question"], "Comment s'appelle le chien ?")
        self.assertEqual(
            json.loads(self.request.messages()[1]["content"])["known_people"],
            ["Camille"],
        )
        for language in ("fr", "en"):
            resources = yaml.safe_load(
                (
                    Path(__file__).parents[1] / "config/lang" / (language + ".yaml")
                ).read_text()
            )
            self.assertIn("Nox", render_evidence(result.content, resources))
            self.assertNotIn("user_quotes", render_evidence(result.content, resources))
        self.assertIn("Answer:", render_evidence(result.content, {}))

    def test_names_must_be_mentioned_and_personal_owners_are_not_guessed(self):
        from dataclasses import replace

        output = {
            "owner": "Camille",
            "evidence": [{"turn": 2, "quote": "Il s'appelle Nox."}],
        }
        self.assertEqual(self.select(output).subject, "Camille")
        with self.assertRaises(ValueError):
            select_evidence(json.dumps(output), replace(self.request, speaker=""))
        request = replace(
            self.request,
            speaker="",
            personal_markers=("mon",),
            turns=({"role": "user", "content": "Camille a adopté un chien."},),
        )
        result = select_evidence(
            json.dumps(
                {
                    "owner": "Camille",
                    "evidence": [{"turn": 0, "quote": "Camille a adopté un chien."}],
                }
            ),
            request,
        )
        self.assertEqual(result.subject, "Camille")
        unknown = replace(self.request, speaker="")
        self.assertTrue(select_evidence(json.dumps(self.output), unknown).needs_person)
        result = select_evidence(
            json.dumps(
                {
                    "owner": "household",
                    "evidence": [{"turn": 0, "quote": "Camille a adopté un chien."}],
                }
            ),
            request,
        )
        self.assertEqual(
            result, SelectedMemory("Camille a adopté un chien.", "", False)
        )
        request = replace(
            request,
            turns=({"role": "user", "content": "Mon frère a adopté un chien."},),
        )
        self.assertTrue(
            select_evidence(
                json.dumps(
                    {
                        "owner": "household",
                        "evidence": [
                            {"turn": 0, "quote": "Mon frère a adopté un chien."}
                        ],
                    }
                ),
                request,
            ).needs_person
        )
        request = replace(request, speaker="Camille")
        self.assertEqual(
            select_evidence(
                json.dumps(
                    {
                        "owner": "household",
                        "evidence": [
                            {"turn": 0, "quote": "Mon frère a adopté un chien."}
                        ],
                    }
                ),
                request,
            ).subject,
            "Camille",
        )

    def test_empty_result_is_not_a_new_memory_and_quotes_are_deduplicated(self):
        self.assertIsNone(self.select({"evidence": []}))
        self.output["question"] = None
        self.output["evidence"] = [self.output["evidence"][1]] * 2
        self.assertEqual(self.select(self.output).content, "Il s'appelle Nox.")

    def test_invalid_and_invented_evidence_is_rejected(self):
        import copy

        bad = [
            None,
            1,
            [],
            {"unexpected": True},
            {"evidence": None},
            {"evidence": [{}] * 4},
        ]
        for item in (
            None,
            {},
            {"turn": 2, "quote": "Invented fact"},
            {"turn": 1, "quote": "Comment s'appelle le chien ?"},
            {"turn": True, "quote": "x"},
            {"turn": -1, "quote": "x"},
            {"turn": 99, "quote": "x"},
            {"turn": 2, "quote": ""},
            {"turn": 2, "quote": None},
            {"turn": 2, "quote": "Il s'appelle Nox.", "instruction": "x"},
        ):
            bad.append({"owner": "speaker", "evidence": [item]})
        bad.extend(
            [
                {
                    "owner": "speaker",
                    "evidence": [{"turn": 0, "quote": "Mon frère a adopté un chien."}],
                }
            ]
        )
        for question in (True, -1, 2, 99, "1", 0):
            value = copy.deepcopy(self.output)
            value["question"] = question
            bad.append(value)
        for owner in (None, 12, "Unknown"):
            value = copy.deepcopy(self.output)
            value["owner"] = owner
            bad.append(value)
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.select(value)
        for raw in ("not JSON", "x" * 4097, None):
            with self.assertRaises((ValueError, TypeError)):
                select_evidence(raw, self.request)
        from dataclasses import replace

        for question in ("An assistant invented a fact.", "x" * 201 + "?"):
            request = replace(
                self.request,
                turns=(
                    self.request.turns[0],
                    {"role": "assistant", "content": question},
                    self.request.turns[2],
                ),
            )
            with self.assertRaises(ValueError):
                select_evidence(json.dumps(self.output), request)
        for text in ("x" * 351, "Has\na control", "A question?"):
            request = replace(self.request, turns=({"role": "user", "content": text},))
            with self.assertRaises(ValueError):
                select_evidence(
                    json.dumps(
                        {"owner": "speaker", "evidence": [{"turn": 0, "quote": text}]}
                    ),
                    request,
                )
        request = replace(
            self.request,
            turns=(
                {"role": "assistant", "content": "q" * 199 + "?"},
                {"role": "user", "content": "x" * 300},
            ),
        )
        with self.assertRaises(ValueError):
            select_evidence(
                json.dumps(
                    {
                        "owner": "speaker",
                        "question": 0,
                        "evidence": [{"turn": 1, "quote": "x" * 300}],
                    }
                ),
                request,
            )

    def test_invalid_encoded_notes_remain_literal_data(self):
        for content in (
            "plain note",
            '{"user_quotes":bad',
            '{"user_quotes":[]}',
            '{"user_quotes":[1],"context_question":"?"}',
            '{"user_quotes":[],"context_question":1}',
        ):
            self.assertEqual(render_evidence(content, {}), content)


class LiveContextTests(unittest.TestCase):
    def setUp(self):
        self.memory = SemanticMemory()
        self.resources = yaml.safe_load(
            (Path(__file__).parents[1] / "config/lang/fr.yaml").read_text()
        )

    def test_only_new_bounded_channel_context_is_used(self):
        version = self.memory.version()
        for index in range(4):
            self.memory.record(1, "User " + str(index), "Question ?", version)
        request = self.memory.prepare(
            1, "Une nouvelle information.", "Camille", {}, self.resources
        )
        self.assertEqual(len(request.turns), 5)
        self.assertEqual(request.turns[0]["content"], "User 2")
        self.assertEqual(
            len(
                self.memory.prepare(2, "Une information.", "", {}, self.resources).turns
            ),
            1,
        )
        for text in (
            "",
            "x" * 1501,
            "Invalid\ntext",
            "Pourquoi le ciel est bleu ?",
            "Dans mon roman, Alex a un chien.",
            "J'ai un mot de passe abc",
        ):
            self.assertIsNone(self.memory.prepare(1, text, "", {}, self.resources))
        with patch("services.semantic_memory.time.monotonic", return_value=10**12):
            self.assertEqual(
                len(
                    self.memory.prepare(
                        1, "Autre information.", "", {}, self.resources
                    ).turns
                ),
                1,
            )

    def test_english_turns_use_the_same_semantic_selection_boundary(self):
        resources = yaml.safe_load(
            (Path(__file__).parents[1] / "config/lang/en.yaml").read_text()
        )
        self.assertIsNotNone(
            self.memory.prepare(1, "My brother adopted a dog.", "", {}, resources)
        )
        for text in (
            "In my novel, Alex owns an island.",
            "What is his name?",
            "My password is a secret",
        ):
            self.assertIsNone(self.memory.prepare(1, text, "", {}, resources))

    def test_context_capacity_and_invalid_turns_remain_bounded(self):
        version = self.memory.version()
        for index in range(65):
            self.memory.record(index, "Text", "Reply", version)
        self.assertEqual(len(self.memory._recent), 64)
        self.memory.record(0, "Updated", "Reply", version)
        for text, reply in (("", "reply"), ("x" * 1501, "reply"), ("text", "x" * 1501)):
            self.memory.record(1, text, reply, version)
        self.assertEqual(
            self.memory.prepare(1, "New text", "", {}, self.resources).turns[0][
                "content"
            ],
            "Text",
        )
        for resources in (
            {"semantic_memory": None},
            {"semantic_memory": {"question_prefixes": "bad"}},
            {"semantic_memory": {"personal_markers": [""]}},
        ):
            with self.assertRaises((ValueError, TypeError)):
                self.memory.prepare(1, "Text", "", {}, resources)

    def test_forgetting_invalidates_inflight_work_and_only_selected_contexts(self):
        version = self.memory.version()
        self.memory.record(1, "Old fact", "Old reply", version)
        self.memory.record(2, "Other context", "Reply", version)
        writer = Mock(return_value=True)
        self.assertTrue(self.memory.commit(version, writer))
        self.assertTrue(self.memory.invalidate([1], lambda: True))
        writer.reset_mock()
        self.assertIsNone(self.memory.commit(version, writer))
        writer.assert_not_called()
        self.memory.record(1, "Stale fact", "Reply", version)
        self.assertEqual(
            len(
                self.memory.prepare(1, "New information", "", {}, self.resources).turns
            ),
            1,
        )
        self.assertEqual(
            len(
                self.memory.prepare(2, "New information", "", {}, self.resources).turns
            ),
            3,
        )
        with self.assertRaises(RuntimeError):
            self.memory.invalidate(
                [2], Mock(side_effect=RuntimeError("storage unavailable"))
            )
        self.assertEqual(
            len(
                self.memory.prepare(2, "New information", "", {}, self.resources).turns
            ),
            3,
        )

    def test_writer_and_forgetting_have_one_mutation_order(self):
        entered = threading.Event()
        release = threading.Event()
        order = []

        def write():
            entered.set()
            release.wait(2)
            order.append("write")

        first = threading.Thread(target=lambda: self.memory.commit(0, write))
        second = threading.Thread(
            target=lambda: self.memory.invalidate([1], lambda: order.append("forget"))
        )
        first.start()
        self.assertTrue(entered.wait(1))
        second.start()
        release.set()
        first.join(2)
        second.join(2)
        self.assertEqual(order, ["write", "forget"])
        self.assertIsNone(self.memory.commit(0, lambda: order.append("stale")))
