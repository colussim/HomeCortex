# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import argparse
import hashlib
import importlib.util
import json
import math
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "satellite/tab5/quality-policy.json"
SPEC = importlib.util.spec_from_file_location(
    "tab5_sast_validation", ROOT / "scripts/check-python-sast.py"
)
assert SPEC is not None and SPEC.loader is not None
SAST = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SAST)


def sources(source: Path, roots: list[str], extensions: list[str]) -> list[Path]:
    files = set()
    for name in roots:
        directory = source / name
        if not directory.is_dir():
            raise ValueError("A declared firmware source root is missing.")
        for path in directory.rglob("*"):
            if path.is_file() and path.suffix in extensions:
                if not path.resolve().is_relative_to(source):
                    raise ValueError("A firmware source escapes the declared tree.")
                files.add(path.resolve())
    if not files:
        raise ValueError("The declared firmware source scope is empty.")
    return sorted(files)


def identity(files: list[Path], root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(set(files))
    }


def validate_policy(policy: dict) -> None:
    SAST.validate_environment(policy)
    rules = yaml.safe_load((ROOT / policy["rules"]).read_text())["rules"]
    mappings = {rule["id"]: rule["metadata"]["classification"] for rule in rules}
    if len(mappings) != len(rules) or mappings != policy["classifications"]:
        raise ValueError("Native rule classifications differ from the policy.")
    if any(rule["languages"] != ["c", "cpp"] for rule in rules):
        raise ValueError("Every native rule must cover C and C++.")
    for suffix in ("c", "cpp"):
        text = (ROOT / policy["fixtures"] / ("c-safety." + suffix)).read_text()
        for rule in mappings:
            if any(f"// {marker}: {rule}\n" not in text for marker in ("ok", "ruleid")):
                raise ValueError(
                    "Every native rule needs positive and negative fixtures."
                )


def validate_compile_security(source: Path, policy: dict) -> None:
    text = (source / "firmware/sdkconfig").read_text()
    enabled = set(re.findall(r"^(CONFIG_[A-Z0-9_]+)=y$", text, re.MULTILINE))
    required = set(policy["compileSecurity"]["requiredEnabled"])
    forbidden = set(policy["compileSecurity"]["forbiddenEnabled"])
    if not required.issubset(enabled) or forbidden & enabled:
        raise ValueError("The firmware TLS build configuration violates the policy.")


def qualify_security_fixtures(report: dict, policy: dict) -> None:
    SAST.qualify_fixtures(report, 0, policy)
    expected = {
        (ROOT / policy["fixtures"] / ("c-safety." + suffix)).resolve()
        for suffix in ("c", "cpp")
    }
    for check in report["results"][policy["rules"]]["checks"].values():
        actual = {Path(name).resolve() for name in check["matches"]}
        if actual != expected:
            raise ValueError(
                "Both native fixture languages must have complete evidence."
            )


def changed_lines(
    patch: str, application: list[Path], source: Path
) -> dict[str, set[int]]:
    changes: dict[str, set[int]] = {str(path): set() for path in application}
    current = ""
    for line in patch.splitlines():
        if line.startswith("+++ b/"):
            current = str((source / line[6:]).resolve())
        match = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
        if match and current in changes:
            start = int(match[1])
            count = int(match[2] or "1")
            changes[current].update(range(start, start + count))
    if not any(changes.values()):
        raise ValueError("The committed patch has no changed application lines.")
    for path, lines in changes.items():
        if any(
            line < 1 or line > len(Path(path).read_text().splitlines())
            for line in lines
        ):
            raise ValueError("A committed patch range is outside the source file.")
    return changes


