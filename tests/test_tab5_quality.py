# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import contextlib
import copy
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from scripts import tab5_quality as quality


class Tab5QualityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name).resolve()
        self.policy = json.loads(quality.POLICY.read_text())
        self.app = self.source / "firmware/components/demo.c"
        self.app.parent.mkdir(parents=True)
        self.app.write_text("int first;\nint second;\nint third;\nint fourth;\n")
        (self.source / "firmware/main").mkdir()
        self.sdkconfig = self.source / "firmware/sdkconfig"
        self.sdkconfig.write_text(
            "".join(
                name + "=y\n"
                for name in self.policy["compileSecurity"]["requiredEnabled"]
            )
        )
        native = self.source / "firmware/tests/example.c"
        native.parent.mkdir()
        native.write_text("int example;\n")
        self.files = [self.app, native]
        self.patch_text = "+++ b/firmware/components/demo.c\n@@ -1 +2,2 @@\n+int second;\n+int third;\n"
        self.changes = {str(self.app): {2, 3}}
        self.report: dict[str, Any] = {
            "statistics": {
                "total": {"sources": 1, "percentage": 0.1, "percentageTokens": 0.2}
            },
            "duplicates": [],
        }
        self.output = self.source / "evidence"
        self.output.mkdir()

    def clone(self, name=None, start=1, end=3, language="c"):
        side = {"name": str(name or self.app), "start": start, "end": end}
        return {"format": language, "firstFile": side, "secondFile": side.copy()}

    def fixture_report(self):
        directory = (quality.ROOT / self.policy["duplicationFixtures"]).resolve()
        return {
            "statistics": {"total": {"sources": 6}},
            "duplicates": [
                {
                    "format": suffix,
                    "firstFile": {
                        "name": str(directory / ("positive_first." + suffix))
                    },
                    "secondFile": {
                        "name": str(directory / ("positive_second." + suffix))
                    },
                }
                for suffix in ("c", "cpp")
            ],
        }

    def security_fixtures(self):
        return {
            "config_missing_tests": [],
            "config_missing_fixtests": [],
            "config_with_errors": [],
            "results": {
                self.policy["rules"]: {
                    "checks": {
                        rule: {
                            "passed": True,
                            "errors": [],
                            "matches": {
                                str(
                                    (
                                        quality.ROOT
                                        / self.policy["fixtures"]
                                        / ("c-safety." + suffix)
                                    ).resolve()
                                ): {"expected_lines": [1], "reported_lines": [1]}
                                for suffix in ("c", "cpp")
                            },
                        }
                        for rule in self.policy["classifications"]
                    }
                }
            },
        }

    def test_security_evidence_rejects_a_missing_native_fixture_language(self):
        report = self.security_fixtures()
        quality.qualify_security_fixtures(report, self.policy)
        check = next(iter(report["results"][self.policy["rules"]]["checks"].values()))
        check["matches"].pop(
            next(name for name in check["matches"] if name.endswith(".cpp"))
        )
        with self.assertRaises(ValueError):
            quality.qualify_security_fixtures(report, self.policy)

    def test_source_scope_rejects_missing_empty_and_external_symlinks(self):
        found = quality.sources(
            self.source, self.policy["applicationRoots"], self.policy["extensions"]
        )
        self.assertEqual(found, [self.app])
        self.assertEqual(len(quality.identity(found, self.source)), 1)
        for roots in (["missing"], ["firmware/main"]):
            with self.assertRaises(ValueError):
                quality.sources(self.source, roots, [".c"])
        with tempfile.TemporaryDirectory() as name:
            external = Path(name) / "outside.c"
            external.write_text("int external;\n")
            (self.app.parent / "link.c").symlink_to(external)
            with self.assertRaises(ValueError):
                quality.sources(self.source, ["firmware/components"], [".c"])

    def test_rules_have_classifications_and_both_fixture_languages(self):
        quality.validate_policy(self.policy)
        bad_policy = copy.deepcopy(self.policy)
        bad_policy["classifications"] = {}
        with self.assertRaises(ValueError):
            quality.validate_policy(bad_policy)
        document = {
            "rules": [
                {
                    "id": "fixture",
                    "languages": ["python"],
                    "metadata": {"classification": "synthetic"},
                }
            ]
        }
        bad_policy["classifications"] = {"fixture": "synthetic"}
        with (
            patch.object(quality.yaml, "safe_load", return_value=document),
            self.assertRaises(ValueError),
        ):
            quality.validate_policy(bad_policy)
        document["rules"][0]["languages"] = ["c", "cpp"]
        with (
            patch.object(quality.yaml, "safe_load", return_value=document),
            self.assertRaises(ValueError),
        ):
            quality.validate_policy(bad_policy)

    def test_compile_security_rejects_disabled_verification_and_missing_tls(self):
        quality.validate_compile_security(self.source, self.policy)
        original = self.sdkconfig.read_text()
        for forbidden in self.policy["compileSecurity"]["forbiddenEnabled"]:
            self.sdkconfig.write_text(original + forbidden + "=y\n")
            with self.assertRaises(ValueError):
                quality.validate_compile_security(self.source, self.policy)
        self.sdkconfig.write_text("")
        with self.assertRaises(ValueError):
            quality.validate_compile_security(self.source, self.policy)

    def test_patch_ranges_include_replacements_and_reject_empty_or_invalid_ranges(self):
        self.assertEqual(
            quality.changed_lines(self.patch_text, [self.app], self.source),
            self.changes,
        )
        one = self.patch_text.replace("+2,2", "+2")
        self.assertEqual(
            quality.changed_lines(one, [self.app], self.source), {str(self.app): {2}}
        )
        for text in (
            "",
            self.patch_text.replace("+2,2", "+99,2"),
            self.patch_text.replace("+2,2", "+0,0"),
        ):
            with self.assertRaises(ValueError):
                quality.changed_lines(text, [self.app], self.source)

    def test_duplication_counts_unique_changed_lines_and_keeps_overall_values(self):
        result = quality.duplication_metrics(self.report, self.changes)
        self.assertEqual(result["newLinesPercent"], 0)
        report = copy.deepcopy(self.report)
        report["duplicates"] = [self.clone(), self.clone(start=2, end=4)]
        result = quality.duplication_metrics(report, self.changes)
        self.assertEqual(result["newDuplicatedLines"], 2)
        self.assertEqual(result["newLinesPercent"], 100)
        self.assertEqual(result["overall"]["percentage"], 0.1)

    def test_duplication_rejects_missing_scope_invalid_statistics_and_clones(self):
        cases = []
        for source_count in (0, True, "1"):
            report = copy.deepcopy(self.report)
            report["statistics"]["total"]["sources"] = source_count
            cases.append(report)
        for value in (None, float("nan"), -1, 101, "0", True):
            report = copy.deepcopy(self.report)
            report["statistics"]["total"]["percentage"] = value
            cases.append(report)
        cases.append({**self.report, "duplicates": {}})
        for clone in (
            self.clone(language="python"),
            self.clone(name=self.source / "outside.c"),
            self.clone(start=True),
            self.clone(start=3, end=1),
            self.clone(end=99),
            self.clone(end="3"),
        ):
            cases.append({**self.report, "duplicates": [clone]})
        for report in cases:
            with (
                self.subTest(report=report),
                self.assertRaises((ValueError, TypeError)),
            ):
                quality.duplication_metrics(report, self.changes)
        with self.assertRaises(ValueError):
            quality.duplication_metrics(self.report, {})

    def test_duplication_fixture_scope_requires_positives_and_negative_separation(self):
        directory = (quality.ROOT / self.policy["duplicationFixtures"]).resolve()
        report = self.fixture_report()
        quality.qualify_duplication_fixtures(report, directory)
        for name in ("negative.c", "../outside.c"):
            invalid = copy.deepcopy(report)
            invalid["duplicates"][0]["firstFile"]["name"] = str(directory / name)
            with self.assertRaises(ValueError):
                quality.qualify_duplication_fixtures(invalid, directory)
        for key, value in (
            ("duplicates", []),
            ("statistics", {"total": {"sources": 0}}),
        ):
            with self.assertRaises(ValueError):
                quality.qualify_duplication_fixtures({**report, key: value}, directory)

    def test_command_records_success_failure_and_timeout(self):
        process = subprocess.CompletedProcess(["tool"], 0, "output", "diagnostic")
        with patch.object(quality.subprocess, "run", return_value=process):
            self.assertEqual(
                quality.execute(["tool"], self.output, "good", {}), "output"
            )
        self.assertEqual((self.output / "good.stderr").read_text(), "diagnostic")
        process.returncode = 2
        with (
            patch.object(quality.subprocess, "run", return_value=process),
            self.assertRaises(ValueError),
        ):
            quality.execute(["tool"], self.output, "bad", {})
        self.assertEqual(
            json.loads((self.output / "bad.execution.json").read_text())["exitCode"], 2
        )
        with (
            patch.object(
                quality.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired(["tool"], 300),
            ),
            self.assertRaises(ValueError),
        ):
            quality.execute(["tool"], self.output, "timeout", {})
        self.assertTrue((self.output / "timeout.timeout.json").is_file())

    def pipeline(self, failure=""):
        manifest: dict[str, Any] = {
            "baseline_version": "0.2.36",
            "patch_sha256": hashlib.sha256(self.patch_text.encode()).hexdigest(),
            "files": [
                {
                    "path": "firmware/components/demo.c",
                    "after_sha256": hashlib.sha256(self.app.read_bytes()).hexdigest(),
                }
            ],
        }
        if failure == "patch":
            manifest["patch_sha256"] = "changed"
        if failure == "source":
            manifest["files"][0]["after_sha256"] = "changed"

        def execute(arguments, directory, name, environment):
            responses = {
                "reference": "a" * 40,
                "manifest": json.dumps(manifest),
                "patch": self.patch_text,
                "opengrep-version": self.policy["scannerVersion"],
                "jscpd-version": "jscpd " + self.policy["duplicationVersion"],
                "security-fixtures": json.dumps(self.security_fixtures()),
                "security": json.dumps(
                    {
                        "results": [],
                        "errors": [],
                        "paths": {"scanned": list(map(str, self.files))},
                    }
                ),
            }
            if failure == "version" and name == "opengrep-version":
                return "wrong"
            if name.startswith("duplication"):
                target = directory / name
                target.mkdir(exist_ok=True)
                report = (
                    self.fixture_report()
                    if name == "duplication-fixtures"
                    else copy.deepcopy(self.report)
                )
                if failure == "threshold" and name == "duplication":
                    report["duplicates"] = [self.clone()]
                (target / "jscpd-report.json").write_text(json.dumps(report))
                if failure == "mutation" and name == "duplication":
                    self.app.write_text(self.app.read_text() + "int changed;\n")
                return ""
            return responses[name]

        return execute

    def test_complete_pipeline_keeps_snapshot_and_rejects_invalid_evidence(self):
        with patch.object(quality, "execute", side_effect=self.pipeline()):
            result = quality.qualify(self.source, "synthetic", self.output, self.policy)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["securityFiles"], 2)
        snapshot = json.loads((self.output / "snapshot.json").read_text())
        self.assertEqual(snapshot["sourceKind"], "external-working-tree-snapshot")
        self.assertEqual(snapshot["comparisonFirmwareVersion"], "0.2.36")
        for failure in ("patch", "source", "version", "threshold", "mutation"):
            with (
                self.subTest(failure=failure),
                patch.object(quality, "execute", side_effect=self.pipeline(failure)),
                self.assertRaises(ValueError),
            ):
                quality.qualify(self.source, "synthetic", self.output, self.policy)
        with (
            patch.object(quality, "execute", side_effect=self.pipeline()),
            patch.object(
                quality, "identity", side_effect=[{}, {}, {}, {"changed": "hash"}]
            ),
            self.assertRaises(ValueError),
        ):
            quality.qualify(self.source, "synthetic", self.output, self.policy)

    def test_main_retains_passed_incomplete_and_invalid_policy_runs(self):
        policy = self.source / "policy.json"
        policy.write_text(json.dumps(self.policy))
        for failure in (None, ValueError("Synthetic failure"), "invalid-policy"):
            if failure == "invalid-policy":
                policy.write_text("invalid JSON")
            with (
                patch.object(quality, "ROOT", self.source),
                patch.object(quality, "POLICY", policy),
                patch(
                    "sys.argv",
                    [
                        "quality",
                        "--source",
                        str(self.source),
                        "--reference",
                        "synthetic",
                    ],
                ),
                patch.object(
                    quality,
                    "qualify",
                    return_value={"status": "passed"},
                    side_effect=failure if isinstance(failure, Exception) else None,
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                status = quality.main()
            self.assertEqual(status, 0 if failure is None else 1)
        reports = list(
            (self.source / ".local/reports/tab5-c-quality/runs").glob("*/gate.json")
        )
        self.assertEqual(len(reports), 3)
        self.assertEqual(
            sum(
                json.loads(path.read_text())["status"] == "incomplete"
                for path in reports
            ),
            2,
        )


if __name__ == "__main__":
    unittest.main()
