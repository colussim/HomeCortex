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
from services.home_state_routing import StateOverview, state_targets
from services.light_followup import Followup, LightReferences, light_followup
from services.light_overview import light_overview
from services.thread_context import ThreadContext, current_thread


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

    def test_light_overview_requires_a_complete_question(self):
        for question in (
            "Quelles lumières sont allumées ?",
            "Kira, peux-tu me dire quelles lampes sont encore allumees dans la maison",
            "Quelles sont les lumières allumées en ce moment ?",
        ):
            self.assertIs(self.targets(question), StateOverview.LIGHTS_ON)
        self.groups["lampes salon"] = ["light.room"]
        self.assertEqual(self.targets("Quelles lampes du salon sont allumées ?"), ("light.room",))
        for question in (
            "Éteins les lumières",
            "Quelles lumières ne sont pas allumées ?",
            "Quelles lumières sont allumées à l’étage ?",
            "Pourquoi ces lampes sont allumées ?",
        ):
            self.assertIsNot(self.targets(question), StateOverview.LIGHTS_ON)
        self.resources = language("en")
        self.assertIs(self.targets("Which lights are on?"), StateOverview.LIGHTS_ON)
        self.assertIs(self.targets("Kira, what lamps are still on?"), StateOverview.LIGHTS_ON)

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


class LightOverviewTests(unittest.TestCase):
    def setUp(self):
        self.resources = language("en")

    def reply(self, items, *members):
        return light_overview(items, self.resources, {"room": list(members)}, ["light.hidden"]).reply

    def test_light_members_and_switches_are_counted_once(self):
        items = [
            {"entity_id": "light.main", "state": "on", "attributes": {"friendly_name": "  Area\nOne "}},
            {"entity_id": "light.main", "state": "on", "attributes": {"friendly_name": "Area  One"}},
            {"entity_id": "light.second", "state": "off"},
            {"entity_id": "light.both", "state": "on", "attributes": {"entity_id": ["light.main", "light.second"]}},
            {"entity_id": "light.all", "state": "on", "attributes": {"entity_id": ["light.both"]}},
            {"entity_id": "switch.desk", "state": "on"},
            {"entity_id": "switch.socket", "state": "on", "attributes": {"friendly_name": "Reading lamp"}},
            {"entity_id": "switch.flight", "state": "on"},
            {"entity_id": "sensor.light", "state": "on"},
            {"entity_id": "light.hidden", "state": "on"},
            {"entity_id": "light.invalid/path", "state": "on"},
            None, {},
        ]
        for order in (items, items[::-1]):
            self.assertEqual(self.reply(order, "switch.desk", "light.hidden"),
                             "3 lights are on: Area One, desk, Reading lamp.")

    def test_light_overview_distinguishes_unknown_from_off(self):
        off = {"entity_id": "light.desk", "state": "off"}
        unknown = {"entity_id": "light.hall", "state": "unavailable"}
        for items in (None, [], [unknown], [off | {"state": "unknown"}], [off | {"state": []}]):
            self.assertEqual(self.reply(items), "I could not check the lights in Home Assistant.")
        self.assertEqual(self.reply([off]), "No lights are on.")
        self.assertEqual(self.reply([off, unknown]),
                         "None of the lights I could check are on.")
        self.assertEqual(self.reply([off | {"state": "on"}], "switch.missing"),
                         "Of the lights I could check, one is on: desk.")

    def test_light_selection_filters_other_devices_and_opaque_groups(self):
        items = [
            {"entity_id": "light.panel", "state": "on", "attributes": {"friendly_name": "Test Screen"}},
            {"entity_id": "light.diffuseur", "state": "on", "attributes": {"friendly_name": "Lightbulb"}},
            {"entity_id": "switch.standby_led", "state": "on"},
            {"entity_id": "switch.led", "state": "on"},
            {"entity_id": "light.group", "state": "on", "attributes": {"entity_id": ["light.missing"]}},
            {"entity_id": "light.desk", "state": "on"},
        ]
        for code in ("en", "fr"):
            result = light_overview(items, language(code), {"office": ["switch.standby_led"]}, [])
            self.assertEqual(result.targets, (("light.desk", "desk"),))
            self.assertIn("desk", result.reply)
            self.assertNotIn("Screen", result.reply)
        items.append({"entity_id": "light.other", "state": "on", "attributes": {"friendly_name": "DESK"}})
        self.assertFalse(light_overview(items, self.resources, {}, []).targets)

    def test_light_overview_bounds_spoken_list(self):
        items = [{"entity_id": f"light.lamp_{n}", "state": "on"} for n in range(40)]
        reply = self.reply(items)
        targets = light_overview(items, self.resources, {}, []).targets
        self.assertEqual(len(targets), 30)
        self.assertTrue(all(name in reply for _, name in targets))
        self.assertEqual(reply.count("lamp "), 30)
        self.assertTrue(reply.startswith("40 lights are on"))
        self.assertTrue(reply.endswith("and 10 more."))


