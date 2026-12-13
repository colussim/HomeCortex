# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import yaml

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / ".opengrep/python/profile.json"


def validate_environment(policy: dict) -> None:
    if sys.prefix == sys.base_prefix:
        raise ValueError("An isolated Python environment is required.")
    if list(sys.version_info[:2]) != policy["pythonVersion"]:
        raise ValueError("The configured Python release is required.")
    if yaml.__version__ != policy["yamlVersion"]:
        raise ValueError("The locked PyYAML release is required.")
    lock = (ROOT / "requirements/macos-arm64-py314.lock").read_text().splitlines()
    if f"PyYAML=={policy['yamlVersion']}" not in lock:
        raise ValueError(
            "The rule verifier dependency does not match the platform lock."
        )


def validate_rules(policy: dict) -> None:
    document = yaml.safe_load((ROOT / policy["rules"]).read_text())
    rules = document["rules"]
    mappings = {rule["id"]: rule["metadata"]["classification"] for rule in rules}
    if len(mappings) != len(rules) or mappings != policy["classifications"]:
        raise ValueError("Rule classifications do not match the recorded policy.")
    if any(rule["languages"] != ["python"] for rule in rules):
        raise ValueError("Only Python rules belong in this profile.")
    fixtures = "\n".join(
        path.read_text() for path in (ROOT / policy["fixtures"]).glob("*.py")
    )
    for rule_id in mappings:
        if any(
            f"# {marker}: {rule_id}\n" not in fixtures for marker in ("ok", "ruleid")
        ):
            raise ValueError("Every rule requires positive and negative fixtures.")


def source_files(policy: dict) -> list[Path]:
    files: set[Path] = set()
    fixtures = (ROOT / policy["fixtures"]).resolve()
    for name in policy["sourceRoots"]:
        path = ROOT / name
        if not path.exists():
            raise ValueError("A declared source root is missing.")
        candidates = [path] if path.is_file() else path.rglob("*.py")
        files.update(item for item in candidates if not item.is_relative_to(fixtures))
    if not files:
        raise ValueError("The declared Python source scope is empty.")
    return sorted(files)


def source_identity(paths: list[Path]) -> dict[str, str]:
    return {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths
    }


def evidence_files(policy: dict, files: list[Path]) -> list[Path]:
    return sorted(
        set(
            files
            + [
                POLICY,
                ROOT / policy["rules"],
                ROOT / "Makefile",
                ROOT / "requirements/macos-arm64-py314.lock",
            ]
            + list((ROOT / policy["fixtures"]).glob("*.py"))
        )
    )


def qualify_scan(report: dict, status: int, expected: list[Path]) -> None:
    if status != 0:
        raise ValueError("The scanner did not complete successfully.")
    if not isinstance(report, dict):
        raise TypeError("The scanner report is invalid.")
    if not isinstance(report.get("results"), list) or not isinstance(
        report.get("errors"), list
    ):
        raise TypeError("The scanner results or errors are invalid.")
    if report["errors"]:
        raise ValueError("The scanner reported errors.")
    paths = report.get("paths")
    if not isinstance(paths, dict):
        raise TypeError("The scanner paths are invalid.")
    scanned = paths.get("scanned")
    if not isinstance(scanned, list) or not scanned or not expected:
        raise ValueError("The applicable scan scope is empty.")
    if not all(isinstance(name, str) for name in scanned):
        raise ValueError("The scanned paths are invalid.")
    if not {path.resolve() for path in expected}.issubset(
        {(ROOT / name).resolve() for name in scanned}
    ):
        raise ValueError("The scanner skipped declared Python sources.")
    if report["results"]:
        raise ValueError(
            "Security findings require review, including ignored findings."
        )


