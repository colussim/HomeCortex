#!/usr/bin/env python3
# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Profile a fresh legacy application process using synthetic inputs only."""

import argparse
import asyncio
import contextlib
import cProfile
import hashlib
import inspect
import io
import json
import math
import os
import pstats
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, cast
from unittest.mock import patch


class ProfileStatistics(Protocol):
    stats: dict[tuple[str, int, str], tuple[int, int, float, float, dict]]


def numeric_metrics(raw):
    """Export only allowlisted numeric inference counters, never model text."""
    fields = (
        "load_duration",
        "prompt_eval_duration",
        "eval_duration",
        "total_duration",
        "prompt_eval_count",
        "prompt_eval_cached_count",
        "eval_count",
    )
    result = {}
    for name in fields:
        value = raw.get(name)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            continue
        if name.endswith("duration"):
            result[name + "_ms"] = round(value / 1e6, 3)
        else:
            result[name] = value
    return result


def profile(root, samples):
    import yaml

    os.chdir(root)
    sys.path.insert(0, str(root))
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    config = yaml.safe_load((root / "config/kira.yaml").read_text())
    if config.get("proactive", {}).get("enabled"):
        raise ValueError("Disable proactive scheduling before isolated profiling")
    report: dict[str, Any] = {
        "created_at": datetime.now(UTC).isoformat(),
        "scope": "Fresh isolated application process; shared OS/Ollama caches may be warm; synthetic history uses a reserved diagnostic ID",
        "source_sha256": {
            name: hashlib.sha256((root / name).read_bytes()).hexdigest()
            for name in (
                "server.py",
                "backends/llm.py",
                "backends/stt.py",
                "backends/memory.py",
            )
        },
        "configuration_sha256": hashlib.sha256(
            (root / "config/kira.yaml").read_bytes()
        ).hexdigest(),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "requests": [],
        "speech": [],
        "blocked_tools": 0,
    }
    # Legacy startup diagnostics contain private configuration: discard them in memory.
    with (
        contextlib.redirect_stdout(io.StringIO()),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        from dotenv import load_dotenv

        load_dotenv(root / ".env")
        import ollama

        original_sdk_chat = ollama.Client.chat
        startup_calls = []

        def measured_sdk_chat(client, *args, **kwargs):
            result = original_sdk_chat(client, *args, **kwargs)
            startup_calls.append(numeric_metrics(result))
            return result

        started = time.perf_counter()
        with patch.object(ollama.Client, "chat", measured_sdk_chat):
            import server

        report["startup_prompt_calls"] = startup_calls
        report["application_import_ms"] = round(
            (time.perf_counter() - started) * 1000, 3
        )
        from backends import llm, memory, stt

        report["persistent_memory_initialized"] = memory._conn is not None

        def forbidden_tool(**_kwargs):
            report["blocked_tools"] += 1
            raise RuntimeError("Diagnostic tool execution blocked")

        server.SERVICES_DYNAMIQUES = {
            name: forbidden_tool for name in server.SERVICES_DYNAMIQUES
        }
        calls = []
        original_chat = llm.chat
        original_context = memory.build_memory_context
        original_decode = stt._load_audio

        def measured_chat(*args, **kwargs):
            started = time.perf_counter()
            result = original_chat(*args, **kwargs)
            calls.append(
                {
                    "stage": "llm",
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                    **numeric_metrics(result["raw"]),
                }
            )
            return result

        def measured_context(satellite_id: int | None = None, **options: Any) -> str:
            started = time.perf_counter()
            result = original_context(**options) if satellite_id is None else original_context(satellite_id, **options)
            calls.append(
                {
                    "stage": "memory_context",
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                    "characters": len(result),
                }
            )
            return result

        def measured_decode(audio):
            started = time.perf_counter()
            result = original_decode(audio)
            calls.append(
                {
                    "stage": "audio_decode",
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                }
            )
            return result

        llm.chat, memory.build_memory_context, stt._load_audio = (
            measured_chat,
            measured_context,
            measured_decode,
        )
        try:
            satellite = {
                "id": -2147483000,
                "room": "chat",
                "location": "text interface",
                "is_chat": True,
            }
            for _ in range(samples):
                calls.clear()
                profiler = cProfile.Profile()
                started = time.perf_counter()
                profiler.enable()
                result = server._run_pipeline(
                    "Combien font deux plus trois ?", satellite
                )
                if inspect.isawaitable(result):
                    result = asyncio.run(result)
                profiler.disable()
                stats = pstats.Stats(profiler)
                top: list[dict[str, Any]] = []
                for (filename, _line, name), (
                    primitive,
                    total,
                    own,
                    cumulative,
                    _callers,
                ) in cast(ProfileStatistics, stats).stats.items():
                    if str(root) in filename:
                        top.append(
                            {
                                "file": str(Path(filename).relative_to(root)),
                                "function": name,
                                "calls": total,
                                "primitive_calls": primitive,
                                "own_ms": round(own * 1000, 3),
                                "cumulative_ms": round(cumulative * 1000, 3),
                            }
                        )
                report["requests"].append(
                    {
                        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                        "status": result.get("status"),
                        "ha_ack": result.get("ha_ack"),
                        "stages": list(calls),
                        "top_application_functions": sorted(
                            top, key=lambda x: x["cumulative_ms"], reverse=True
                        )[:12],
                    }
                )
            with tempfile.TemporaryDirectory(
                prefix="homecortex-synthetic-"
            ) as temporary:
                aiff, wav = (
                    Path(temporary) / "clock.aiff",
                    Path(temporary) / "clock.wav",
                )
                subprocess.run(
                    [
                        "/usr/bin/say",
                        "-v",
                        "Thomas",
                        "-r",
                        "180",
                        "-o",
                        str(aiff),
                        "Quelle heure est-il ?",
                    ],
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    [
                        "/opt/homebrew/bin/ffmpeg",
                        "-loglevel",
                        "error",
                        "-i",
                        str(aiff),
                        "-ar",
                        "16000",
                        "-ac",
                        "1",
                        str(wav),
                    ],
                    check=True,
                    capture_output=True,
                )
                audio = wav.read_bytes()
                report["synthetic_audio_sha256"] = hashlib.sha256(audio).hexdigest()
                for _ in range(samples):
                    calls.clear()
                    started = time.perf_counter()
                    text = server.transcribe_audio(audio)
                    report["speech"].append(
                        {
                            "elapsed_ms": round(
                                (time.perf_counter() - started) * 1000, 3
                            ),
                            "recognized_clock_question": bool(
                                text and "heure" in text.lower()
                            ),
                            "stages": list(calls),
                        }
                    )
        finally:
            llm.chat, memory.build_memory_context, stt._load_audio = (
                original_chat,
                original_context,
                original_decode,
            )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--samples", default=3, type=int, choices=range(2, 6))
    args = parser.parse_args()
    # Reserve a private immutable report before any application side effect.
    descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        try:
            result = profile(args.root.resolve(), args.samples)
        except (
            ImportError,
            OSError,
            ValueError,
            RuntimeError,
            TypeError,
            KeyError,
        ) as error:
            result = {"status": "failed", "error_type": type(error).__name__}
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(str(args.output))
    if result.get("status") == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
