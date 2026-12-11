# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Validate launchd configuration without starting or stopping services."""

import importlib.util
import json
import os
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "macos_boot", Path(__file__).parents[1] / "scripts/prepare-macos-boot.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class BootJobsTests(unittest.TestCase):
    def test_compatibility_link_is_readable_without_relaxing_private_file_modes(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source, runtime = base / "legacy", base / "homecortex"
            source.mkdir()
            shell = (
                "umask 077\nsource=$1\nruntime=$2\n"
                + module.MIGRATION
                + '\nprintf private > "$runtime/private-test"\n'
            )
            subprocess.run(
                ["/bin/sh", "-c", shell, "migration", str(source), str(runtime)],
                check=True,
            )
            self.assertEqual(os.readlink(source), str(runtime))
            self.assertEqual(source.lstat().st_mode & 0o444, 0o444)
            self.assertEqual((runtime / "private-test").stat().st_mode & 0o777, 0o600)

    def test_install_runner_preserves_a_failing_installer_exit_code(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            sudo = base / "sudo-test"
            sudo.write_text(
                '#!/bin/sh\n# Author: Emmanuel COLUSSI\nif [ "$1" = -v ]; then exit 0; fi\nshift\nexec "$@"\n'
            )
            sudo.chmod(0o700)
            installer = base / "install-as-root.sh"
            installer.write_text(
                "#!/bin/sh\n# Author: Emmanuel COLUSSI\necho 'Synthetic installer failure'\nexit 7\n"
            )
            runner = base / "run-install.sh"
            runner.write_text(module.INSTALL_RUNNER.replace("/usr/bin/sudo", str(sudo)))
            result = subprocess.run(
                ["/bin/bash", str(runner)], capture_output=True, text=True, check=False
            )
            self.assertEqual(result.returncode, 7)
            receipt = json.loads((base / "install-last.json").read_text())
            self.assertEqual(receipt["exit_code"], 7)
            self.assertEqual(receipt["phase"], "installation")
            self.assertIn(
                "Synthetic installer failure", Path(receipt["log"]).read_text()
            )

    def test_authentication_failure_replaces_a_stale_success_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            sudo = base / "sudo-test"
            sudo.write_text("#!/bin/sh\n# Author: Emmanuel COLUSSI\nexit 1\n")
            sudo.chmod(0o700)
            (base / "install-last.json").write_text('{"exit_code": 0}')
            runner = base / "run-install.sh"
            runner.write_text(module.INSTALL_RUNNER.replace("/usr/bin/sudo", str(sudo)))
            result = subprocess.run(
                ["/bin/bash", str(runner)], capture_output=True, text=True, check=False
            )
            self.assertEqual(result.returncode, 1)
            receipt = json.loads((base / "install-last.json").read_text())
            self.assertEqual(receipt["exit_code"], 1)
            self.assertEqual(receipt["phase"], "authentication")

    def test_preparation_with_quoted_paths_does_not_move_the_runtime(self):
        with tempfile.TemporaryDirectory(prefix="homecortex boot '") as temporary:
            base = Path(temporary)
            source, target, output = base / "legacy", base / "homecortex", base / "plan"
            (source / "venv/bin").mkdir(parents=True)
            (source / "server.py").write_text("# Existing runtime\n")
            (source / "venv/bin/python3").touch()
            account = SimpleNamespace(pw_uid=501, pw_gid=20, pw_dir=str(base / "home"))
            with patch.object(module.pwd, "getpwnam", return_value=account):
                module.prepare(
                    target, output, "manu", "127.0.0.1", None, None, migrate_from=source
                )
            self.assertTrue(source.is_dir())
            self.assertFalse(target.exists())
            core = plistlib.loads((output / "io.homecortex.core.plist").read_bytes())
            self.assertEqual(core["WorkingDirectory"], str(target))
            subprocess.run(
                ["/bin/sh", "-n", str(output / "install-as-root.sh")], check=True
            )
            subprocess.run(
                ["/bin/sh", "-n", str(output / "start-core-service.sh")], check=True
            )
            subprocess.run(
                ["/bin/bash", "-n", str(output / "run-install.sh")], check=True
            )

    def test_migration_refuses_an_existing_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            target = base / "existing"
            target.mkdir()
            account = SimpleNamespace(pw_uid=501, pw_gid=20, pw_dir=str(base / "home"))
            with (
                patch.object(module.pwd, "getpwnam", return_value=account),
                self.assertRaises(ValueError),
            ):
                module.prepare(
                    target,
                    base / "plan",
                    "manu",
                    "127.0.0.1",
                    None,
                    None,
                    migrate_from=base / "legacy",
                )

    def test_lan_requires_tls(self):
        with self.assertRaises(ValueError):
            module.validate_bind("0.0.0.0", None, None)

    def test_tls_pair_must_be_complete(self):
        with self.assertRaises(ValueError):
            module.validate_bind("127.0.0.1", Path("certificate.pem"), None)

    def test_existing_http_needs_an_explicit_exception(self):
        module.validate_bind("0.0.0.0", None, None, existing_http=True)
        with self.assertRaises(ValueError):
            module.validate_bind("0.0.0.0", None, None)

    def test_both_jobs_run_as_the_user_with_the_correct_model_home(self):
        jobs = module.jobs(
            Path("/usr/local/homecortex"),
            Path("/Users/manu"),
            "manu",
            "127.0.0.1",
            None,
            None,
        )
        for job in jobs.values():
            parsed = plistlib.loads(plistlib.dumps(job))
            self.assertEqual(parsed["UserName"], "manu")
            self.assertEqual(parsed["EnvironmentVariables"]["HOME"], "/Users/manu")
            self.assertTrue(parsed["KeepAlive"])
        core = jobs["io.homecortex.core.plist"]
        self.assertEqual(core["WorkingDirectory"], "/usr/local/homecortex")
        self.assertIn(
            "/usr/local/homecortex/venv/bin/python3", core["ProgramArguments"]
        )

    def test_tls_arguments_preserve_paths_with_spaces(self):
        jobs = module.jobs(
            Path("/usr/local/homecortex"),
            Path("/Users/manu"),
            "manu",
            "0.0.0.0",
            Path("/certs/my certificate.pem"),
            Path("/certs/my key.pem"),
        )
        args = jobs["io.homecortex.core.plist"]["ProgramArguments"]
        self.assertEqual(
            args[-4:],
            [
                "--ssl-certfile",
                "/certs/my certificate.pem",
                "--ssl-keyfile",
                "/certs/my key.pem",
            ],
        )


if __name__ == "__main__":
    unittest.main()