class LightFollowupTests(unittest.TestCase):
    def test_light_reference_expires_and_is_consumed_once(self):
        now = 10.0
        store = LightReferences(lambda: now)
        targets = (("light.one", "One"),)
        store.remember(1, "question", "reply", targets)
        self.assertFalse(store.take(2))
        self.assertEqual(store.take(1), targets)
        self.assertFalse(store.take(1))
        store.remember(1, "question", "reply", targets)
        now += 120
        self.assertFalse(store.take(1))
        for identity in range(257):
            store.remember(identity, "question", "reply", targets)
        self.assertFalse(store.take(0))
        self.assertEqual(store.take(256), targets)

    def test_light_reference_rejects_mismatched_history_and_admin_clear(self):
        store = LightReferences()
        targets = (("light.one", "One"),)
        thread = ThreadContext("legacy", [])
        with current_thread.set(thread):
            store.remember(1, "question", "reply", targets)
            self.assertFalse(store.take(1))
            thread.history.extend([{"role": "user", "content": "question"},
                                   {"role": "assistant", "content": "reply"}])
            store.remember(1, "question", "reply", targets)
            store.remember(2, "question", "reply", targets)
            store.clear(1)
            self.assertFalse(store.take(1))
            self.assertEqual(store.take(2), targets)

    def test_light_followup_requires_a_complete_command(self):
        for code, plural, singular, restore, one, unrelated in [
            ("fr", "Kira, éteins-les s’il te plaît", "Éteins-la", "Rallume-les", "Rallume-la",
             ["Ne les éteins pas", "Éteins les lampes du salon", "Ne les rallume pas", "Rallume-les demain"]),
            ("en", "Please turn them off", "Turn it off", "Turn them back on", "Switch it back on",
             ["Don't turn them off", "Turn them off tomorrow", "Don't turn them back on"]),
        ]:
            resources = language(code)
            commands = HomeCommandRouting.from_resources(resources, ["Kira"])
            policy = resources["lights_on_overview"]
            self.assertEqual(light_followup(plural, commands, policy), Followup("turn_off"))
            self.assertEqual(light_followup(singular, commands, policy), Followup("turn_off", True))
            self.assertEqual(light_followup(restore, commands, policy), Followup("turn_on"))
            self.assertEqual(light_followup(one, commands, policy), Followup("turn_on", True))
            for text in unrelated:
                self.assertIsNone(light_followup(text, commands, policy))

    def test_light_restore_requires_a_fresh_shutoff_in_the_same_scope(self):
        now = 0.0
        store = LightReferences(lambda: now)
        targets = (("light.one", "One"),)
        store.remember(1, "question", "reply", targets)
        self.assertFalse(store.take(1, "turn_on"))
        store.remember(1, "command", "reply", targets, service="turn_on")
        self.assertFalse(store.take(2, "turn_on"))
        now += 121
        self.assertFalse(store.take(1, "turn_on"))
        store.remember(1, "command", "reply", targets, service="turn_on")
        self.assertFalse(store.take(1, None))
        self.assertFalse(store.take(1, "turn_on"))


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
