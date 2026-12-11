# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import argparse
import hashlib
import importlib.metadata
import json
import math
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def enumerate_sources(policy: dict) -> tuple[list[Path], list[Path]]:
    application: set[Path] = set()
    for name in policy["sourceRoots"]:
        path = ROOT / name
        if not path.exists():
            raise ValueError("A required Python source root is missing.")
        application.update([path] if path.is_file() else path.rglob("*.py"))
    tests = [
        path
        for path in (ROOT / policy["testRoot"]).rglob("*.py")
        if not any(
            path.is_relative_to(ROOT / name) for name in policy["excludedFixtures"]
        )
    ]
    if not application or not tests:
        raise ValueError("The Python application or test scope is empty.")
    return sorted(application), sorted(tests)


def snapshot(paths: list[Path]) -> dict[str, str]:
    return {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(set(paths))
    }


def verification_inputs(application: list[Path], tests: list[Path]) -> list[Path]:
    files = (
        application
        + tests
        + [
            ROOT / name
            for name in (
                "Makefile",
                "pyproject.toml",
                "quality-gate.json",
                "requirements/python-quality.lock",
                "requirements/macos-arm64-py314.lock",
                "control-plane/web/package.json",
                "control-plane/web/package-lock.json",
            )
        ]
    )
    for directory in (
        ".opengrep",
        ".github/workflows",
        "tests/opengrep/python",
        "tests/testdata",
        "config",
        "backends/migrations",
    ):
        files += [
            path
            for path in (ROOT / directory).rglob("*")
            if path.is_file()
            and path.suffix not in (".pyc", ".pyo")
            and path.name != ".DS_Store"
        ]
    return files


