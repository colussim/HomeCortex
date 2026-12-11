# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import contextlib
import copy
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "python_sast", ROOT / "scripts/check-python-sast.py"
)
SAST = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SAST)


class PythonSastTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads(SAST.POLICY.read_text())
        self.expected = [ROOT / "server.py"]
        self.report = {"results": [], "errors": [], "paths": {"scanned": ["server.py"]}}
        self.fixture_report = {
            "results": {
                self.policy["rules"]: {
                    "checks": {
                        rule: {
                            "passed": True,
                            "errors": [],
                            "matches": {
                                "synthetic.py": {
                                    "expected_lines": [5],
                                    "reported_lines": [5],
                                }
                            },
                        }
                        for rule in self.policy["classifications"]
                    }
                }
            },
            "config_missing_tests": [],
            "config_missing_fixtests": [],
            "config_with_errors": [],
        }

    def test_fixture_evidence_requires_every_rule_and_actual_matches(self):
        SAST.qualify_fixtures(self.fixture_report, 0, self.policy)
        cases = [
            None,
            {},
            {**self.fixture_report, "config_missing_tests": ["synthetic"]},
            {**self.fixture_report, "results": {}},
            {**self.fixture_report, "results": {self.policy["rules"]: {"checks": {}}}},
        ]
        for failed_check in (
            None,
            {"passed": False},
            {"passed": True, "errors": [], "matches": {}},
            {
                "passed": True,
                "errors": [],
                "matches": {
                    "synthetic.py": {"expected_lines": [5], "reported_lines": []}
                },
            },
        ):
            invalid = copy.deepcopy(self.fixture_report)
            invalid["results"][self.policy["rules"]]["checks"][
                "python.no-dynamic-code"
            ] = failed_check
            cases.append(invalid)
        for match in (
            None,
            {"expected_lines": "5", "reported_lines": "5"},
            {"expected_lines": [True], "reported_lines": [True]},
        ):
            invalid = copy.deepcopy(self.fixture_report)
            invalid["results"][self.policy["rules"]]["checks"][
                "python.no-dynamic-code"
            ]["matches"]["synthetic.py"] = match
            cases.append(invalid)
        for report in cases:
            with (
                self.subTest(report=report),
                self.assertRaises((ValueError, TypeError)),
            ):
                SAST.qualify_fixtures(report, 0, self.policy)
        with self.assertRaises(ValueError):
            SAST.qualify_fixtures(self.fixture_report, 2, self.policy)

    def test_accepts_complete_scan_and_rejects_missing_or_invalid_evidence(self):
        SAST.qualify_scan(self.report, 0, self.expected)
        cases = [
            (self.report, 2, self.expected),
            (None, 0, self.expected),
            ({}, 0, self.expected),
            (
                {**self.report, "errors": [{"message": "Synthetic parse error"}]},
                0,
                self.expected,
            ),
            ({**self.report, "paths": None}, 0, self.expected),
            ({**self.report, "paths": {}}, 0, self.expected),
            ({**self.report, "paths": {"scanned": []}}, 0, self.expected),
            ({**self.report, "paths": {"scanned": [None]}}, 0, self.expected),
            (
                {**self.report, "paths": {"scanned": ["services/config_loader.py"]}},
                0,
                self.expected,
            ),
            ({**self.report, "results": [{"check_id": "synthetic"}]}, 0, self.expected),
            (
                {**self.report, "results": [{"extra": {"is_ignored": True}}]},
                0,
                self.expected,
            ),
            (self.report, 0, []),
        ]
        for report, status, expected in cases:
            with (
                self.subTest(report=report, status=status),
                self.assertRaises((ValueError, TypeError)),
            ):
                SAST.qualify_scan(report, status, expected)

    def test_requires_isolation_and_locked_dependencies(self):
        SAST.validate_environment(self.policy)
        for attribute, value in (
            ("prefix", SAST.sys.base_prefix),
            ("version_info", (3, 13)),
        ):
            with (
                self.subTest(attribute=attribute),
                patch.object(SAST.sys, attribute, value),
                self.assertRaises(ValueError),
            ):
                SAST.validate_environment(self.policy)
        with (
            patch.object(SAST.yaml, "__version__", "0.0.0"),
            self.assertRaises(ValueError),
        ):
            SAST.validate_environment(self.policy)

    def test_policy_maps_rules_and_source_scope_excludes_only_rule_fixtures(self):
        SAST.validate_rules(self.policy)
        invalid = copy.deepcopy(self.policy)
        invalid["classifications"]["python.no-dynamic-code"] = (
            "incorrect-classification"
        )
        with self.assertRaises(ValueError):
            SAST.validate_rules(invalid)
        files = SAST.source_files(self.policy)
        self.assertIn(ROOT / "server.py", files)
        self.assertIn(Path(__file__).resolve(), files)
        self.assertFalse(
            any(path.is_relative_to(ROOT / self.policy["fixtures"]) for path in files)
        )
        for roots in ([], ["missing-synthetic-root"]):
            with self.subTest(roots=roots), self.assertRaises(ValueError):
                SAST.source_files({**self.policy, "sourceRoots": roots})
        rules = {
            "rules": [
                {
                    "id": "test",
                    "languages": ["javascript"],
                    "metadata": {"classification": "alert"},
                }
            ]
        }
        with (
            patch.object(SAST.yaml, "safe_load", return_value=rules),
            self.assertRaises(ValueError),
        ):
            SAST.validate_rules({**self.policy, "classifications": {"test": "alert"}})

    def test_execution_retains_both_output_streams_and_bounded_process_options(self):
        result = subprocess.CompletedProcess(
            ["synthetic"], 2, "synthetic output", "synthetic error"
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(SAST.subprocess, "run", return_value=result) as run,
        ):
            path = Path(directory)
            self.assertEqual(SAST.execute(["synthetic"], path, "probe", {}), result)
            self.assertEqual((path / "probe.stdout").read_text(), result.stdout)
            self.assertEqual((path / "probe.stderr").read_text(), result.stderr)
            self.assertEqual(run.call_args.kwargs["timeout"], 300)
            self.assertFalse(run.call_args.kwargs["check"])

    def test_timeout_retains_partial_scanner_output(self):
        error = subprocess.TimeoutExpired(
            "synthetic", 300, output=b"partial", stderr="partial error"
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(SAST.subprocess, "run", side_effect=error),
        ):
            path = Path(directory)
            with self.assertRaises(subprocess.TimeoutExpired):
                SAST.execute(["synthetic"], path, "probe", {})
            self.assertEqual((path / "probe.stdout").read_text(), "partial")
            self.assertEqual((path / "probe.stderr").read_text(), "partial error")

    def test_main_retains_distinct_success_and_failure_evidence_without_network(self):
        modes = (
            "scan",
            "fixtures",
            "scanner-failure",
            "version-failure",
            "missing-tool",
            "invalid-report",
            "changed-source",
            "revision-failure",
        )
        for mode in modes:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "server.py").write_text("synthetic = True\n")
                (root / "Makefile").write_text("synthetic\n")
                (root / "requirements").mkdir()
                (root / "requirements/macos-arm64-py314.lock").write_text(
                    "PyYAML==6.0.3\n"
                )
                rule = root / self.policy["rules"]
                rule.parent.mkdir(parents=True)
                rule.write_bytes((ROOT / self.policy["rules"]).read_bytes())
                fixture = root / self.policy["fixtures"] / "synthetic.py"
                fixture.parent.mkdir(parents=True)
                fixture.write_bytes(
                    (ROOT / self.policy["fixtures"] / "python-safety.py").read_bytes()
                )
                policy_path = root / ".opengrep/python/profile.json"
                policy = {**self.policy, "sourceRoots": ["server.py"]}
                policy_path.write_text(json.dumps(policy))

                def fake_execute(
                    arguments, directory, name, environment, mode=mode, root=root
                ):
                    self.assertEqual(environment["SEMGREP_SEND_METRICS"], "off")
                    if name == "reference":
                        return subprocess.CompletedProcess(
                            arguments,
                            1 if mode == "revision-failure" else 0,
                            "synthetic-revision\n",
                            "",
                        )
                    if name == "version":
                        if mode == "missing-tool":
                            raise FileNotFoundError("Synthetic missing executable")
                        return subprocess.CompletedProcess(
                            arguments,
                            0,
                            "0.0.0" if mode == "version-failure" else "1.33.1",
                            "",
                        )
                    if mode == "changed-source":
                        (root / "server.py").write_text("synthetic = False\n")
                    status = 2 if mode == "scanner-failure" else 0
                    report = self.fixture_report if mode == "fixtures" else self.report
                    stdout = (
                        "invalid" if mode == "invalid-report" else json.dumps(report)
                    )
                    return subprocess.CompletedProcess(arguments, status, stdout, "")

                arguments = (
                    ["check-python-sast.py", "--test"]
                    if mode == "fixtures"
                    else ["check-python-sast.py"]
                )
                with (
                    patch.object(SAST, "ROOT", root),
                    patch.object(SAST, "POLICY", policy_path),
                    patch.object(SAST, "execute", side_effect=fake_execute),
                    patch.object(SAST.sys, "argv", arguments),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    result = SAST.main()
                    second_result = SAST.main() if mode == "scan" else None
                outcomes = list(
                    root.glob(".local/reports/python-security/runs/*/result.json")
                )
                self.assertEqual(len(outcomes), 2 if mode == "scan" else 1)
                evidence = json.loads(outcomes[0].read_text())
                self.assertEqual(result, 0 if mode in {"scan", "fixtures"} else 1)
                self.assertEqual(
                    evidence["status"], "passed" if result == 0 else "incomplete"
                )
                if result == 0:
                    self.assertEqual(evidence["sourceKind"], "working-tree-snapshot")
                    self.assertEqual(
                        evidence["comparisonRevision"], "synthetic-revision"
                    )
                    self.assertIn("server.py", evidence["files"])
                if second_result is not None:
                    self.assertEqual(second_result, 0)


if __name__ == "__main__":
    unittest.main()
