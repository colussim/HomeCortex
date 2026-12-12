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

    def test_specification_requests_tolerate_wording_without_matching_private_state(self):
        for language, questions, private_questions in (
            ('fr', [
                'Peux tu me donner les caractérisées de charge batteriee de la Mini Cooper Aceman SE',
                'Peux-tu me donner les caractéristiques de recharge du véhicule exemple ?',
                'Donne-moi la capacité de batterie du véhicule exemple',
                'Quelle est la puissance maximale de recharge de ce produit ?',
                'Quelles sont les batteries et leurs capacités ?',
            ], [
                'Peux-tu me donner le niveau de charge de ma voiture ?',
                'Quelle est la capacité restante de ma batterie ?',
                'Peux-tu me donner mon historique de charge ?',
                'Ne recherche pas les caractéristiques de recharge',
                'Peux-tu allumer la borne de recharge ?',
            ]),
            ('en', [
                'Can you give me the battery charging specifications for this model?',
                'Can you provide the charging power of this model?',
                'What battery capacity does this model have?',
            ], [
                'Can you give me my battery level?',
                'What is my remaining battery capacity?',
                'Can you provide my charging history?',
            ]),
        ):
            resources = yaml.safe_load((Path(__file__).parents[1] / 'config/lang' / (language + '.yaml')).read_text())
            for question in questions:
                with self.subTest(language=language, question=question):
                    self.assertTrue(requires_search(question, resources))
            for question in private_questions:
                with self.subTest(language=language, question=question):
                    self.assertFalse(requires_search(question, resources))

    def test_invalid_pattern_resources_fail_explicitly(self):
        for value in (None, 'pattern', [''], [17]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                requires_search('What are its battery specifications?', {
                    'search_question_prefixes': ['what'], 'search_required_patterns': value,
                })
        with self.assertRaisesRegex(ValueError, 'valid regular expressions'):
            requires_search('What are its battery specifications?', {
                'search_question_prefixes': ['what'], 'search_required_patterns': ['['],
            })


if __name__ == '__main__':
    unittest.main()