def command(arguments: list[str], directory: Path, name: str) -> dict[str, Any]:
    started = datetime.now(UTC).isoformat()
    result: dict[str, Any] = {
        "arguments": arguments,
        "started": started,
        "status": "incomplete",
    }
    try:
        process = subprocess.run(
            arguments,
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        (directory / f"{name}.stdout").write_text(process.stdout)
        (directory / f"{name}.stderr").write_text(process.stderr)
        result.update(
            exitCode=process.returncode,
            status="passed" if process.returncode == 0 else "failed",
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        result["errorType"] = type(error).__name__
        if isinstance(error, subprocess.TimeoutExpired):
            for stream in ("stdout", "stderr"):
                value = getattr(error, stream) or b""
                text = (
                    value.decode(errors="replace")
                    if isinstance(value, bytes)
                    else value
                )
                (directory / f"{name}.{stream}").write_text(text)
    result["finished"] = datetime.now(UTC).isoformat()
    return result


def changed_lines(reference: str, paths: list[Path]) -> dict[str, set[int]]:
    changes = {}
    for path in paths:
        name = str(path.relative_to(ROOT))
        exists = subprocess.run(
            ["git", "cat-file", "-e", f"{reference}:{name}"],
            cwd=ROOT,
            capture_output=True,
            check=False,
        )
        if exists.returncode != 0:
            changes[name] = set(range(1, len(path.read_text().splitlines()) + 1))
            continue
        diff = subprocess.run(
            ["git", "diff", "--no-ext-diff", "--unified=0", reference, "--", name],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        lines: set[int] = set()
        for start, count in re.findall(
            r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", diff.stdout, re.MULTILINE
        ):
            lines.update(range(int(start), int(start) + (int(count) if count else 1)))
        changes[name] = lines
    return changes


def percentage(covered: int, total: int) -> float | None:
    return covered / total * 100 if total else None


def coverage_metrics(report: dict, changes: dict[str, set[int]]) -> dict[str, Any]:
    files = report.get("files")
    if not isinstance(files, dict) or not changes or set(files) != set(changes):
        raise ValueError(
            "Coverage evidence does not match the complete Python source scope."
        )
    counts = {"lines": [0, 0], "branches": [0, 0]}
    for name, changed in changes.items():
        data = files[name]
        for metric, executed_key, missing_key in (
            ("lines", "executed_lines", "missing_lines"),
            ("branches", "executed_branches", "missing_branches"),
        ):
            executed, missing = data[executed_key], data[missing_key]
            if not isinstance(executed, list) or not isinstance(missing, list):
                raise TypeError("Coverage line or branch evidence is invalid.")
            if metric == "lines":
                hit, absent = set(executed) & changed, set(missing) & changed
            else:
                hit = {tuple(edge) for edge in executed if edge[0] in changed}
                absent = {tuple(edge) for edge in missing if edge[0] in changed}
            if hit & absent:
                raise ValueError("Coverage evidence contains conflicting measurements.")
            counts[metric][0] += len(hit)
            counts[metric][1] += len(hit | absent)
    return {
        metric: {"covered": hit, "total": total, "percent": percentage(hit, total)}
        for metric, (hit, total) in counts.items()
    }


def duplication_metrics(report: dict, changes: dict[str, set[int]]) -> dict[str, Any]:
    statistics = report["statistics"]["total"]
    if (
        not changes
        or not isinstance(statistics.get("sources"), int)
        or statistics["sources"] <= 0
    ):
        raise ValueError("Duplication evidence has an empty applicable scope.")
    for key in ("percentage", "percentageTokens"):
        if not isinstance(statistics.get(key), (int, float)) or not math.isfinite(
            statistics[key]
        ):
            raise ValueError("Overall duplication measurements are invalid.")
    duplicated: dict[str, set[int]] = {name: set() for name in changes}
    clones = report.get("duplicates")
    if not isinstance(clones, list):
        raise TypeError("The duplication report is invalid.")
    for clone in clones:
        if clone.get("format") != "python":
            raise ValueError("A non Python clone is outside the declared scope.")
        for side in ("firstFile", "secondFile"):
            item = clone[side]
            name = str((ROOT / item["name"]).resolve().relative_to(ROOT))
            start, end = item["start"], item["end"]
            if (
                name not in changes
                or type(start) is not int
                or type(end) is not int
                or not 1 <= start <= end
            ):
                raise ValueError(
                    "A clone range is invalid or outside the declared scope."
                )
            duplicated[name].update(set(range(start, end + 1)) & changes[name])
    total = sum(len(lines) for lines in changes.values())
    count = sum(len(lines) for lines in duplicated.values())
    return {
        "newDuplicatedLines": count,
        "newLines": total,
        "newLinesPercent": percentage(count, total),
        "overall": statistics,
    }


def evaluate(
    executions: dict[str, dict], coverage: dict, duplication: dict, policy: dict
) -> tuple[str, list[str]]:
    problems = []
    incomplete = not executions or any(
        item.get("status") == "incomplete" for item in executions.values()
    )
    for name, execution in executions.items():
        if execution.get("status") != "passed":
            problems.append(f"Required check did not pass: {name}")
    for metric, threshold in (
        ("lines", "minimumNewLinesPercent"),
        ("branches", "minimumNewBranchesPercent"),
    ):
        value = coverage[metric]["percent"]
        if value is not None and (
            not math.isfinite(value) or value < policy["coverage"][threshold]
        ):
            problems.append(f"New Python {metric} coverage is below policy.")
    value = duplication["newLinesPercent"]
    if value is not None and (
        not math.isfinite(value)
        or value > policy["duplication"]["maximumNewLinesPercent"]
    ):
        problems.append("New Python duplication exceeds policy.")
    return (
        "incomplete" if incomplete else "failed" if problems else "passed"
    ), problems


def verify_analyzers(directory: Path, python: str, detector: str) -> dict[str, dict]:
    fixtures = directory / "analyzer-fixtures"
    fixtures.mkdir()
    header = "# Author: Emmanuel COLUSSI\n# Copyright (c) 2026 Emmanuel COLUSSI\n# SPDX-License-Identifier: MIT\n"
    samples = {
        "lint_bad.py": header + "missing_qualification_symbol()\n",
        "lint_good.py": header + "value = 1\n",
        "clone_a.py": header
        + "def calculate(values):\n    total = 0\n    count = 0\n    for value in values:\n        if value > 0:\n            total += value * value\n            count += 1\n        else:\n            total -= value * 2\n            count += 2\n    return total / max(count, 1)\n",
        "unique.py": header
        + "def collect_words(text):\n    result = {}\n    words = text.split()\n    while words:\n        selected = words.pop().strip().lower()\n        if selected.isalpha():\n            result[selected] = len(selected)\n        elif selected.isdigit():\n            result[selected] = -len(selected)\n    return sorted(result.items(), reverse=True)\n",
    }
    samples["clone_b.py"] = samples["clone_a.py"]
    for name, content in samples.items():
        (fixtures / name).write_text(content)
    results = {}
    for suffix in ("bad", "good"):
        name = "ruff-" + suffix
        results[name] = command(
            [
                python,
                "-m",
                "ruff",
                "check",
                "--output-format",
                "json",
                "--no-respect-gitignore",
                str(fixtures / f"lint_{suffix}.py"),
            ],
            directory,
            name,
        )
        alerts = json.loads((directory / f"{name}.stdout").read_text())
        if (
            results[name].get("exitCode") != (1 if suffix == "bad" else 0)
            or (suffix == "bad" and not any(item["code"] == "F821" for item in alerts))
            or (suffix == "good" and alerts)
        ):
            raise ValueError("Ruff did not qualify its positive and negative fixtures.")
        name = "mypy-" + suffix
        text = "value: str = 1" if suffix == "bad" else 'value: str = "verified"'
        results[name] = command(
            [python, "-m", "mypy", "--config-file", "pyproject.toml", "-c", text],
            directory,
            name,
        )
        output = (directory / f"{name}.stdout").read_text()
        if results[name].get("exitCode") != (1 if suffix == "bad" else 0) or (
            suffix == "bad" and "[assignment]" not in output
        ):
            raise ValueError("Mypy did not qualify its positive and negative fixtures.")
    results["duplication-fixtures"] = command(
        [
            detector,
            str(fixtures / "clone_a.py"),
            str(fixtures / "clone_b.py"),
            str(fixtures / "unique.py"),
            "--no-gitignore",
            "--format",
            "python",
            "--mode",
            "strict",
            "--min-tokens",
            "50",
            "--min-lines",
            "5",
            "--reporters",
            "json",
            "--output",
            str(fixtures / "duplication"),
        ],
        directory,
        "duplication-fixtures",
    )
    report = json.loads((fixtures / "duplication/jscpd-report.json").read_text())
    matches = report["duplicates"]
    if (
        results["duplication-fixtures"].get("exitCode") != 0
        or report["statistics"]["total"]["sources"] != 3
        or not matches
    ):
        raise ValueError("The Python duplication fixture scope did not qualify.")
    for match in matches:
        names = {Path(match[side]["name"]).name for side in ("firstFile", "secondFile")}
        if names != {"clone_a.py", "clone_b.py"}:
            raise ValueError(
                "The negative Python duplication fixture produced a clone."
            )
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("reference")
    args = parser.parse_args()
    policy = json.loads((ROOT / "quality-gate.json").read_text())["python"]
    directory = (
        ROOT
        / policy["evidence"]["directory"]
        / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8])
    )
    directory.mkdir(parents=True)
    outcome: dict[str, Any] = {
        "profile": policy["profile"],
        "status": "incomplete",
        "publication": "disabled",
    }
    try:
        if sys.prefix == sys.base_prefix or sys.version_info[:2] != (3, 14):
            raise ValueError("An isolated Python 3.14 environment is required.")
        for package in ("ruff", "mypy", "coverage"):
            if importlib.metadata.version(package) != policy["tools"][package]:
                raise ValueError("A Python analyzer version differs from policy.")
        application, tests = enumerate_sources(policy)
        inputs = verification_inputs(application, tests)
        identity = snapshot(inputs)
        reference = subprocess.run(
            [
                "git",
                "rev-parse",
                "--verify",
                "--end-of-options",
                f"{args.reference}^{{commit}}",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        outcome.update(
            sourceKind="working-tree-snapshot",
            reference=reference,
            files=identity,
            pythonVersion=sys.version,
            policy=policy,
        )
        changes = changed_lines(reference, application)
        (directory / "changed-lines.json").write_text(
            json.dumps(
                {name: sorted(lines) for name, lines in changes.items()}, indent=2
            )
            + "\n"
        )
        python = sys.executable
        sources = [str(path.relative_to(ROOT)) for path in application]
        lint_sources = sources + [str(path.relative_to(ROOT)) for path in tests]
        detector = ROOT / "control-plane/web/node_modules/.bin/jscpd"
        version = subprocess.run(
            [str(detector), "--version"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if version != "jscpd " + policy["tools"]["jscpd"]:
            raise ValueError("The pinned duplication detector is required.")
        outcome["analyzerFixtures"] = verify_analyzers(directory, python, str(detector))
        commands = {
            "syntax": [python, "-m", "compileall", "-q", *sources],
            "lint": [
                python,
                "-m",
                "ruff",
                "check",
                "--output-format",
                "json",
                *lint_sources,
            ],
            "types": [
                python,
                "-m",
                "mypy",
                "--config-file",
                "pyproject.toml",
                *sources,
            ],
            "tests": [
                python,
                "-m",
                "coverage",
                "run",
                "--branch",
                f"--data-file={directory / '.coverage'}",
                "--include=server.py,backends/*.py,services/*.py,transport/*.py,scripts/*.py",
                "-m",
                "unittest",
                "discover",
                "-s",
                "tests",
                "-p",
                "test_*.py",
            ],
            "coverage": [
                python,
                "-m",
                "coverage",
                "json",
                f"--data-file={directory / '.coverage'}",
                "-o",
                str(directory / "coverage.json"),
                *sources,
            ],
            "duplication": [
                str(detector),
                *sources,
                "--absolute",
                "--no-gitignore",
                "--format",
                "python",
                "--mode",
                policy["duplication"]["mode"],
                "--min-tokens",
                str(policy["duplication"]["minimumTokens"]),
                "--min-lines",
                str(policy["duplication"]["minimumLines"]),
                "--reporters",
                "json",
                "--output",
                str(directory / "duplication"),
            ],
            "security-fixtures": [python, "scripts/check-python-sast.py", "--test"],
            "security": [python, "scripts/check-python-sast.py"],
        }
        executions = {}
        for name, arguments in commands.items():
            executions[name] = command(arguments, directory, name)
            print(f"{name}: {executions[name]['status']}", flush=True)
        outcome["executions"] = executions
        if (
            executions["coverage"]["status"] != "passed"
            or executions["duplication"]["status"] != "passed"
        ):
            raise ValueError("Required measurement evidence is missing or invalid.")
        coverage_report = json.loads((directory / "coverage.json").read_text())
        coverage = coverage_metrics(coverage_report, changes)
        duplication = duplication_metrics(
            json.loads((directory / "duplication/jscpd-report.json").read_text()),
            changes,
        )
        outcome.update(
            newCoverage=coverage,
            overallCoverage=coverage_report["totals"],
            duplication=duplication,
        )
        print("New Python coverage:", json.dumps(coverage, sort_keys=True), flush=True)
        print(
            "New Python duplicated lines:", duplication["newLinesPercent"], flush=True
        )
        if snapshot(verification_inputs(*enumerate_sources(policy))) != identity:
            raise ValueError("The Python source snapshot changed during qualification.")
        outcome["status"], outcome["problems"] = evaluate(
            executions, coverage, duplication, policy
        )
        for problem in outcome["problems"]:
            print("Gate requirement:", problem, flush=True)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
        importlib.metadata.PackageNotFoundError,
    ) as error:
        outcome["errorType"] = type(error).__name__
        outcome["error"] = str(error)
    finally:
        (directory / "result.json").write_text(json.dumps(outcome, indent=2) + "\n")
    print(
        f"Python qualification: {outcome['status']}. Evidence: {directory.relative_to(ROOT)}"
    )
    return 0 if outcome["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
