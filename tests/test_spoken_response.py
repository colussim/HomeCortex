# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Check localized clock and date pronunciation and reference footer removal."""

import unittest
from datetime import date, timedelta
from pathlib import Path

import yaml

from services.config_loader import LangConfig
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

class CalendarSpeechTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = Path(__file__).parents[1] / "config/lang"
        cls.locales = {
            code: yaml.safe_load((directory / f"{code}.yaml").read_text())
            for code in ("fr", "en")
        }

    def test_clock_speech_preserves_each_minute_without_digits(self):
        for resources in self.locales.values():
            clock = LangConfig(resources)
            answers = set()
            for h in range(24):
                for m in range(60):
                    text = spoken_text(clock.time_reply(h, m), resources)
                    self.assertNotRegex(text, r"[0-9{}]")
                    self.assertNotIn(text, answers)
                    answers.add(text)

    def test_clock_speech_midnight_noon_quarters_and_agreement(self):
        for h, m, expected in (
            (0, 0, "Il est minuit."),
            (1, 1, "Il est une heure et une minute."),
            (8, 45, "Il est huit heures et quarante-cinq minutes."),
            (9, 5, "Il est neuf heures et cinq minutes."),
            (12, 0, "Il est midi."),
            (12, 15, "Il est midi et quinze minutes."),
            (14, 30, "Il est quatorze heures et trente minutes."),
            (21, 21, "Il est vingt et une heures et vingt et une minutes."),
            (23, 59, "Il est vingt-trois heures et cinquante-neuf minutes."),
        ):
            with self.subTest(h=h, m=m):
                resources = self.locales["fr"]
                written = LangConfig(resources).time_reply(h, m)
                self.assertEqual(written, f"Il est {h:02d} h {m:02d}.")
                self.assertEqual(spoken_text(written, resources), expected)
        for written, expected in (
            ("It is 00:00.", "It is midnight."),
            ("It is 12:00.", "It is noon."),
            ("It is 09:05.", "It is nine oh five AM."),
            ("It is 23:45.", "It is eleven forty-five PM."),
        ):
            self.assertEqual(spoken_text(written, self.locales["en"]), expected)

    def test_clock_speech_does_not_rewrite_unrelated_or_invalid_times(self):
        resources = self.locales["fr"]
        for text in ("Il est 24 h 00.", "Il est 00 h 60.", "Il est 19 h 43. À demain.",
                     "Rendez-vous à 08 h 45.", "Il est 08 h 45, le 12 mai."):
            self.assertEqual(spoken_text(text, resources), text)
        for h, m in ((-1, 0), (24, 0), (0, -1), (0, 60)):
            with self.assertRaises(ValueError):
                LangConfig(resources).time_reply(h, m)
        legacy = dict(resources)
        del legacy["clock"]
        self.assertEqual(LangConfig(legacy).time_reply(8, 45), "9 heures moins le quart.")

    def test_date_speech_preserves_day_month_and_year(self):
        for written, expected in (
            ("Nous sommes le samedi 19 décembre 2026.",
             "Nous sommes le samedi dix-neuf décembre deux mille vingt-six."),
            ("Nous sommes le mercredi 1 janvier 2025.",
             "Nous sommes le mercredi premier janvier deux mille vingt-cinq."),
            ("Nous sommes le jeudi 29 février 2024.",
             "Nous sommes le jeudi vingt-neuf février deux mille vingt-quatre."),
            ("Nous sommes le vendredi 21 mars 2031.",
             "Nous sommes le vendredi vingt et un mars deux mille trente et un."),
            ("Nous sommes le samedi 1 janvier 2000.",
             "Nous sommes le samedi premier janvier deux mille."),
        ):
            self.assertEqual(spoken_text(written, self.locales["fr"]), expected)
        self.assertEqual(spoken_text("Today is Saturday, December 19, 2026.", self.locales["en"]),
                         "Today is Saturday, December nineteenth, two thousand twenty-six.")

    def test_date_speech_on_every_day_of_a_leap_year(self):
        for resources in self.locales.values():
            lang = LangConfig(resources)
            answers = set()
            for offset in range(366):
                day = date(2024, 1, 1) + timedelta(days=offset)
                written = lang.date_format.format(
                    weekday=lang.weekdays[day.weekday()], day=day.day,
                    month=lang.months[day.month - 1], year=day.year,
                )
                speech = spoken_text(written, resources)
                self.assertNotRegex(speech, r"[0-9{}]")
                self.assertNotIn(speech, answers)
                answers.add(speech)

    def test_date_speech_year_agreement(self):
        lang = LangConfig(self.locales["fr"])
        for year, ending in ((1980, "mille neuf cent quatre-vingts."),
                             (2071, "deux mille soixante et onze."),
                             (2099, "deux mille quatre-vingt-dix-neuf."),
                             (2100, "deux mille cent."),
                             (2200, "deux mille deux cents.")):
            weekday = lang.weekdays[date(year, 1, 1).weekday()]
            written = lang.date_format.format(weekday=weekday, day=1, month=lang.months[0], year=year)
            self.assertTrue(spoken_text(written, self.locales["fr"]).endswith(ending))

    def test_date_speech_leaves_invalid_and_unrelated_text_alone(self):
        for text in ("Nous sommes le dimanche 19 décembre 2026.",
                     "Nous sommes le lundi 31 février 2026.",
                     "Nous sommes le jeudi 29 février 2024. À bientôt.",
                     "Nous sommes le samedi 19 décembre 26.",
                     "Rendez-vous le 19 décembre 2026.", "Le 19/12/2026"):
            self.assertEqual(spoken_text(text, self.locales["fr"]), text)