def qualify_fixtures(report: dict, status: int, policy: dict) -> None:
    if status != 0 or not isinstance(report, dict):
        raise ValueError("OpenGrep rule fixtures did not complete successfully.")
    if any(
        report.get(key) != []
        for key in (
            "config_missing_tests",
            "config_missing_fixtests",
            "config_with_errors",
        )
    ):
        raise ValueError("Rule fixture configuration is missing or invalid.")
    results = report.get("results")
    if not isinstance(results, dict) or set(results) != {policy["rules"]}:
        raise ValueError("The rule fixture scope is invalid.")
    if not isinstance(results[policy["rules"]], dict):
        raise TypeError("The rule fixture results are invalid.")
    checks = results[policy["rules"]].get("checks", {})
    if not isinstance(checks, dict) or set(checks) != set(policy["classifications"]):
        raise ValueError("Not every configured rule has fixture evidence.")
    for check in checks.values():
        if (
            not isinstance(check, dict)
            or check.get("passed") is not True
            or check.get("errors") != []
            or not isinstance(check.get("matches"), dict)
            or not check.get("matches")
        ):
            raise ValueError("A rule fixture failed or did not execute.")
        for match in check["matches"].values():
            if not isinstance(match, dict):
                raise TypeError("The rule fixture match is invalid.")
            expected = match.get("expected_lines")
            if (
                not isinstance(expected, list)
                or not expected
                or not all(type(line) is int and line > 0 for line in expected)
                or expected != match.get("reported_lines")
            ):
                raise ValueError(
                    "Rule fixture matches differ from the annotated expectations."
                )


def execute(
    arguments: list[str], directory: Path, name: str, environment: dict
) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            arguments,
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        for stream in ("stdout", "stderr"):
            value = getattr(error, stream) or b""
            text = value.decode(errors="replace") if isinstance(value, bytes) else value
            (directory / f"{name}.{stream}").write_text(text)
        raise
    (directory / f"{name}.stdout").write_text(result.stdout)
    (directory / f"{name}.stderr").write_text(result.stderr)
    return result


def scanner_environment(directory: Path) -> dict[str, str]:
    return {
        **os.environ,
        "SEMGREP_LOG_FILE": str(directory / "scanner.log"),
        "SEMGREP_SETTINGS_FILE": str(directory / "settings.yml"),
        "SEMGREP_SEND_METRICS": "off",
        "SEMGREP_ENABLE_VERSION_CHECK": "0",
        "OPENGREP_ENABLE_VERSION_CHECK": "0",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true")
    options = parser.parse_args()
    policy = json.loads(POLICY.read_text())
    run = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    directory = ROOT / policy["evidence"]["directory"] / run
    directory.mkdir(parents=True)
    outcome = {
        "profile": policy["profile"],
        "mode": "fixtures" if options.test else "scan",
        "status": "incomplete",
    }
    environment = scanner_environment(directory)
    try:
        validate_environment(policy)
        validate_rules(policy)
        files = source_files(policy)
        inputs = evidence_files(policy, files)
        identity = source_identity(inputs)
        revision = execute(
            ["git", "rev-parse", "HEAD"], directory, "reference", environment
        )
        if revision.returncode != 0:
            raise ValueError("The explicit comparison revision could not be recorded.")
        outcome.update(
            {
                "sourceKind": "working-tree-snapshot",
                "comparisonRevision": revision.stdout.strip(),
                "files": identity,
                "pythonVersion": sys.version.split()[0],
                "yamlVersion": yaml.__version__,
                "scannerVersion": policy["scannerVersion"],
                "scopeCount": len(files),
            }
        )
        (directory / "policy.json").write_text(json.dumps(policy, indent=2) + "\n")
        (directory / "rules.yml").write_bytes((ROOT / policy["rules"]).read_bytes())
        version = execute(["opengrep", "--version"], directory, "version", environment)
        if (
            version.returncode != 0
            or version.stdout.strip() != policy["scannerVersion"]
        ):
            raise ValueError("The pinned OpenGrep release is required.")
        if options.test:
            arguments = [
                "test",
                "--strict",
                "--json",
                "--config",
                str(Path(policy["rules"]).parent),
                policy["fixtures"],
            ]
        else:
            arguments = [
                "scan",
                "--strict",
                "--json",
                "--disable-nosem",
                "--disable-version-check",
                "--config",
                policy["rules"],
                *[str(path.relative_to(ROOT)) for path in files],
            ]
        result = execute(["opengrep", *arguments], directory, "scanner", environment)
        outcome["scannerExitCode"] = result.returncode
        if options.test:
            qualify_fixtures(json.loads(result.stdout), result.returncode, policy)
        else:
            qualify_scan(json.loads(result.stdout), result.returncode, files)
        if source_identity(evidence_files(policy, source_files(policy))) != identity:
            raise ValueError("The declared source changed during execution.")
        outcome["status"] = "passed"
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
        yaml.YAMLError,
    ) as error:
        outcome["error"] = str(error)
    finally:
        (directory / "result.json").write_text(json.dumps(outcome, indent=2) + "\n")
    print(
        f"Python security {outcome['mode']}: {outcome['status']}. Evidence: {directory.relative_to(ROOT)}"
    )
    return 0 if outcome["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
