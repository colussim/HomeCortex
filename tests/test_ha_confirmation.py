# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Exercise delayed state observation without replaying household actions."""

import unittest
from unittest.mock import Mock

from services.ha_confirmation import confirm_states, conversation_action_result


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.now = 0

    def clock(self):
        return self.now

    def sleep(self, duration):
        self.now += duration

    def test_already_observed_and_delayed_changes(self):
        for expected in ("on", "off"):
            read = Mock(return_value=expected)
            self.assertTrue(
                confirm_states(
                    ["light.one", "switch.two"],
                    expected,
                    read,
                    clock=self.clock,
                    sleep=self.sleep,
                )
            )
            self.assertEqual(read.call_count, 2)
        read = Mock(side_effect=["off", "on"])
        self.assertTrue(
            confirm_states(
                ["light.one"], "on", read, clock=self.clock, sleep=self.sleep
            )
        )
        self.assertGreater(self.now, 0)

    def test_accepted_but_unchanged_unavailable_or_partial_states_fail(self):
        for value in (None, "off", "unavailable"):
            self.now = 0
            self.assertFalse(
                confirm_states(
                    ["light.one"],
                    "on",
                    Mock(return_value=value),
                    timeout=0.3,
                    clock=self.clock,
                    sleep=self.sleep,
                )
            )
        self.now = 0
        self.assertFalse(
            confirm_states(
                ["light.one", "switch.two"],
                "on",
                lambda entity, _timeout: "on" if entity == "light.one" else "off",
                timeout=0.3,
                clock=self.clock,
                sleep=self.sleep,
            )
        )

    def test_time_budget_applies_across_entities(self):
        def read(_entity, _timeout):
            self.now += 0.4
            return "on"

        self.assertFalse(
            confirm_states(
                ["light.one", "light.two"],
                "on",
                read,
                timeout=0.3,
                clock=self.clock,
                sleep=self.sleep,
            )
        )

    def test_conversation_requires_explicit_success_targets_and_no_failures(self):
        target = {"name": "Synthetic light", "type": "entity", "id": "light.synthetic"}
        response = {
            "response_type": "action_done",
            "data": {"success": [target], "failed": []},
            "speech": {"plain": {"speech": "Completed"}},
        }
        self.assertEqual(
            conversation_action_result({"response": response}), (True, "Completed")
        )
        for payload in (None, [], {}, {"response": []}):
            self.assertEqual(conversation_action_result(payload), (False, None))
        for change in (
            {"response_type": "query_answer"},
            {"response_type": None},
            {"data": None},
            {"data": {"success": [], "failed": []}},
            {"data": {"success": [target], "failed": [target]}},
            {"data": {"success": [target], "failed": None}},
            {"data": {"success": ["invalid"], "failed": []}},
            {"data": {"success": [{}], "failed": []}},
            {"data": {"success": [{"name": "", "type": "entity"}], "failed": []}},
        ):
            self.assertEqual(
                conversation_action_result({"response": response | change}),
                (False, None),
            )
        for speech in (None, {}, {"plain": []}, {"plain": {"speech": 1}}):
            self.assertEqual(
                conversation_action_result({"response": response | {"speech": speech}}),
                (True, None),
            )
        self.assertEqual(
            conversation_action_result(
                {"response": response | {"response_type": "error"}}
            ),
            (False, "Completed"),
        )

    def test_invalid_inputs_never_read_a_state(self):
        read = Mock()
        for entities, expected, timeout in (
            ([], "on", 1),
            (["script.one"], "on", 1),
            (["light.one"], "toggle", 1),
            (["light.one"], "on", 0),
            (["light.one"], "on", 6),
            (["light.one"] * 65, "on", 1),
        ):
            with self.assertRaises(ValueError):
                confirm_states(entities, expected, read, timeout=timeout)
        read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
