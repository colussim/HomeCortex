# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import unittest
from pathlib import Path

import yaml

from services.information_routing import requires_search


class InformationRoutingTests(unittest.TestCase):
    def test_localized_technical_questions_require_sources(self):
        for language, questions in (
            ('fr', ['Quels sont les temps de recharge de la batterie de la MINI Aceman ?', 'Quelles sont les temps de charges de la batterie de la mini Aceman', 'Quelle est la durée de recharge de cette voiture ?', 'Quelles sont les caractéristiques techniques du produit ?']),
            ('en', ['What are the charging times for the example car?', 'How long is the charging time?', 'What are its technical specifications?']),
        ):
            resources = yaml.safe_load((Path(__file__).parents[1] / 'config/lang' / (language + '.yaml')).read_text())
            for question in questions:
                with self.subTest(language=language, question=question):
                    self.assertTrue(requires_search(question, resources))
            for question in ('Allume salon', 'Quelle heure est-il ?', 'Pourquoi le ciel est bleu ?', 'Ne recherche pas les temps de recharge', 'Quels sont les temps de rechargeables', 'What is my battery level?', None, '', 17):
                self.assertFalse(requires_search(question, resources))

    def test_missing_or_invalid_policy_never_silently_enables_lookup(self):
        self.assertFalse(requires_search('What is synthetic?', {}))
        for value in (None, 'question', [''], [17]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                requires_search('Synthetic question', {'search_question_prefixes': value})


if __name__ == '__main__':
    unittest.main()
