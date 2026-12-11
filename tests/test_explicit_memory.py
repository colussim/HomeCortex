# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Verify exact memory commands, bounded content and presentation resources."""

import copy
import unittest
from pathlib import Path
from string import Formatter

import yaml

from services.explicit_memory import MemoryCommand, MemoryCommands


def resources(language: str) -> dict:
    return yaml.safe_load((Path(__file__).parents[1] / "config/lang" / (language + ".yaml")).read_text())


class ExplicitMemoryCommandTests(unittest.TestCase):
    def test_explicit_requests_preserve_content_and_do_not_parse_it_as_an_action(self):
        for language, text, expected in (
            ("fr", "Kira, retiens que je préfère 19 degrés", MemoryCommand("remember", "je préfère 19 degrés")),
            ("fr", "Corrige mon dernier souvenir : allume salon", MemoryCommand("replace", "allume salon")),
            ("en", "Remember that I do not like bright lights.", MemoryCommand("remember", "I do not like bright lights.")),
            ("en", "Replace my last memory with <script>literal</script>", MemoryCommand("replace", "<script>literal</script>")),
            ("fr", "Qu'as-tu retenu ici ?", MemoryCommand("recall")),
            ("fr", "Qu’as-tu retenu ici ?", MemoryCommand("recall")),
            ("en", "Forget my last memory.", MemoryCommand("forget")),
        ):
            with self.subTest(text=text):
                self.assertEqual(MemoryCommands(resources(language), ("Kira",)).parse(text), expected)

    def test_advice_negation_and_mixed_requests_do_not_modify_memory(self):
        policy = MemoryCommands(resources("fr"))
        for text in ("Ne retiens que des informations utiles", "Pourquoi retiens que je préfère 19 degrés ?",
                     "Oublie mon dernier souvenir et allume salon", "Qu'as-tu retenu ici puis ouvre la porte", "Retiens quelque chose", ""):
            with self.subTest(text=text):
                self.assertIsNone(policy.parse(text))
        self.assertIsNone(MemoryCommands({}).parse("Remember that synthetic"))

    def test_invalid_payloads_keep_the_memory_route_and_never_fall_back(self):
        policy = MemoryCommands(resources("en"))
        for content in ("", " ", "a" * 501, "synthetic\x00content", "two\nlines"):
            with self.subTest(length=len(content)):
                self.assertEqual(policy.parse("Remember that " + content), MemoryCommand("invalid"))
        self.assertEqual(policy.parse("Remember that " + "a" * 500).content, "a" * 500)

    def test_resources_reject_malformed_phrases_and_interpolation(self):
        with self.assertRaises(TypeError):
            MemoryCommands([])
        with self.assertRaises(TypeError):
            MemoryCommands({"explicit_memory": None})
        with self.assertRaises(ValueError):
            MemoryCommands({}, "Kira")
        base = resources("en")
        for value in (None, "remember", [""], [3]):
            data = copy.deepcopy(base)
            data["explicit_memory"]["remember"] = value
            with self.assertRaises(ValueError):
                MemoryCommands(data)
        for field, value in (("saved", "{unknown}"), ("saved", ""), ("recalled", "{items:100000000}"),
                             ("recalled", "{items!r}"), ("recalled", "No placeholder")):
            data = copy.deepcopy(base)
            data["explicit_memory"][field] = value
            with self.assertRaises(ValueError):
                MemoryCommands(data)

    def test_both_languages_have_matching_keys_and_interpolation(self):
        en, fr = (resources(language)["explicit_memory"] for language in ("en", "fr"))
        self.assertEqual(en.keys(), fr.keys())
        for key in en:
            if isinstance(en[key], str):
                self.assertEqual(
                    [field for _, field, _, _ in Formatter().parse(en[key])],
                    [field for _, field, _, _ in Formatter().parse(fr[key])],
                )
        policy = MemoryCommands(resources("en"))
        self.assertEqual(policy.reply("saved"), en["saved"])


if __name__ == "__main__":
    unittest.main()
