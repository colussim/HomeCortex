# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Verify exact matching and invalid presentation resources."""

import unittest
from pathlib import Path

import yaml

from services.quick_replies import QuickReplies, normalize


class QuickRepliesTests(unittest.TestCase):
    def setUp(self):
        self.data = yaml.safe_load((Path(__file__).parents[1] / "config/lang/fr.yaml").read_text())

    def test_complete_phrases_and_addresses(self):
        quick = QuickReplies(self.data, ["Kira", "Kyra"])
        for phrase, expected in [("Hé Kyra, QUI ES-TU ?", "identity"), ("Merci, Kira", "thanks"),
                                 ("Merci beaucoup !", "thanks"), ("Quelle heure est-il ?", "time"),
                                 ("Kira, tu es belle !", "compliment"), ("T'es jolie", "compliment")]:
            self.assertEqual(quick.match(phrase), expected)
        for phrase in ("Merci mais continue", "Qui es-tu et que sais-tu faire", "Kira", "", "Remercie Camille", "Dis merci à Kira"):
            self.assertIsNone(quick.match(phrase))
        self.assertEqual(normalize("HÉ, l’heure !"), "he l heure")
        self.assertIsNone(quick.match("Tu es belle et allume la lumière"))

    def test_date_requests_require_a_complete_phrase(self):
        quick = QuickReplies(self.data, ["Kira"])
        for text in ("On est quel jour ?", "Kira, on est quel jour aujourd'hui ?",
                     "Quelle est la date ?", "On est le combien ?", "Quel jour sommes-nous ?"):
            self.assertEqual(quick.match(text), "date")
        self.assertIsNone(quick.match("On est quel jour demain ?"))
        self.assertIsNone(quick.match("On est quel jour et quelle heure est-il ?"))
        path = Path(__file__).parents[1] / "config/lang/en.yaml"
        english = QuickReplies(yaml.safe_load(path.read_text()), ["Kira"])
        self.assertEqual(english.match("What day is it today?"), "date")

    def test_absent_resources_keep_legacy_routing(self):
        self.assertIsNone(QuickReplies({}, []).match("Merci"))

    def test_identity_answers_describe_the_assistant(self):
        for language, expected in (
            ("fr", "Je suis Kira, ton assistante pour la maison."),
            ("en", "I'm Kira, your home assistant."),
        ):
            with self.subTest(language=language):
                path = Path(__file__).parents[1] / "config/lang" / f"{language}.yaml"
                quick = QuickReplies(yaml.safe_load(path.read_text()), ["Kira"])
                self.assertEqual(quick.replies["identity"], expected)

    def test_continuation_configuration_is_explicit_and_typed(self):
        from services.config_loader import KiraConfig

        self.assertFalse(KiraConfig({}).voice_followup_enabled)
        self.assertTrue(KiraConfig({"conversation": {"followup_enabled": True}}).voice_followup_enabled)
        for value in ("false", 1, None, []):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _ = KiraConfig({"conversation": {"followup_enabled": value}}).voice_followup_enabled
        for value in (None, [], "invalid"):
            with self.subTest(value=value), self.assertRaises(TypeError):
                _ = KiraConfig({"conversation": value}).voice_followup_enabled

    def test_invalid_resources_fail_explicitly(self):
        for resources in (
            {"quick_replies": []},
            {"quick_replies": {"identity": []}},
            {"quick_replies": {"identity": {"phrases": "invalid"}}},
            {"quick_replies": {"identity": {"phrases": [False]}}},
            {"quick_replies": {"identity": {"phrases": [" "]}}},
            {"quick_replies": {"identity": {"phrases": ["who"], "reply": ""}}},
            {"quick_replies": {"thanks": {"reply": False}}},
            {"quick_replies": {"compliment": {"phrases": "invalid"}}},
            {"quick_replies": {"address_prefixes": False}},
            {"quick_replies": {"address_prefixes": [False]}},
        ):
            with self.subTest(resources=resources), self.assertRaises((TypeError, ValueError)):
                QuickReplies(resources, ["Kira"])
