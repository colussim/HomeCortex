# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Exercise context fidelity, durable isolation and bounded answer replay."""

import hashlib
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from services.answer_reuse import AnswerReuse
from services.config_loader import KiraConfig
from tests.test_memory_persistence import load_memory


def resources(language="fr"):
    return yaml.safe_load(
        (Path(__file__).parents[1] / "config/lang" / (language + ".yaml")).read_text()
    )


class AnswerReuseTests(unittest.TestCase):
    def setUp(self):
        self.store = Mock()
        self.reuse = AnswerReuse(self.store, resources())

    def test_standalone_questions_and_conservative_rejections_in_both_languages(self):
        for language, question, invalid in (
            (
                "fr",
                "Pourquoi le ciel est bleu ?",
                [
                    "Pourquoi ma lampe est éteinte",
                    "Pourquoi ça",
                    "Pourquoi le prix augmente",
                    "Explique encore",
                    "Explique le ciel, vérifie sur internet",
                    "Allume la lampe",
                ],
            ),
            (
                "en",
                "Why is the sky blue?",
                [
                    "Why is my lamp off",
                    "Why is this blue",
                    "What is the current price",
                    "Explain again",
                    "Explain the sky, check on the internet",
                    "Turn on the lamp",
                ],
            ),
        ):
            reuse = AnswerReuse(self.store, resources(language))
            self.assertTrue(reuse.eligible(question, []))
            for value in [*invalid, "", question + "x" * 240]:
                self.assertFalse(reuse.eligible(value, []), value)
            self.assertFalse(
                reuse.eligible(question, ["ciel" if language == "fr" else "sky"])
            )
            self.assertFalse(reuse.eligible(question + " allume la lampe", ["allume"]))
        self.assertFalse(
            AnswerReuse(self.store, {}).eligible("Why is the sky blue?", [])
        )
        for value in (
            None,
            [],
            {"question_prefixes": "why"},
            {"excluded_words": [1]},
            {"unusable_replies": [""]},
        ):
            with self.assertRaises((ValueError, TypeError)):
                AnswerReuse(self.store, {"response_reuse": value})

    def test_question_normalization_and_semantic_context_are_bound_to_the_key(self):
        question = "Pourquoi le ciel est bleu ?"
        context = {"speaker": "synthetic", "language": "fr"}
        key = self.reuse.key(question, context)
        self.assertEqual(len(key), 64)
        self.assertEqual(key, self.reuse.key("POURQUOI LE CIEL EST BLEU!", context))
        for value in (
            {"speaker": "other"},
            {"room": "other"},
            {"memory": "changed"},
            {"language": "en"},
            {"text_chat": True},
        ):
            self.assertNotEqual(key, self.reuse.key(question, context | value))
        self.store.advance_reusable_answer.side_effect = sqlite3.OperationalError(
            "private detail"
        )
        with self.assertLogs("services.answer_reuse", level="WARNING") as logs:
            self.reuse.confirm_reuse(1, key)
        self.assertNotIn("private detail", str(logs.output))

    def test_answers_exclude_empty_oversized_uncertain_and_clarifying_responses(self):
        for language, failures in (
            ("fr", ["Je ne sais pas.", "Que veux-tu dire ?"]),
            ("en", ["I don't know.", "Which one?"]),
        ):
            reuse = AnswerReuse(self.store, resources(language))
            for value in [*failures, "", " ", "x" * 2001]:
                self.assertFalse(reuse.acceptable(value))
                reuse.remember(1, "a" * 64, value)
            reuse.remember(1, "a" * 64, "Synthetic complete explanation.")
        self.assertEqual(self.store.save_reusable_answer.call_count, 2)

    def test_expiry_storage_failures_and_untrusted_store_values_are_bounded(self):
        self.store.get_reusable_answer.return_value = "Synthetic complete explanation."
        self.assertEqual(
            self.reuse.lookup(1, "a" * 64), "Synthetic complete explanation."
        )
        for value in (None, Mock(), "Je ne sais pas."):
            self.store.get_reusable_answer.return_value = value
            self.assertIsNone(self.reuse.lookup(1, "a" * 64))
        self.store.get_reusable_answer.side_effect = sqlite3.OperationalError(
            "synthetic private text"
        )
        self.store.save_reusable_answer.side_effect = sqlite3.OperationalError(
            "synthetic private text"
        )
        with self.assertLogs("services.answer_reuse", level="WARNING") as logs:
            self.assertIsNone(self.reuse.lookup(1, "a" * 64))
            self.reuse.remember(1, "a" * 64, "Synthetic valid explanation.")
        self.assertNotIn("synthetic private text", str(logs.output))
        self.store.save_reusable_answer.side_effect = None
        with patch("services.answer_reuse.time.time", return_value=100):
            self.reuse.remember(1, "a" * 64, "Synthetic valid explanation.")
        self.assertEqual(self.store.save_reusable_answer.call_args.args[-1], 86500)

    def test_conversation_configuration_rejects_invalid_values(self):
        self.assertTrue(KiraConfig({}).response_reuse_enabled)
        self.assertEqual(KiraConfig({}).voice_progress_delay_seconds, 2.5)
        self.assertFalse(
            KiraConfig(
                {"conversation": {"response_reuse_enabled": False}}
            ).response_reuse_enabled
        )
        for value in (1, "true", None):
            with self.assertRaises(ValueError):
                _ = KiraConfig(
                    {"conversation": {"response_reuse_enabled": value}}
                ).response_reuse_enabled
        for value in (-1, 11, float("nan"), float("inf"), True, None, "2"):
            with self.assertRaises(ValueError):
                _ = KiraConfig(
                    {"conversation": {"progress_delay_seconds": value}}
                ).voice_progress_delay_seconds
        for value in (0, 10, 0.25):
            self.assertEqual(
                KiraConfig(
                    {"conversation": {"progress_delay_seconds": value}}
                ).voice_progress_delay_seconds,
                value,
            )


class DurableAnswerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.memory = load_memory(Path(temporary.name) / "memory.db")
        self.memory.init()
        self.addCleanup(self.memory.close)
        self.now = time.time()

    def key(self, value):
        return hashlib.sha256(str(value).encode()).hexdigest()

    def test_restart_expiry_identity_and_clear_history(self):
        key = self.key(1)
        answer = "Opaque '); DROP TABLE facts; -- data"
        self.memory.save_reusable_answer(1, key, answer, self.now + 86400)
        self.memory.save_reusable_answer(2, key, "Separate identity", self.now + 86400)
        self.memory.close()
        self.memory.init()
        self.assertEqual(self.memory.get_reusable_answer(1, key, self.now), answer)
        self.assertIsNone(self.memory.get_reusable_answer(3, key, self.now))
        self.assertIsNone(self.memory.get_reusable_answer(1, key, self.now + 86401))
        self.assertEqual(self.memory.get_facts(), [])
        self.memory.clear_history(1)
        self.assertIsNone(self.memory.get_reusable_answer(1, key, self.now))
        self.assertEqual(
            self.memory.get_reusable_answer(2, key, self.now), "Separate identity"
        )

    def test_full_history_rollover_and_intervening_turns_preserve_continuity(self):
        key = self.key("question")
        for index in range(5):
            self.memory.save_exchange(1, str(index), "Earlier answer")
        self.memory.save_exchange(1, "Knowledge question", "Knowledge answer")
        self.memory.save_reusable_answer(1, key, "Knowledge answer", self.now + 86400)
        for _ in range(5):
            self.assertEqual(
                self.memory.get_reusable_answer(1, key, self.now), "Knowledge answer"
            )
            self.memory.save_exchange(1, "Knowledge question", "Knowledge answer")
            self.memory.advance_reusable_answer(1, key)
        self.memory.close()
        self.memory.init()
        self.assertEqual(
            self.memory.get_reusable_answer(1, key, self.now), "Knowledge answer"
        )
        self.memory.save_exchange(1, "Correction", "Updated answer")
        self.assertIsNone(self.memory.get_reusable_answer(1, key, self.now))
        self.memory.advance_reusable_answer(1, self.key("missing"))
        self.assertEqual(
            self.memory.get_reusable_answer(1, key, self.now + 86401), None
        )

    def test_usage_counters_do_not_change_factual_memory(self):
        self.memory.save_explicit_note(1, "Synthetic preference")
        with patch.object(
            self.memory, "build_adaptive_context", return_value="Usage count 10"
        ):
            first = self.memory.build_factual_memory_context(1)
            self.assertIn("Usage count 10", self.memory.build_memory_context(1))
        with patch.object(
            self.memory, "build_adaptive_context", return_value="Usage count 11"
        ):
            self.assertEqual(
                first, self.memory.build_factual_memory_context(1)
            )
        self.memory.replace_explicit_note(1, "Changed preference")
        self.assertNotEqual(
            first, self.memory.build_factual_memory_context(1)
        )

    def test_capacity_expiry_cleanup_and_replacement(self):
        for index in range(35):
            self.memory.save_reusable_answer(
                1, self.key(index), str(index), self.now + 86400
            )
        self.assertEqual(
            self.memory._conn.execute(
                "SELECT count(*) FROM reusable_answers"
            ).fetchone()[0],
            32,
        )
        self.assertIsNone(self.memory.get_reusable_answer(1, self.key(0), self.now))
        self.memory.save_reusable_answer(1, self.key(34), "Updated", self.now + 86401)
        self.assertEqual(
            self.memory.get_reusable_answer(1, self.key(34), self.now), "Updated"
        )
        self.memory.save_reusable_answer(2, self.key(40), "Future", self.now + 200000)
        self.assertEqual(
            self.memory._conn.execute(
                "SELECT count(*) FROM reusable_answers"
            ).fetchone()[0],
            1,
        )

    def test_concurrent_writes_preserve_the_per_identity_bound(self):
        from concurrent.futures import ThreadPoolExecutor

        def write(index):
            self.memory.save_reusable_answer(
                index % 2, self.key(index), "Synthetic answer", self.now + 86400
            )

        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(write, range(80)))
        rows = self.memory._conn.execute(
            "SELECT satellite_id,count(*) FROM reusable_answers GROUP BY satellite_id"
        ).fetchall()
        self.assertEqual({row[0]: row[1] for row in rows}, {0: 32, 1: 32})

    def test_invalid_values_never_create_a_record(self):
        for identity, key, now in (
            (True, self.key(1), self.now),
            (1, "invalid", self.now),
            (1, self.key(1), float("nan")),
            (1, self.key(1), -1),
            (1, self.key(1), True),
        ):
            with self.assertRaises((ValueError, TypeError)):
                self.memory.get_reusable_answer(identity, key, now)
        for answer in (None, "", " ", "x" * 2001):
            with self.assertRaises(ValueError):
                self.memory.save_reusable_answer(1, self.key(1), answer, self.now + 1)
        self.assertEqual(
            self.memory._conn.execute(
                "SELECT count(*) FROM reusable_answers"
            ).fetchone()[0],
            0,
        )


if __name__ == "__main__":
    unittest.main()
