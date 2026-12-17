# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Verify endpoint rejection and certificate options across Home Assistant readers."""

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from services.home_assistant_tls import request_options


class HomeAssistantTLSOptionsTests(unittest.TestCase):
    def test_https_keeps_verification_and_rejects_unsafe_endpoints(self):
        self.assertEqual(request_options("https://homeassistant.invalid:8443/api/states"),
                         {"verify": True, "allow_redirects": False})
        for url in ("http://homeassistant.invalid/api", "ftp://homeassistant.invalid", "https:///api",
                    "https://user:secret@homeassistant.invalid", "https://homeassistant.invalid/#fragment",
                    "https://homeassistant.invalid/?token=synthetic", "https://homeassistant.invalid:0",
                    "https://homeassistant.invalid:70000", " https://homeassistant.invalid", None):
            with self.subTest(url=url), self.assertRaises((ValueError, TypeError)):
                request_options(url)

    def test_private_ca_is_explicit_and_never_disables_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "public-ca.pem"
            path.write_text("Synthetic public certificate fixture")
            self.assertEqual(request_options("https://homeassistant.invalid", str(path)),
                             {"verify": str(path), "allow_redirects": False})
            for invalid in (False, None, str(path) + ".missing"):
                with self.subTest(value=invalid), self.assertRaises((ValueError, TypeError)):
                    request_options("https://homeassistant.invalid", invalid)

    def test_state_and_inventory_readers_propagate_scoped_ca_and_redirect_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            ca = Path(directory) / "public-ca.pem"
            ca.write_text("Synthetic public certificate fixture")
            for filename in ("get_ha_state.py", "ha_entities_loader.py"):
                with self.subTest(filename=filename):
                    transport = MagicMock()
                    transport.RequestException = RuntimeError
                    response = transport.get.return_value
                    response.status_code = 200
                    response.json.return_value = {
                        "entity_id": "light.synthetic", "state": "on", "attributes": {"friendly_name": "Pilot"},
                    }
                    config = types.SimpleNamespace(
                        KIRA=types.SimpleNamespace(ha_ca_bundle=str(ca), ha_excluded_prefixes=[]),
                        LANG=types.SimpleNamespace(_d={"room_keywords": {"diagnostic": ["pilot"]}}),
                    )
                    name = "isolated_" + filename.removesuffix(".py")
                    path = Path(__file__).parents[1] / "services" / filename
                    spec = importlib.util.spec_from_file_location(name, path)
                    module = importlib.util.module_from_spec(spec)
                    with (
                        patch.dict(sys.modules, {"requests": transport, "services.config_loader": config,
                                               "dotenv": types.SimpleNamespace(load_dotenv=lambda: None)}),
                        patch.dict(os.environ, {"HA_URL_C": "https://homeassistant.invalid:8443", "HA_TOKEN": "synthetic"}),
                    ):
                        spec.loader.exec_module(module)
                    if filename == "get_ha_state.py":
                        response.__enter__.return_value = response
                        response.raw.read.return_value = json.dumps(response.json.return_value).encode()
                        self.assertEqual(module._fetch_state("light.synthetic", {})["state"], "on")
                        response.status_code = 404
                        self.assertIsNone(module._fetch_state("light.synthetic", {}))
                    else:
                        response.json.return_value = [response.json.return_value]
                        module._fetch_from_ha()
                        response.json.return_value.append({
                            "entity_id": "switch.synthetic", "attributes": {"friendly_name": "Pilot"},
                        })
                        response.__enter__.return_value = response
                        response.raw.read.return_value = json.dumps([
                            *response.json.return_value, None, {}, {"entity_id": "other.synthetic"},
                        ]).encode()
                        self.assertEqual(module.get_entity_id_map(), {"pilot": {"light.synthetic", "switch.synthetic"}})
                        response.raw.read.return_value = b"{}"
                        self.assertEqual(module.get_entity_id_map(), {})
                        response.status_code = 503
                        self.assertEqual(module.get_entity_id_map(), {})
                        module.get_room_entity_map()
                    for call in transport.get.call_args_list:
                        self.assertEqual(call.kwargs["verify"], str(ca))
                        self.assertIs(call.kwargs["allow_redirects"], False)
                        self.assertGreater(call.kwargs["timeout"], 0)
                    self.assertGreaterEqual(transport.get.call_count, 2)


if __name__ == "__main__":
    unittest.main()
