# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import json
import os
import ssl
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import tab5_ota as ota


class Tab5OtaTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.image = bytearray(8192)
        self.image[0] = 0xE9
        struct.pack_into("<I", self.image, 32, 0xABCD5432)
        self.image[48:53] = b"0.3.1"
        self.image[80:89] = b"kira_tab5"
        self.image[-4096:-4094] = b"\xe7\x02"
        self.image_path = self.root / "candidate.bin"
        self.image_path.write_bytes(self.image)
        self.resource = self.root / "resources.json"
        self.resource.write_text(json.dumps({"sha256": "0" * 64}))
        self.bundle = self.root / "bundle"
        self.metadata = ota.create_bundle(self.image_path, self.resource, self.bundle)
        self.token = self.root / "token"
        self.token.write_text("a" * 64 + "\n")
        self.token.chmod(0o600)
        self.configuration = self.root / "device.json"
        self.settings = {
            "url": "https://192.0.2.1:8444",
            "token_file": str(self.token),
            "certificate_file": "synthetic.pem",
        }
        self.configuration.write_text(json.dumps(self.settings))
        self.before = {
            "version": "0.3.0",
            "boot_validated": True,
            "assets_sha256": "0" * 64,
            "slot_capacity": 0x540000,
            "running_slot": "ota_1",
        }
        self.after = self.before | {
            "version": "0.3.1",
            "build_id": self.metadata["build_id"],
            "running_slot": "ota_0",
        }

    def device(self):
        with patch.object(ota.ssl, "create_default_context") as context:
            device = ota.Device(self.configuration)
            context.assert_called_once_with(cafile="synthetic.pem")
            self.assertEqual(
                context.return_value.minimum_version, ssl.TLSVersion.TLSv1_2
            )
        return device

    def test_signed_image_identity_and_invalid_headers(self):
        self.assertEqual(
            ota.image_identity(bytes(self.image)),
            {
                key: value
                for key, value in self.metadata.items()
                if key not in ("format_version", "assets_sha256")
            },
        )
        for offset, value in (
            (0, 0),
            (32, 0),
            (48, ord("x")),
            (80, ord("x")),
            (4096, 0),
        ):
            with self.subTest(offset=offset):
                changed = bytearray(self.image)
                changed[offset] = value
                with self.assertRaises(ValueError):
                    ota.image_identity(bytes(changed))
        for image in (
            b"",
            b"x" * (ota.MAXIMUM_IMAGE_BYTES + 1),
            bytes(self.image) + b"x",
        ):
            with self.assertRaises(ValueError):
                ota.image_identity(image)

    def test_bundle_integrity_resources_bounds_and_format(self):
        self.assertEqual(
            ota.load_bundle(self.bundle), (bytes(self.image), self.metadata)
        )
        manifest = self.bundle / "manifest.json"
        for changed in (
            self.metadata | {"image_sha256": "f" * 64},
            self.metadata | {"format_version": 2},
            self.metadata | {"assets_sha256": "bad"},
        ):
            manifest.write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                ota.load_bundle(self.bundle)
        manifest.write_text(" " * 4097)
        with self.assertRaises(ValueError):
            ota.load_bundle(self.bundle)
        self.resource.write_text('{"sha256":"bad"}')
        with self.assertRaises(ValueError):
            ota.create_bundle(self.image_path, self.resource, self.root / "invalid")

    def test_bootstrap_metadata_has_two_valid_entries_and_sdk_crc(self):
        data = ota.bootstrap_metadata()
        self.assertEqual(len(data), 8192)
        for offset, sequence in ((0, 1), (4096, 2)):
            self.assertEqual(struct.unpack_from("<I", data, offset)[0], sequence)
            self.assertEqual(struct.unpack_from("<I", data, offset + 24)[0], 2)
            self.assertEqual(
                struct.unpack_from("<I", data, offset + 28)[0],
                ota.binascii.crc32(struct.pack("<I", sequence), 0xFFFFFFFF),
            )
            self.assertEqual(data[offset + 32 : offset + 4096], b"\xff" * 4064)

    def test_token_permissions_type_format_and_symlink(self):
        self.assertEqual(ota.read_token(self.token), "a" * 64)
        self.token.chmod(0o640)
        with self.assertRaises(ValueError):
            ota.read_token(self.token)
        self.token.chmod(0o600)
        for content in ("x" * 64, "a" * 64 + " " * 80, "a" * 63, "a" * 64 + " "):
            self.token.write_text(content)
            with self.assertRaises(ValueError):
                ota.read_token(self.token)
        link = self.root / "link"
        link.symlink_to(self.token)
        with self.assertRaises(OSError):
            ota.read_token(link)
        with (
            patch.object(ota.os, "getuid", return_value=os.getuid() + 1),
            self.assertRaises(ValueError),
        ):
            ota.read_token(self.token)

    def test_device_requires_https_origin_and_verified_tls(self):
        for url in (
            "http://192.0.2.1",
            "https://user:secret@example.com",
            "https://example.com/path",
            "https://example.com?x=1",
            "https://example.com/#x",
            "https://",
        ):
            self.configuration.write_text(json.dumps(self.settings | {"url": url}))
            with self.assertRaises(ValueError):
                ota.Device(self.configuration)
        self.configuration.write_text(json.dumps(self.settings))
        self.device()

    def test_transport_headers_response_bounds_errors_and_cleanup(self):
        device = self.device()
        with patch.object(ota.http.client, "HTTPSConnection") as factory:
            connection = factory.return_value
            response = connection.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"version":"0.3.0"}'
            self.assertEqual(device.request(), {"version": "0.3.0"})
            factory.assert_called_with(
                "192.0.2.1", 8444, timeout=30, context=device.context
            )
            connection.close.assert_called()
            chunks = []

            def capture_upload(method, path, payload, headers):
                self.assertEqual(method, "POST")
                self.assertEqual(path, "/api/firmware")
                self.assertEqual(int(headers["Content-Length"]), len(self.image))
                chunks.extend(payload)

            connection.request.side_effect = capture_upload
            response.status = 202
            response.read.return_value = b'{"restarting":true}'
            self.assertEqual(
                device.request(bytes(self.image), self.metadata), {"restarting": True}
            )
            self.assertEqual(b"".join(chunks), bytes(self.image))
            self.assertTrue(all(len(chunk) <= 4096 for chunk in chunks))
            connection.request.side_effect = None
            arguments = connection.request.call_args.args
            self.assertEqual(arguments[:2], ("POST", "/api/firmware"))
            self.assertEqual(arguments[3]["Origin"], self.settings["url"])
            self.assertEqual(arguments[3]["X-Kira-Assets-SHA256"], "0" * 64)
            with self.assertRaises(ValueError):
                device.request(b"image")
            for code, body, error in (
                (401, b"{}", ValueError),
                (200, b"x" * 4097, ValueError),
                (200, b"[]", TypeError),
                (200, b"invalid", ValueError),
            ):
                response.status, response.read.return_value = code, body
                with self.assertRaises(error):
                    device.request()
            connection.request.side_effect = OSError("synthetic outage")
            with self.assertRaises(OSError):
                device.request()
            connection.close.assert_called()

    def test_install_checks_compatibility_before_sending_and_confirms_slot(self):
        device = self.device()
        for changed in (
            {"version": "bad"},
            {"version": "0.3.1"},
            {"boot_validated": False},
            {"updating": True},
            {"assets_sha256": "f" * 64},
            {"slot_capacity": 1},
        ):
            with patch.object(
                device, "request", return_value=self.before | changed
            ) as request:
                with self.assertRaises(ValueError):
                    device.install(self.bundle)
                self.assertEqual(request.call_count, 1)
        with (
            patch.object(
                device,
                "request",
                side_effect=[
                    self.before,
                    {},
                    OSError(),
                    self.after | {"boot_validated": False},
                    self.after,
                ],
            ) as request,
            patch.object(ota.time, "sleep"),
        ):
            self.assertEqual(device.install(self.bundle), self.after)
            self.assertEqual(request.call_count, 5)
        with (
            patch.object(device, "request", side_effect=[self.before, {}]),
            patch.object(ota.time, "monotonic", side_effect=[0, 181]),
            self.assertRaises(TimeoutError),
        ):
            device.install(self.bundle)

    def test_command_status_and_install(self):
        for arguments in (
            ["--device", str(self.configuration)],
            ["--device", str(self.configuration), "--bundle", str(self.bundle)],
        ):
            with (
                patch.object(ota, "Device") as device,
                patch("sys.argv", ["tab5_ota.py", *arguments]),
                patch("builtins.print") as output,
            ):
                device.return_value.request.return_value = {}
                device.return_value.install.return_value = {}
                ota.main()
                output.assert_called_once_with("{}")
                self.assertEqual(
                    device.return_value.install.called, "--bundle" in arguments
                )


if __name__ == "__main__":
    unittest.main()
