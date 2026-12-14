# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Preserve real user speech while rejecting exact configured signoffs."""

import unittest
from pathlib import Path

import yaml

from services.voice_input_filter import VoiceInputFilter


class VoiceInputFilterTests(unittest.TestCase):
    def test_observed_signoff_and_english_equivalents_are_ignored(self):
        for language, phrases in (
            (
                "fr",
                [
                    "Merci d'avoir regardé cette vidéo !",
                    "MERCI D’AVOIR REGARDE CETTE VIDEO.",
                ],
            ),
            (
                "en",
                [
                    "Thanks for watching this video!",
                    "Thank you for watching this video.",
                ],
            ),
        ):
            resources = yaml.safe_load(
                (
                    Path(__file__).parents[1] / "config/lang" / (language + ".yaml")
                ).read_text()
            )
            guard = VoiceInputFilter(resources)
            for phrase in phrases:
                self.assertTrue(guard.ignores(phrase))
            for phrase in (
                "Merci",
                "Thanks",
                "Éteins lampe Globe",
                "Quelle heure est-il ?",
                "Merci d'avoir regardé cette vidéo, peux-tu m'expliquer cette phrase ?",
                "Why do people say thanks for watching this video?",
                "J'utilise un carnet pour noter mes idées",
                "",
            ):
                self.assertFalse(guard.ignores(phrase))

    def test_missing_configuration_does_not_change_voice_input(self):
        self.assertFalse(
            VoiceInputFilter({}).ignores("Merci d'avoir regardé cette vidéo !")
        )

    def test_invalid_configuration_is_rejected(self):
        for settings in (None, [], "invalid"):
            with self.assertRaises(TypeError):
                VoiceInputFilter({"voice_input_filter": settings})
        for phrases in (
            None,
            "invalid",
            [None],
            [""],
            ["?!"],
            ["x" * 161],
            ["valid"] * 33,
        ):
            with self.assertRaises(ValueError):
                VoiceInputFilter(
                    {"voice_input_filter": {"ignored_transcriptions": phrases}}
                )
