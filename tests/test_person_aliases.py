# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import unittest

from services.config_loader import PersonasConfig


class PersonAliasTests(unittest.TestCase):
    def personas(self, people):
        return PersonasConfig({'family': {'personal_questions': ['qui est', "c'est qui", 'who is'], 'known_people': people}})

    def test_explicit_alias_resolves_the_complete_question_subject(self):
        people = [{'canonical_name': 'Camille Martin', 'aliases': ['Camille Martain']}]
        for phrase in ('Qui est Camille Martain ?', "C'est qui Camille Martain ?", 'Kira, qui est CAMILLE MARTAIN ?', 'Who is Camille Martain?'):
            with self.subTest(phrase=phrase):
                resolved = self.personas(people).person_lookup_text(phrase)
                self.assertTrue(resolved.endswith('camille martin'))
        self.assertEqual(self.personas([{'canonical_name': 'Camille Martin', 'aliases': 'Camille Martain'}]).person_lookup_text('Qui est Camille Martain ?'), 'qui est camille martin')

    def test_partial_unknown_and_ambiguous_subjects_are_preserved(self):
        people = [{'canonical_name': 'Camille Martin', 'aliases': ['Camille Martain']}]
        for phrase in ('Camille Martain arrive.', 'Qui est Camille Martainson ?', 'Qui est Camille Martain Dupont ?', 'Qui est Camille ?', 'Qui est Avery Example ?'):
            self.assertEqual(self.personas(people).person_lookup_text(phrase), phrase)
        people.append({'canonical_name': 'Camille Morton', 'aliases': ['Camille Martain']})
        self.assertEqual(self.personas(people).person_lookup_text('Qui est Camille Martain ?'), 'Qui est Camille Martain ?')

    def test_legacy_and_invalid_profiles_do_not_create_alias_bindings(self):
        people = [None, {'aliases': ['Camille Martain'], 'response': 'Synthetic'}, {'canonical_name': 17, 'aliases': []}, {'canonical_name': 'Camille Martin', 'aliases': 17}, {'canonical_name': '!!!', 'aliases': ['Camille Martain']}, {'canonical_name': 'Other Person', 'aliases': [None]}]
        personas = self.personas(people)
        self.assertEqual(personas.person_lookup_text('Qui est Camille Martain ?'), 'Qui est Camille Martain ?')
        self.assertEqual(self.personas([]).person_lookup_text('Qui est Camille Martain ?'), 'Qui est Camille Martain ?')
        self.assertEqual(PersonasConfig({'family': {'personal_questions': ['!!!']}}).person_lookup_text('Synthetic'), 'Synthetic')


if __name__ == '__main__':
    unittest.main()
