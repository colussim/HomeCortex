# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import install_opengrep as installer


class ScannerInstallationTests(unittest.TestCase):
    def setUp(self):
        self.data = b"synthetic scanner binary"
        self.release = {
            "version": "1.33.1",
            "platforms": {
                "darwin-arm64": {
                    "url": "https://github.com/opengrep/opengrep/releases/download/v1.33.1/opengrep_osx_arm64",
                    "sha256": hashlib.sha256(self.data).hexdigest(),
                }
            },
        }

    def test_binary_is_verified_before_atomic_install_and_existing_binary_is_reused(
        self,
    ):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = self.data
        opener = Mock()
        opener.open.return_value = response
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(installer.urllib.request, "build_opener", return_value=opener),
        ):
            target = installer.install_release(
                self.release, Path(temporary), "Darwin", "arm64"
            )
            self.assertEqual(target.read_bytes(), self.data)
            self.assertEqual(target.stat().st_mode & 0o777, 0o700)
            installer.install_release(self.release, Path(temporary), "Darwin", "arm64")
            self.assertEqual(opener.open.call_count, 1)
            self.assertEqual(opener.open.call_args.kwargs["timeout"], 60)
            response.read.assert_called_once_with(installer.MAX_BINARY_BYTES + 1)

    def test_untrusted_urls_checksums_oversized_and_corrupt_payloads_are_rejected(self):
        for url, checksum in (
            ("http://github.com/binary", "a" * 64),
            ("https://example.invalid/binary", "a" * 64),
            ("https://user:synthetic@github.com/binary", "a" * 64),
            (self.release["platforms"]["darwin-arm64"]["url"], "invalid"),
            (
                "https://github.com/other/project/releases/download/v1.33.1/binary",
                "a" * 64,
            ),
            (
                self.release["platforms"]["darwin-arm64"]["url"] + "?unexpected=1",
                "a" * 64,
            ),
        ):
            release = copy.deepcopy(self.release)
            release["platforms"]["darwin-arm64"].update(url=url, sha256=checksum)
            with (
                tempfile.TemporaryDirectory() as temporary,
                self.assertRaises(ValueError),
            ):
                installer.install_release(release, Path(temporary), "Darwin", "arm64")
        for payload, limit in ((b"corrupted", 100), (b"too long", 7)):
            opener = Mock()
            response = opener.open.return_value.__enter__ = Mock()
            response.return_value.read.return_value = payload
            opener.open.return_value.__exit__ = Mock(return_value=False)
            with (
                tempfile.TemporaryDirectory() as temporary,
                patch.object(
                    installer.urllib.request, "build_opener", return_value=opener
                ),
                patch.object(installer, "MAX_BINARY_BYTES", limit),
                self.assertRaises(ValueError),
            ):
                installer.install_release(
                    self.release, Path(temporary), "Darwin", "arm64"
                )
            self.assertFalse((Path(temporary) / "opengrep").exists())

    def test_redirect_policy_rejects_plaintext(self):
        handler = installer.HTTPSRedirects()
        with self.assertRaises(ValueError):
            handler.redirect_request(
                None, None, 302, "Found", {}, "http://example.invalid/binary"
            )
        with patch.object(
            installer.urllib.request.HTTPRedirectHandler,
            "redirect_request",
            return_value="verified",
        ):
            self.assertEqual(
                handler.redirect_request(
                    None, None, 302, "Found", {}, "https://example.invalid/binary"
                ),
                "verified",
            )

    def test_command_uses_the_versioned_release_manifest(self):
        release = json.loads((installer.ROOT / ".opengrep/release.json").read_text())
        with (
            patch.object(sys, "argv", ["install_opengrep.py"]),
            patch.object(
                installer, "install_release", return_value=Path("synthetic")
            ) as install,
        ):
            installer.main()
        self.assertEqual(install.call_args.args[0], release)


if __name__ == "__main__":
    unittest.main()
