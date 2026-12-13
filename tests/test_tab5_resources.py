# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import pack_tab5_resources as resources


class Tab5ResourceTests(unittest.TestCase):
    def fixture(self, root):
        component = root / "firmware/components/kira_assets"
        (component / "data").mkdir(parents=True)
        files = []
        for index, name in enumerate(resources.RESOURCE_NAMES):
            data = bytes((index, 0)) * 4
            (component / "data" / (name + ".bin")).write_bytes(data)
            files.append(
                {
                    "name": name,
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
        manifest = {
            "files": files,
            "artwork": {
                "width": 720,
                "height": 720,
                "regions": {
                    name: {"x": 0, "y": 0, "w": 10, "h": 10}
                    for name in ("mouth", "eyes")
                },
            },
        }
        generated = "\n".join(
            f"static const kira_cue_t cues_{name}[] = {{{{0, 0}},{{10, 1}}}};\n{{{{audio_{name}_start, audio_{name}_end}}, cues_{name}, 2, 20}}"
            for name in ("greeting", "home", "completed")
        )
        (component / "asset-manifest.json").write_text(json.dumps(manifest))
        (component / "kira_assets_generated.inc").write_text(generated)
        return component, manifest, generated

    def test_deterministic_aligned_pack_retains_every_resource_byte(self):
        data = [bytes((index, 0)) * (index + 1) for index in range(13)]
        packed = resources.pack_resources(data)
        self.assertEqual(packed, resources.pack_resources(data))
        self.assertEqual(packed[:8], resources.MAGIC)
        self.assertEqual(struct.unpack_from("<I", packed, 16)[0], len(packed))
        for index, original in enumerate(data):
            entry, offset, length, flags = struct.unpack_from(
                "<4I", packed, 32 + 16 * index
            )
            self.assertEqual((entry, flags, offset % 16), (index, 0, 0))
            self.assertEqual(packed[offset : offset + length], original)

    def test_pack_rejects_wrong_counts_incomplete_samples_and_oversized_data(self):
        for data in ([], [b"aa"] * 12, [b""] * 13, [b"a"] * 13):
            with self.assertRaises(ValueError):
                resources.pack_resources(data)
        with (
            patch.object(resources, "MAXIMUM_PACK_BYTES", 32),
            self.assertRaises(ValueError),
        ):
            resources.pack_resources([b"aa"] * 13)

    def test_prepare_verifies_inventory_and_writes_matching_metadata_atomically(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            component, manifest, _generated = self.fixture(root)
            result = resources.prepare(root)
            packed = (component / "data/resource-pack.bin").read_bytes()
            self.assertEqual(result["sha256"], hashlib.sha256(packed).hexdigest())
            self.assertEqual(
                json.loads((component / "resource-pack.json").read_text()), result
            )
            self.assertIn(
                "kira_messages", (component / "kira_assets_storage.inc").read_text()
            )
            self.assertFalse(list(component.rglob("*.tmp")))
            for change in ("inventory", "length", "digest"):
                modified = json.loads(json.dumps(manifest))
                if change == "inventory":
                    modified["files"][0]["name"] = "unexpected"
                elif change == "length":
                    modified["files"][0]["bytes"] += 2
                else:
                    modified["files"][0]["sha256"] = "changed"
                (component / "asset-manifest.json").write_text(json.dumps(modified))
                with self.assertRaises(ValueError):
                    resources.prepare(root)

    def test_storage_metadata_rejects_invalid_geometry_and_audio_cues(self):
        with tempfile.TemporaryDirectory() as name:
            _, manifest, generated = self.fixture(Path(name))
            packed = resources.pack_resources([b"aa"] * 13)
            for key, value in (("width", 1),):
                changed = json.loads(json.dumps(manifest))
                changed["artwork"][key] = value
                with self.assertRaises(ValueError):
                    resources.storage_source(changed, generated, packed)
            for coordinate, value in (("x", -1), ("x", True), ("w", 0), ("w", 721)):
                changed = json.loads(json.dumps(manifest))
                changed["artwork"]["regions"]["mouth"][coordinate] = value
                with self.assertRaises(ValueError):
                    resources.storage_source(changed, generated, packed)
            for text in (
                "",
                generated.replace("2, 20", "1, 20"),
                generated.replace("10, 1", "10, 7"),
                generated.replace("10, 1", "30, 1"),
                generated.replace("10, 1", "0, 1"),
            ):
                with self.assertRaises(ValueError):
                    resources.storage_source(manifest, text, packed)

    def test_atomic_write_preserves_previous_value_on_replace_failure(self):
        with tempfile.TemporaryDirectory() as name:
            target = Path(name) / "output"
            target.write_bytes(b"previous")
            with (
                patch.object(Path, "replace", side_effect=OSError("Synthetic failure")),
                self.assertRaises(OSError),
            ):
                resources.atomic_write(target, b"next")
            self.assertEqual(target.read_bytes(), b"previous")
            self.assertFalse(target.with_name("output.tmp").exists())

    def test_cli_emits_only_resource_metadata(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.fixture(root)
            with (
                patch("sys.argv", ["pack", str(root)]),
                patch("builtins.print") as output,
            ):
                resources.main()
            self.assertEqual(json.loads(output.call_args.args[0])["resourceCount"], 13)


if __name__ == "__main__":
    unittest.main()