def duplication_metrics(report: dict, changes: dict[str, set[int]]) -> dict[str, Any]:
    statistics = report["statistics"]["total"]
    if type(statistics.get("sources")) is not int or statistics["sources"] <= 0:
        raise ValueError("The duplication scope is empty or invalid.")
    for key in ("percentage", "percentageTokens"):
        value = statistics.get(key)
        if (
            type(value) not in (int, float)
            or not math.isfinite(value)
            or not 0 <= value <= 100
        ):
            raise ValueError("The duplication statistics are invalid.")
    duplicates = report.get("duplicates")
    if not isinstance(duplicates, list):
        raise TypeError("The duplication clone report is invalid.")
    cloned: dict[str, set[int]] = {name: set() for name in changes}
    for clone in duplicates:
        if clone.get("format") not in ("c", "cpp"):
            raise ValueError("A clone is outside the native language scope.")
        for side in ("firstFile", "secondFile"):
            item = clone[side]
            name = str(Path(item["name"]).resolve())
            start, end = item["start"], item["end"]
            if (
                name not in changes
                or type(start) is not int
                or type(end) is not int
                or not 1 <= start <= end <= len(Path(name).read_text().splitlines())
            ):
                raise ValueError(
                    "A clone range is invalid or outside application scope."
                )
            cloned[name].update(set(range(start, end + 1)) & changes[name])
    total = sum(len(lines) for lines in changes.values())
    if total <= 0:
        raise ValueError("The native change denominator is empty.")
    count = sum(len(lines) for lines in cloned.values())
    return {
        "newLines": total,
        "newDuplicatedLines": count,
        "newLinesPercent": count * 100 / total,
        "overall": statistics,
    }


def qualify_duplication_fixtures(report: dict, directory: Path) -> None:
    pairs = set()
    for clone in report["duplicates"]:
        names = {
            Path(clone[side]["name"]).resolve() for side in ("firstFile", "secondFile")
        }
        if any(
            path.parent != directory or path.name.startswith("negative")
            for path in names
        ):
            raise ValueError("The negative duplication fixture produced a clone.")
        pairs.add((clone["format"], frozenset(path.name for path in names)))
    expected = {
        (suffix, frozenset(("positive_first." + suffix, "positive_second." + suffix)))
        for suffix in ("c", "cpp")
    }
    if pairs != expected or report["statistics"]["total"]["sources"] != 6:
        raise ValueError("The native duplication fixtures did not qualify.")


def execute(arguments: list[str], directory: Path, name: str, environment: dict) -> str:
    try:
        result = SAST.execute(arguments, directory, name, environment)
    except subprocess.TimeoutExpired as error:
        (directory / (name + ".timeout.json")).write_text(
            json.dumps({"timeoutSeconds": 300})
        )
        raise ValueError("A native qualification command timed out.") from error
    (directory / (name + ".execution.json")).write_text(
        json.dumps({"arguments": arguments, "exitCode": result.returncode}, indent=2)
        + "\n"
    )
    if result.returncode != 0:
        raise ValueError("Native qualification command failed: " + name)
    return result.stdout


