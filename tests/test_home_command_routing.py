# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Verify that advice and negation cannot authorize a device command."""

import unittest
from pathlib import Path

import yaml

from services.home_command_routing import HomeCommandRouting


def router(language: str) -> HomeCommandRouting:
    path = Path(__file__).parents[1] / "config/lang" / (language + ".yaml")
    return HomeCommandRouting.from_resources(
        yaml.safe_load(path.read_text()), assistant_names=("Kira", "Kyra")
    )


class HomeCommandRoutingTests(unittest.TestCase):
    def test_room_groups_require_a_complete_unambiguous_target(self):
        groups = {"salon": ["light.one"], "petit salon": ["light.two"]}
        for language, text, expected in [
            ("fr", "Allume le salon", ("turn_on", "salon")),
            ("fr", "Éteins petit salon", ("turn_off", "petit salon")),
            ("en", "Please turn off the salon", ("turn_off", "salon")),
        ]:
            with self.subTest(text=text):
                self.assertEqual(router(language).room_light_command(text, groups), expected)
        for text in ("Allume la lampe du salon", "Allume salonette", "Allume salon puis cuisine",
                     "Allume salon à moitié", "N'allume pas salon", "Pourquoi allumer salon ?", "salon", "Ouvre salon"):
            with self.subTest(text=text):
                self.assertIsNone(router("fr").room_light_command(text, groups))
        self.assertIsNone(router("fr").room_light_command("Allume salon", {"salon": [], "Salon": []}))
        self.assertIsNone(router("fr").room_light_command("Allume salon", {5: [], "": []}))

    def test_named_light_commands_require_one_exact_light_target(self):
        aliases = {"lampe pilote": "light.pilot", "lampe": "light.generic", "prise": "switch.pilot"}
        policy = router("fr")
        for text, service in [("Allume la lampe pilote", "turn_on"), ("Éteins, lampe pilote", "turn_off")]:
            self.assertEqual(policy.named_light_command(text, aliases), (service, "light.pilot"))
        for text in ["L'impe, lampe pilote", "Allume la lampe", "Allume lampe absente", "Allume prise",
                     "N'allume pas lampe pilote", "À ton avis, allume lampe pilote ?", "Allume lampe pilote à 50%"]:
            self.assertIsNone(policy.named_light_command(text, aliases))
        self.assertIsNone(policy.named_light_command("Allume lampe pilote", {"lampe pilote": "light.bad/route"}))
        self.assertIsNone(policy.named_light_command("Allume lampe pilote", {"lampe pilote": "light.one", "Lampe Pilote": "light.two"}))
        self.assertEqual(router("en").named_light_command("Please turn on the pilot lamp", {"pilot lamp": "light.pilot"}), ("turn_on", "light.pilot"))
        for key in ("ha_named_action_completed", "ha_named_action_failed"):
            for value in (None, "", 4):
                with self.assertRaises(TypeError):
                    HomeCommandRouting.from_resources({key: value})

    def test_room_defaults_apply_only_to_generic_targets(self):
        for language, generic, named in [
            ("fr", ["Allume la lampe", "Éteins les lumières", "Peux-tu ouvrir les volets ?"],
             ["Allume lampe globe", "Allume la lampe du salon", "N'allume pas la lampe", "À ton avis, allume la lampe ?"]),
            ("en", ["Turn on the lights", "Please switch off the lamp", "Open the shutters"],
             ["Turn on the globe lamp", "Don't turn on the lamp", "Should I turn on the lamp?"]),
        ]:
            policy = router(language)
            for text in generic:
                with self.subTest(text=text):
                    self.assertTrue(policy.is_generic_command(text))
            for text in named:
                with self.subTest(text=text):
                    self.assertFalse(policy.is_generic_command(text))
        self.assertFalse(HomeCommandRouting.from_resources({}).is_generic_command("Turn on the lamp"))

    def test_wake_only_transcripts_are_bounded_and_preserve_real_requests(self):
        for language in ("fr", "en"):
            policy = router(language)
            for text in ("Kira", "Hey Kira!", "Hey Kyra, Kira", "Hey Kira " * 4):
                with self.subTest(language=language, text=text):
                    self.assertTrue(policy.is_wake_only(text))
            for text in ("", "Hey", "Hey Alex", "Hey Kira " * 5,
                         "Hey Kira, allume la lampe", "Kira, what time is it?", "Kirakira"):
                with self.subTest(language=language, text=text):
                    self.assertFalse(policy.is_wake_only(text))
        self.assertTrue(router("fr").is_wake_only("Hé Kira"))
        self.assertTrue(router("en").is_wake_only("Hello Kira"))
        self.assertFalse(HomeCommandRouting.from_resources({}).is_wake_only("Kira"))

    def test_explicit_commands_and_polite_requests_remain_fast(self):
        examples = {
            "fr": [
                "Allume la lampe du salon.",
                "Kira, s'il te plaît, éteins la lampe.",
                "Peux-tu ouvrir les volets ?",
                "Pourriez-vous allumer la lumière ?",
                "Règle le chauffage à vingt degrés.",
            ],
            "en": [
                "Turn on the living room lamp.",
                "Kira, please switch off the lamp.",
                "Could you please open the shutters?",
                "Set the heating to twenty degrees.",
            ],
        }
        for language, phrases in examples.items():
            for phrase in phrases:
                with self.subTest(language=language, phrase=phrase):
                    self.assertTrue(router(language).is_command(phrase))

    def test_advice_questions_and_negations_never_execute(self):
        examples = {
            "fr": [
                "À ton avis, faut-il allumer le chauffage ?",
                "Pourquoi ouvrir les volets ?",
                "Explique pourquoi tu allumes cette lampe.",
                "Allume-t-on les lumières avant de partir ?",
                "N'allume pas la lumière.",
                "Allume le salon mais pas la cuisine.",
                "Je préfère fermer les volets, qu'en penses-tu ?",
                "La lampe est éteinte.",
                "",
            ],
            "en": [
                "In your opinion, should I turn on the heating?",
                "Why open the shutters?",
                "Explain why you switch off this lamp.",
                "Don't turn on the light.",
                "Please never activate the heating.",
                "Open the shutters, is it better for the plants?",
                "The lamp is off.",
            ],
        }
        for language, phrases in examples.items():
            for phrase in phrases:
                with self.subTest(language=language, phrase=phrase):
                    self.assertFalse(router(language).is_command(phrase))
                    self.assertIsNone(router(language).light_service(phrase))

    def test_room_light_service_uses_the_requested_direction(self):
        examples = [
            ("fr", "Allume la chambre.", "turn_on"),
            ("fr", "Éteins la chambre.", "turn_off"),
            ("fr", "Peux-tu désactiver les lampes ?", "turn_off"),
            ("en", "Please activate the lights.", "turn_on"),
            ("en", "Deactivate the lights.", "turn_off"),
        ]
        for language, phrase, service in examples:
            with self.subTest(phrase=phrase):
                self.assertEqual(router(language).light_service(phrase), service)
        self.assertIsNone(router("fr").light_service("Ouvre les volets de la chambre."))
        self.assertIsNone(router("en").light_service("Dim the bedroom lights."))

    def test_word_boundaries_and_empty_policy_fail_closed(self):
        self.assertFalse(router("en").is_command("Opening the door is noisy."))
        self.assertFalse(router("fr").is_command("Allumette sur la table."))
        empty = HomeCommandRouting.from_resources({})
        self.assertFalse(empty.is_command("Turn on the light."))
        self.assertIsNone(empty.light_service("Turn on the light."))

    def test_invalid_resources_fail_during_initialization(self):
        for value in [None, "open", [""], [5], ["!!!"]]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                HomeCommandRouting.from_resources({"ha_action_verbs": value})
        with self.assertRaises(TypeError):
            HomeCommandRouting.from_resources([])
        with self.assertRaises(TypeError):
            HomeCommandRouting.from_resources({"ha_missing_action_reply": None})

    def test_device_fragments_require_an_action_without_guessing_it(self):
        aliases = {"lampe salon": "light.synthetic", "volet": "cover.synthetic", "température": "sensor.synthetic"}
        for text in ["lampe salon", "Kira, lampe salon", "Lune, lampe, salon", "L'impe, lampe, salon", "volet"]:
            with self.subTest(text=text):
                self.assertTrue(router("fr").needs_action(text, aliases))
                self.assertFalse(router("fr").is_command(text))
        for text in ["Allume la lampe salon", "température", "lampe inconnue", "Lune", "", "À ton avis, lampe salon ?"]:
            with self.subTest(text=text):
                self.assertFalse(router("fr").needs_action(text, aliases))
        self.assertTrue(router("en").needs_action("Turn living room lamp", {"living room lamp": "light.synthetic"}))

    def test_malformed_aliases_cannot_authorize_or_infer_an_action(self):
        self.assertFalse(router("fr").needs_action("lampe salon", {"lampe salon": None, 5: "light.synthetic"}))


if __name__ == "__main__":
    unittest.main()
