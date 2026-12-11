# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import contextlib
import copy
import importlib.metadata
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import python_quality as quality


class PythonQualityTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads((quality.ROOT / "quality-gate.json").read_text())[
            "python"
        ]
        self.coverage = {
            "files": {
                "source.py": {
                    "executed_lines": [1, 2],
                    "missing_lines": [3],
                    "executed_branches": [[2, 3]],
                    "missing_branches": [[2, -1]],
                }
            }
        }
        self.duplication = {
            "statistics": {
                "total": {
                    "sources": 2,
                    "percentage": 10.0,
                    "percentageTokens": 9.0,
                }
            },
            "duplicates": [
                {
                    "format": "python",
                    "firstFile": {"name": "source.py", "start": 1, "end": 3},
                    "secondFile": {"name": "other.py", "start": 2, "end": 4},
                }
            ],
        }

    def test_coverage_counts_only_changed_executable_lines_and_branch_origins(self):
        measured = quality.coverage_metrics(self.coverage, {"source.py": {2, 3, 4}})
        self.assertEqual(measured["lines"], {"covered": 1, "total": 2, "percent": 50.0})
        self.assertEqual(
            measured["branches"], {"covered": 1, "total": 2, "percent": 50.0}
        )
        unchanged = quality.coverage_metrics(self.coverage, {"source.py": {4}})
        self.assertIsNone(unchanged["lines"]["percent"])
        for changes in ({}, {"missing.py": {1}}):
            with self.assertRaises((ValueError, TypeError)):
                quality.coverage_metrics(self.coverage, changes)
        invalid = copy.deepcopy(self.coverage)
        invalid["files"]["source.py"]["missing_lines"] = [1]
        with self.assertRaises((ValueError, TypeError)):
            quality.coverage_metrics(invalid, {"source.py": {1}})
        invalid["files"]["source.py"]["missing_lines"] = None
        with self.assertRaises((ValueError, TypeError)):
            quality.coverage_metrics(invalid, {"source.py": {1}})

    def test_duplication_merges_overlapping_clones_and_retains_overall_measurements(
        self,
    ):
        changes = {"source.py": {1, 3, 4}, "other.py": {4, 5}}
        report = copy.deepcopy(self.duplication)
        report["duplicates"] *= 2
        measured = quality.duplication_metrics(report, changes)
        self.assertEqual(measured["newDuplicatedLines"], 3)
        self.assertEqual(measured["newLinesPercent"], 60)
        self.assertEqual(measured["overall"], self.duplication["statistics"]["total"])
        self.assertIsNone(
            quality.duplication_metrics(
                {**report, "duplicates": []}, {"source.py": set()}
            )["newLinesPercent"]
        )
        for mutate in (
            lambda r: r["statistics"]["total"].update(sources=0),
            lambda r: r["statistics"]["total"].update(percentage=float("nan")),
            lambda r: r.update(duplicates=None),
            lambda r: r["duplicates"][0].update(format="javascript"),
            lambda r: r["duplicates"][0]["firstFile"].update(name="outside.py"),
            lambda r: r["duplicates"][0]["firstFile"].update(start=0),
        ):
            invalid = copy.deepcopy(self.duplication)
            mutate(invalid)
            with self.assertRaises((ValueError, TypeError)):
                quality.duplication_metrics(invalid, changes)

    def test_thresholds_are_inclusive_and_failed_or_incomplete_prerequisites_cannot_pass(
        self,
    ):
        executions = {"tests": {"status": "passed"}}
        coverage = {metric: {"percent": 80.0} for metric in ("lines", "branches")}
        duplication = {"newLinesPercent": 3.0}
        self.assertEqual(
            quality.evaluate(executions, coverage, duplication, self.policy),
            ("passed", []),
        )
        for metric in ("lines", "branches"):
            bad = copy.deepcopy(coverage)
            bad[metric]["percent"] = 79.99
            self.assertEqual(
                quality.evaluate(executions, bad, duplication, self.policy)[0], "failed"
            )
        self.assertEqual(
            quality.evaluate(
                executions, coverage, {"newLinesPercent": 3.01}, self.policy
            )[0],
            "failed",
        )
        for state in ("failed", "incomplete"):
            self.assertEqual(
                quality.evaluate(
                    {"tests": {"status": state}}, coverage, duplication, self.policy
                )[0],
                state,
            )
        self.assertEqual(
            quality.evaluate({}, coverage, duplication, self.policy)[0], "incomplete"
        )

    def test_diff_uses_committed_git_ranges_and_treats_untracked_source_as_new(self):
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(quality, "ROOT", Path(temporary)),
        ):
            root = Path(temporary)
            path = root / "source.py"
            path.write_text("first\nsecond\nthird\n")
            new = root / "new.py"
            new.write_text("one\ntwo\n")
            replies = [
                subprocess.CompletedProcess([], 0),
                subprocess.CompletedProcess([], 0, "@@ -1 +1,2 @@\n@@ -3 +4,0 @@\n"),
                subprocess.CompletedProcess([], 128),
            ]
            with patch.object(quality.subprocess, "run", side_effect=replies):
                result = quality.changed_lines("reference", [path, new])
            self.assertEqual(result, {"source.py": {1, 2}, "new.py": {1, 2}})
            before = quality.snapshot([path])
            path.write_text("changed\n")
            self.assertNotEqual(before, quality.snapshot([path]))

    def test_scope_retains_application_and_tests_but_separates_insecure_rule_fixtures(
        self,
    ):
        application, tests = quality.enumerate_sources(self.policy)
        self.assertIn(quality.ROOT / "server.py", application)
        self.assertIn(Path(__file__).resolve(), tests)
        self.assertFalse(any("opengrep" in path.parts for path in tests))
        for roots in ([], ["missing-synthetic-root"]):
            with self.assertRaises((ValueError, TypeError)):
                quality.enumerate_sources({**self.policy, "sourceRoots": roots})

    def test_source_identity_separates_desktop_metadata_from_configuration(self):
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(quality, "ROOT", Path(temporary)),
        ):
            configuration = Path(temporary) / "config"
            configuration.mkdir()
            (configuration / "fixture.yaml").write_text("synthetic: true\n")
            (configuration / ".DS_Store").write_bytes(b"synthetic desktop metadata")
            (configuration / "generated.pyc").write_bytes(b"synthetic bytecode")
            inputs = quality.verification_inputs([], [])
            self.assertIn(configuration / "fixture.yaml", inputs)
            self.assertNotIn(configuration / ".DS_Store", inputs)
            self.assertNotIn(configuration / "generated.pyc", inputs)

    def test_process_failures_and_timeouts_retain_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for code in (0, 1):
                with patch.object(
                    quality.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], code, "out", "err"),
                ):
                    result = quality.command(["synthetic"], directory, "probe")
                self.assertEqual(result["status"], "passed" if code == 0 else "failed")
                self.assertEqual((directory / "probe.stdout").read_text(), "out")
            for error in (
                FileNotFoundError(),
                subprocess.TimeoutExpired(
                    "synthetic", 600, output=b"partial", stderr="partial error"
                ),
            ):
                with patch.object(quality.subprocess, "run", side_effect=error):
                    self.assertEqual(
                        quality.command(["synthetic"], directory, "probe")["status"],
                        "incomplete",
                    )
            self.assertEqual((directory / "probe.stderr").read_text(), "partial error")

    def test_native_fixture_qualification_rejects_missed_and_false_positive_cases(self):
        for mode in (
            "passed",
            "missed-lint",
            "false-lint",
            "missed-types",
            "empty-duplicates",
            "false-duplicates",
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)

                def fixture_command(arguments, directory, name, mode=mode):
                    bad = name.endswith("bad")
                    if name.startswith("ruff"):
                        alerts = [{"code": "F821"}] if bad else []
                        if mode == "missed-lint" and bad:
                            alerts = []
                        if mode == "false-lint" and not bad:
                            alerts = [{"code": "F821"}]
                        (directory / f"{name}.stdout").write_text(json.dumps(alerts))
                    elif name.startswith("mypy"):
                        output = (
                            "[assignment]"
                            if bad and mode != "missed-types"
                            else "Success"
                        )
                        (directory / f"{name}.stdout").write_text(output)
                    else:
                        report = {
                            "statistics": {"total": {"sources": 3}},
                            "duplicates": [],
                        }
                        if mode != "empty-duplicates":
                            report["duplicates"] = [
                                {
                                    "firstFile": {"name": "clone_a.py"},
                                    "secondFile": {
                                        "name": "unique.py"
                                        if mode == "false-duplicates"
                                        else "clone_b.py"
                                    },
                                }
                            ]
                        target = directory / "analyzer-fixtures/duplication"
                        target.mkdir()
                        (target / "jscpd-report.json").write_text(json.dumps(report))
                    return {"exitCode": 1 if bad else 0}

                with patch.object(quality, "command", side_effect=fixture_command):
                    if mode == "passed":
                        self.assertEqual(
                            len(
                                quality.verify_analyzers(
                                    directory, "synthetic-python", "synthetic-detector"
                                )
                            ),
                            5,
                        )
                    else:
                        with self.assertRaises(ValueError):
                            quality.verify_analyzers(
                                directory, "synthetic-python", "synthetic-detector"
                            )

    def test_driver_preserves_distinct_results_and_rejects_source_drift(self):
        for mode in (
            "passed",
            "lint-failed",
            "measurement-failed",
            "changed",
            "wrong-version",
            "missing-version",
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                for name in (
                    "server.py",
                    "tests/test_unit.py",
                    "Makefile",
                    ".gitignore",
                    "pyproject.toml",
                    "requirements/python-quality.lock",
                    "requirements/macos-arm64-py314.lock",
                    "control-plane/web/package.json",
                    "control-plane/web/package-lock.json",
                ):
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("synthetic = True\n")
                (root / "quality-gate.json").write_text(
                    json.dumps({"python": self.policy})
                )

                def run_command(arguments, directory, name, mode=mode, root=root):
                    if name == "coverage":
                        report = {
                            "files": {
                                "server.py": {
                                    "executed_lines": [1],
                                    "missing_lines": [],
                                    "executed_branches": [],
                                    "missing_branches": [],
                                }
                            },
                            "totals": {"percent_covered": 100},
                        }
                        (directory / "coverage.json").write_text(json.dumps(report))
                    if name == "duplication":
                        path = directory / "duplication"
                        path.mkdir()
                        (path / "jscpd-report.json").write_text(
                            json.dumps(
                                {
                                    "statistics": {
                                        "total": {
                                            "sources": 1,
                                            "percentage": 0,
                                            "percentageTokens": 0,
                                        }
                                    },
                                    "duplicates": [],
                                }
                            )
                        )
                    if name == "security" and mode == "changed":
                        (root / "server.py").write_text("synthetic = False\n")
                    failed = (mode == "lint-failed" and name == "lint") or (
                        mode == "measurement-failed" and name == "coverage"
                    )
                    return {"status": "failed" if failed else "passed"}

                with (
                    patch.object(quality, "ROOT", root),
                    patch.object(
                        quality,
                        "enumerate_sources",
                        return_value=(
                            [root / "server.py"],
                            [root / "tests/test_unit.py"],
                        ),
                    ),
                    patch.object(
                        quality, "changed_lines", return_value={"server.py": {1}}
                    ),
                    patch.object(quality, "command", side_effect=run_command),
                    patch.object(quality, "verify_analyzers", return_value={}),
                    patch.object(quality.sys, "argv", ["python_quality.py", "HEAD"]),
                    patch.object(
                        quality.subprocess,
                        "run",
                        side_effect=[
                            subprocess.CompletedProcess([], 0, "resolved-revision\n"),
                            subprocess.CompletedProcess([], 0, "jscpd 5.4.3\n"),
                        ],
                    ),
                    patch.object(
                        quality.importlib.metadata,
                        "version",
                        side_effect=(
                            importlib.metadata.PackageNotFoundError("synthetic")
                            if mode == "missing-version"
                            else (
                                lambda package, mode=mode: (
                                    "0"
                                    if mode == "wrong-version"
                                    else self.policy["tools"][package]
                                )
                            )
                        ),
                    ),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    result = quality.main()
                evidence = next(
                    root.glob(".local/reports/python-quality/runs/*/result.json")
                )
                outcome = json.loads(evidence.read_text())
                self.assertEqual(result, 0 if mode == "passed" else 1)
                self.assertEqual(
                    outcome["status"],
                    "passed"
                    if mode == "passed"
                    else "failed"
                    if mode == "lint-failed"
                    else "incomplete",
                )


if __name__ == "__main__":
    unittest.main()
