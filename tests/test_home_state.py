# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import yaml

from services import get_ha_state as reader
from services.config_loader import LangConfig
from services.home_command_routing import HomeCommandRouting
from services.home_state_routing import state_targets


def language(code):
    return yaml.safe_load(
        (Path(__file__).parents[1] / "config/lang" / f"{code}.yaml").read_text()
    )


class StateTargetsTests(unittest.TestCase):
    def setUp(self):
        self.resources = language("fr")
        self.names = {}
        self.aliases = {"lampe entrée": "switch.entry", "lampe": "light.other"}
        self.groups = {}

    def targets(self, text):
        return state_targets(
            text,
            self.resources,
            HomeCommandRouting.from_resources(self.resources, ["Kira"]),
            self.names,
            self.aliases,
            self.groups,
        )

    def test_accents_articles_and_devices(self):
        self.aliases.update(
            {
                "volet étage": "cover.top",
                "température séjour": "sensor.one",
                "fenêtre cuisine": "binary_sensor.window",
                "courrier": "binary_sensor.mail",
            }
        )
        for question, expected in (
            ("Quel est l'etat de la Lampe Entree ?", "switch.entry"),
            ("Kira, quel est l’état de la lumière de l’entrée", "switch.entry"),
            ("Peux-tu me dire si la lampe entrée fonctionne ?", "switch.entry"),
            ("ETAT LAMPE ENTREE", "switch.entry"),
            ("Est-ce que le volet de l'étage est ferme ?", "cover.top"),
            ("La fenetre cuisine est-elle ouverte ?", "binary_sensor.window"),
            ("Quelle est la temperature du sejour ?", "sensor.one"),
            ("J'ai du courrier ?", "binary_sensor.mail"),
            ("La lumière de l’entrée est eteinte ?", "switch.entry"),
        ):
            with self.subTest(question=question):
                self.assertEqual(self.targets(question), (expected,))

    def test_ambiguous_and_invalid_targets_never_fall_back_to_a_shorter_alias(self):
        self.assertEqual(self.targets("Est-elle encore allumée ?"), ())
        self.aliases["lampe entree"] = "switch.other"
        self.assertEqual(self.targets("État de la lampe entrée"), ())
        self.assertEqual(self.targets("Quel est l'état de la lampe entree nord ?"), ())
        self.assertEqual(self.targets("La lampe inconnue est allumee ?"), ())
        self.names["Lampe Entrée"] = {"light.one", "switch.one"}
        for group in (
            [],
            ["light.other"],
            ["light.one", "switch.one"],
            ["light.bad/path"],
            ["light.one"] * 9,
        ):
            self.groups = {"lampe entrée": group}
            self.assertEqual(self.targets("Statut de la lampe entrée"), ())
        self.groups = {"lampe entrée": ["light.one"]}
        self.assertEqual(self.targets("Statut de la lampe entrée"), ("light.one",))

    def test_english_and_unrelated_requests(self):
        self.resources = language("en")
        self.names = {"Desk Lamp": {"light.desk"}}
        for text in (
            "Is the desk light on?",
            "What is the state of the desk lamp?",
            "Desk lamp off?",
        ):
            self.assertEqual(self.targets(text), ("light.desk",))
        for text in (
            "Turn on the desk lamp",
            "Should I turn on the desk lamp?",
            "Good morning",
            "What is the weather?",
            "Tell me about email",
            "Is it hot?",
        ):
            self.assertIsNone(self.targets(text))


class StateReaderTests(unittest.TestCase):
    def setUp(self):
        self.resources = language("fr")
        self.get = self.enterContext(patch.object(reader.requests, "get"))
        self.response = MagicMock(status_code=200)
        self.get.return_value.__enter__.return_value = self.response
        self.enterContext(
            patch.multiple(
                reader,
                HA_TOKEN="synthetic",
                HA_URL="https://homeassistant.invalid",
                _LANG=LangConfig(self.resources),
                _KIRA=None,
            )
        )

    def read(self, state, domain="light"):
        entity = domain + ".pilot"
        self.response.raw.read.return_value = json.dumps(
            {
                "entity_id": entity,
                "state": state,
                "attributes": {"friendly_name": "Lampe pilote"},
            }
        ).encode()
        return reader.run(entity)

    def test_only_confirmed_states_can_produce_on_or_off(self):
        for domain in ("switch", "light", "input_boolean"):
            self.assertEqual(self.read("on", domain), "La Lampe pilote est allumée.")
            self.assertEqual(self.read("off", domain), "La Lampe pilote est éteinte.")
        for domain in (
            "light",
            "switch",
            "input_boolean",
            "binary_sensor",
            "cover",
            "sensor",
        ):
            for state in ("unknown", "unavailable", None, "", [], " "):
                self.assertEqual(
                    self.read(state, domain),
                    self.resources["sensor_unavailable_reply"].format(
                        name="Lampe pilote"
                    ),
                )
        self.assertIn("disponible", self.read("unexpected"))
        self.assertEqual(
            self.read("closed", "cover"),
            self.resources["cover_closed"].format(name="Lampe pilote"),
        )
        self.assertTrue(self.get.return_value.__exit__.called)

    def test_failed_read_never_uses_another_entity(self):
        expected = self.resources["ha_state_unverified"]
        for bad in ("../states", "light.test?x", None, "pilot"):
            self.assertEqual(reader.run(bad), expected)
        self.get.assert_not_called()
        for body in (
            b"{}",
            b"null",
            b"invalid",
            b"x" * 65537,
            b'{"entity_id":"light.other","state":"off"}',
            b'{"entity_id":"light.pilot","attributes":[],"state":"off"}',
        ):
            self.response.raw.read.return_value = body
            self.assertEqual(reader.run("light.pilot"), expected)
        self.response.status_code = 404
        self.assertEqual(reader.run("light.pilot"), expected)
        self.get.side_effect = reader.requests.Timeout()
        self.assertEqual(reader.run("light.pilot"), expected)
        self.assertEqual(self.get.call_count, 8)
        self.assertTrue(
            all(
                call.args[0] == "https://homeassistant.invalid/api/states/light.pilot"
                for call in self.get.call_args_list
            )
        )
        with patch.object(reader, "HA_TOKEN", ""):
            self.assertEqual(
                reader.run("light.pilot"), self.resources["ha_unavailable"]
            )
