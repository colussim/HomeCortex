# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Preserve answer content while removing only the generated reference footer."""

import unittest
from pathlib import Path

import yaml

from services.spoken_response import spoken_text


class SpokenResponseTests(unittest.TestCase):
    def test_localized_reference_lists_leave_the_full_answer_intact(self):
        body = "Example E has a 54 kWh battery. Charging depends on the version."
        references = "[example.org](https://example.org/specs), [maker.example](https://maker.example/charge?q=1&lang=en)"
        for language in ("en", "fr"):
            resources = yaml.safe_load((Path(__file__).parents[1] / "config/lang" / (language + ".yaml")).read_text())
            text = body + "\n" + resources["search_sources"].format(sources=references)
            self.assertEqual(spoken_text(text + "\n\n", resources), body)
            self.assertIn(references, text)

    def test_ordinary_and_unrecognized_source_text_is_preserved(self):
        resources = {"search_sources": "Sources: {sources}"}
        for text in (
            "Synthetic plain answer", "", "Sources: [example](https://example.org)",
            "Answer\nSources: household notes", "Answer\nSources: [example](http://example.org)",
            "Answer\nDifferent: [example](https://example.org)",
            "Answer\nSources: [example](https://example.org)\nFurther qualification.",
            "Answer\nSources: " + "x" * 8193,
        ):
            with self.subTest(text=text[:60]):
                self.assertEqual(spoken_text(text, resources), text)
        self.assertEqual(spoken_text("Answer\nSources: original", {}), "Answer\nSources: original")

    def test_template_suffix_and_invalid_resources(self):
        resources = {"search_sources": "References ({sources})."}
        self.assertEqual(spoken_text("Answer\nReferences ([example](https://example.org)).", resources), "Answer")
        self.assertEqual(spoken_text("Answer\nReferences ([example](https://example.org))", resources), "Answer\nReferences ([example](https://example.org))")
        with self.assertRaises(TypeError):
            spoken_text("Answer", {"search_sources": False})
        for template in ("Sources", "", "{sources}{other}", "{sources}{sources}"):
            with self.subTest(template=template), self.assertRaises(ValueError):
                spoken_text("Answer", {"search_sources": template})