def qualify(source: Path, reference: str, directory: Path, policy: dict) -> dict:
    validate_policy(policy)
    validate_compile_security(source, policy)
    environment = SAST.scanner_environment(directory)
    environment["JSCPD_NO_TIPS"] = "1"

    def run(arguments: list[str], name: str) -> str:
        return execute(arguments, directory, name, environment)

    revision = run(["git", "rev-parse", reference + "^{commit}"], "reference").strip()
    manifest = json.loads(
        run(["git", "show", revision + ":" + policy["referenceManifest"]], "manifest")
    )
    patch = run(["git", "show", revision + ":" + policy["referencePatch"]], "patch")
    if hashlib.sha256(patch.encode()).hexdigest() != manifest["patch_sha256"]:
        raise ValueError("The committed correction patch identity is invalid.")
    for item in manifest["files"]:
        path = (source / item["path"]).resolve()
        if (
            not path.is_relative_to(source)
            or hashlib.sha256(path.read_bytes()).hexdigest() != item["after_sha256"]
        ):
            raise ValueError(
                "The firmware differs from the archived correction source."
            )
    application = sources(source, policy["applicationRoots"], policy["extensions"])
    tests = sources(source, policy["testRoots"], policy["extensions"])
    files = sorted(set(application + tests))
    configuration = [source / "firmware/sdkconfig"]
    before = identity(files + configuration, source)
    inputs = [
        POLICY,
        Path(__file__).resolve(),
        ROOT / policy["rules"],
        ROOT / "control-plane/web/package-lock.json",
        ROOT / "quality-gate.json",
        ROOT / "Makefile",
        ROOT / "scripts/check-python-sast.py",
        ROOT / "tests/test_tab5_quality.py",
        ROOT / ".opengrep/release.json",
        ROOT / "requirements/python-quality.lock",
        ROOT / "requirements/macos-arm64-py314.lock",
    ]
    for name in (policy["fixtures"], policy["duplicationFixtures"]):
        inputs.extend(path for path in (ROOT / name).rglob("*") if path.is_file())
    tooling = identity(inputs, ROOT)
    (directory / "snapshot.json").write_text(
        json.dumps(
            {
                "sourceKind": "external-working-tree-snapshot",
                "comparisonArchiveRevision": revision,
                "comparisonFirmwareVersion": manifest["baseline_version"],
                "files": before,
                "tooling": tooling,
                "applicationFiles": len(application),
                "testFiles": len(tests),
            },
            indent=2,
        )
        + "\n"
    )
    scanner = "opengrep"
    detector = str(ROOT / "control-plane/web/node_modules/.bin/jscpd")
    for arguments, version in (
        ([scanner, "--version"], policy["scannerVersion"]),
        ([detector, "--version"], "jscpd " + policy["duplicationVersion"]),
    ):
        if run(arguments, arguments[0].split("/")[-1] + "-version").strip() != version:
            raise ValueError("A native analyzer version differs from the policy.")
    fixtures = json.loads(
        run(
            [
                scanner,
                "test",
                "--strict",
                "--json",
                "--config",
                str(Path(policy["rules"]).parent),
                policy["fixtures"],
            ],
            "security-fixtures",
        )
    )
    qualify_security_fixtures(fixtures, policy)
    scan = json.loads(
        run(
            [
                scanner,
                "scan",
                "--strict",
                "--json",
                "--disable-nosem",
                "--disable-version-check",
                "--config",
                policy["rules"],
                *map(str, files),
            ],
            "security",
        )
    )
    SAST.qualify_scan(scan, 0, files)
    duplication = policy["duplication"]
    flags = [
        "--absolute",
        "--no-gitignore",
        "--format",
        duplication["formats"],
        "--formats-exts",
        duplication["formatExtensions"],
        "--mode",
        duplication["mode"],
        "--min-tokens",
        str(duplication["minimumTokens"]),
        "--min-lines",
        str(duplication["minimumLines"]),
        "--reporters",
        "json",
    ]
    fixture_directory = (ROOT / policy["duplicationFixtures"]).resolve()
    for paths, name in (
        ([fixture_directory], "duplication-fixtures"),
        (application, "duplication"),
    ):
        run(
            [detector, *map(str, paths), *flags, "--output", str(directory / name)],
            name,
        )
    fixture_report = json.loads(
        (directory / "duplication-fixtures/jscpd-report.json").read_text()
    )
    qualify_duplication_fixtures(fixture_report, fixture_directory)
    report = json.loads((directory / "duplication/jscpd-report.json").read_text())
    metrics = duplication_metrics(report, changed_lines(patch, application, source))
    if metrics["newLinesPercent"] > duplication["maximumNewLinesPercent"]:
        raise ValueError("New native duplication exceeds the recorded policy.")
    if (
        identity(files + configuration, source) != before
        or identity(inputs, ROOT) != tooling
    ):
        raise ValueError("The native source or verification snapshot changed.")
    return {
        "status": "passed",
        "scope": "C and C++ security and duplication",
        "comparisonArchiveRevision": revision,
        "sourceKind": "external-working-tree-snapshot",
        "securityFiles": len(files),
        "securityFindings": len(scan["results"]),
        "securityErrors": len(scan["errors"]),
        "rules": len(policy["classifications"]),
        "duplication": metrics,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--reference", required=True)
    options = parser.parse_args()
    run = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    directory = (ROOT / ".local/reports/tab5-c-quality/runs" / run).resolve()
    directory.mkdir(parents=True)
    result = {"status": "incomplete", "profile": "tab5-c-security-and-duplication"}
    try:
        policy = json.loads(POLICY.read_text())
        result.update(
            qualify(options.source.resolve(), options.reference, directory, policy)
        )
    except (ValueError, TypeError, KeyError, OSError, yaml.YAMLError) as error:
        result["error"] = str(error)
    (directory / "gate.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"status": result["status"], "evidence": str(directory)}))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
