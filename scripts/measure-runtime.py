#!/usr/bin/env python3
# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Measure installed inference components without executing home automation tools."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.metadata
import io
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def summarize(samples: list[float]) -> dict:
    """Use the nearest-rank percentile and retain the sample count."""
    if not samples:
        return {"count": 0}
    ordered = sorted(samples)
    return {
        "count": len(ordered),
        "min_ms": round(ordered[0], 2),
        "p50_ms": round(statistics.median(ordered), 2),
        "p95_ms": round(ordered[max(0, math.ceil(len(ordered) * 0.95) - 1)], 2),
        "max_ms": round(ordered[-1], 2),
    }


def timed_call(function, *args, **kwargs):
    started = time.perf_counter()
    result = function(*args, **kwargs)
    return result, (time.perf_counter() - started) * 1000


def identity(root: Path) -> dict:
    files = ["server.py", "backends/stt.py", "backends/llm.py", "backends/tts.py"]
    return {
        name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in files
    }


def measure(root: Path, samples: int, configured_tts: bool) -> dict:
    os.chdir(root)
    sys.path.insert(0, str(root))
    # Cached model files are required; diagnostics must not silently download weights.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from httpx import HTTPError
    from ollama import ResponseError
    from requests.exceptions import RequestException

    from backends import llm, stt, tts

    result: dict[str, Any] = {
        "created_at": datetime.now(UTC).isoformat(),
        "scope": "Synthetic component benchmark; no HA tools, household prompts or real microphone audio",
        "root": str(root),
        "source_identity": {"kind": "installed_files", "sha256": identity(root)},
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "configuration_sha256": hashlib.sha256(
            (root / "config/kira.yaml").read_bytes()
        ).hexdigest(),
        "host": {"machine": platform.machine(), "python": platform.python_version()},
        "backends": {
            "stt": stt.backend_name(),
            "llm": llm.backend_name(),
            "tts": tts.backend_name(),
        },
        "versions": {},
        "stages": {},
        "errors": [],
        "limitations": [
            "Small synthetic sample; percentiles are descriptive, not production service levels.",
            "No satellite capture, VAD, network audio upload, speaker playback or real acoustic accuracy measurement.",
            "LLM uses a short synthetic prompt without production history or tool schemas.",
            "First call includes first-use initialization in this process; shared OS/model caches may already be warm.",
        ],
    }
    for package in ["mlx", "mlx-whisper", "ollama", "piper-tts", "fastapi"]:
        try:
            result["versions"][package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            result["versions"][package] = "not-installed"

    def batch(name, function, count=samples):
        elapsed = []
        values = []
        for _ in range(count):
            started = time.perf_counter()
            try:
                value, milliseconds = timed_call(function)
                elapsed.append(milliseconds)
                values.append(value)
            except (
                ImportError,
                RuntimeError,
                OSError,
                ValueError,
                TypeError,
                KeyError,
                subprocess.SubprocessError,
                HTTPError,
                ResponseError,
                RequestException,
            ) as exc:
                # Do not retain exception messages: provider responses can contain private data.
                result["errors"].append(
                    {
                        "stage": name,
                        "type": type(exc).__name__,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                    }
                )
                break
        result["stages"][name] = {
            "samples_ms": [round(v, 2) for v in elapsed],
            **summarize(elapsed),
        }
        return values

    utterances = [
        "Quelle heure est-il ?",
        "Quelle est la date aujourd'hui ?",
        "Combien font deux plus trois ?",
    ]
    local_voices = batch("piper_initialization", lambda: tts._PiperBackend(), 1)
    origin = "Installed Piper voice, synthetic clock question"
    audio = None
    if local_voices:
        voice = local_voices[0]
        generated = batch(
            "piper_first_synthesis", lambda: voice.synthesize(utterances[0]), 1
        )
        if generated:
            audio = generated[0]
        batch("piper_warm_synthesis", lambda: voice.synthesize(utterances[1]))
    if audio is None and platform.system() == "Darwin":
        # A broken optional local TTS must not prevent measuring the configured stack.
        with tempfile.TemporaryDirectory(prefix="homecortex-audio-") as temporary:
            aiff = str(Path(temporary) / "clock.aiff")
            wav = str(Path(temporary) / "clock.wav")
            subprocess.run(
                ["/usr/bin/say", "-v", "Thomas", "-o", aiff, utterances[0]],
                check=True,
                capture_output=True,
                timeout=30,
            )
            subprocess.run(
                [
                    "/usr/bin/afconvert",
                    "-f",
                    "WAVE",
                    "-d",
                    "LEI16@16000",
                    "-c",
                    "1",
                    aiff,
                    wav,
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            audio = Path(wav).read_bytes()
        origin = (
            "Installed macOS Thomas voice, synthetic clock question; Piper unavailable"
        )
    if audio is None:
        return result
    with wave.open(io.BytesIO(audio)) as wav:
        result["synthetic_audio"] = {
            "duration_seconds": round(wav.getnframes() / wav.getframerate(), 3),
            "sample_rate": wav.getframerate(),
            "channels": wav.getnchannels(),
            "bytes": len(audio),
            "sha256": hashlib.sha256(audio).hexdigest(),
            "origin": origin,
        }
    arrays = batch("audio_decode_first", lambda: stt._load_audio(audio), 1)
    if arrays:
        batch("audio_decode_warm", lambda: stt._load_audio(audio))
        instances = batch("stt_backend_initialization", stt._load_backend, 1)
        if instances:
            transcriber = instances[0]
            first = batch(
                "stt_first_inference", lambda: transcriber.transcribe(arrays[0], ""), 1
            )
            warm = batch(
                "stt_warm_inference", lambda: transcriber.transcribe(arrays[0], "")
            )
            result["synthetic_transcriptions"] = [str(v) for v in first + warm]
            duration = result["synthetic_audio"]["duration_seconds"]
            if result["stages"]["stt_warm_inference"].get("count") and duration:
                result["stt_warm_realtime_factor"] = round(
                    result["stages"]["stt_warm_inference"]["p50_ms"] / 1000 / duration,
                    3,
                )

    messages = [
        {
            "role": "user",
            "content": "Réponds en français en une courte phrase : combien font deux plus trois ?",
        }
    ]
    answers = batch("llm_first_request", lambda: llm.chat(messages, tools=None), 1)
    answers += batch("llm_warm_requests", lambda: llm.chat(messages, tools=None))
    result["ollama_metrics"] = []
    for answer in answers:
        raw = answer.get("raw")
        if hasattr(raw, "model_dump"):
            raw = raw.model_dump()
        if isinstance(raw, dict):
            result["ollama_metrics"].append(
                {
                    key: raw.get(key)
                    for key in [
                        "total_duration",
                        "load_duration",
                        "prompt_eval_count",
                        "prompt_eval_duration",
                        "eval_count",
                        "eval_duration",
                    ]
                }
            )
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:11434/api/ps", timeout=5
        ) as response:
            data = json.load(response)
        result["resident_models"] = [
            {
                key: model.get(key)
                for key in ["name", "size", "size_vram", "context_length"]
            }
            for model in data.get("models", [])
        ]
    except (OSError, ValueError) as exc:
        result["errors"].append(
            {"stage": "resident_models", "type": type(exc).__name__}
        )

    if configured_tts:
        backends = batch("configured_tts_initialization", tts._load_backend, 1)
        if backends:
            # Bypass the persistent cache to measure actual synthesis without changing it.
            batch(
                "configured_tts_uncached",
                lambda: backends[0].synthesize(utterances[2]),
                min(samples, 3),
            )
        result["limitations"].append(
            "Configured TTS may call its existing cloud provider; only a synthetic arithmetic sentence is sent."
        )
    else:
        result["limitations"].append(
            "Configured TTS was not called; use --configured-tts to include its existing provider."
        )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument(
        "--configured-tts",
        action="store_true",
        help="Also call the configured TTS provider with synthetic text, including cloud TTS if selected",
    )
    args = parser.parse_args()
    if not 2 <= args.samples <= 30:
        parser.error("--samples must be between 2 and 30")
    root = args.root.resolve(strict=True)
    output = args.output.resolve()
    if not (root / "config/kira.yaml").is_file():
        parser.error("--root must contain the installed config/kira.yaml")
    try:
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            report = measure(root, args.samples, args.configured_tts)
    except (
        ImportError,
        RuntimeError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
    ) as exc:
        report = {
            "errors": [{"stage": "setup", "type": type(exc).__name__}],
            "scope": "Incomplete component benchmark",
        }
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    print(
        json.dumps(
            {
                "report": str(output),
                "stages": report.get("stages", {}),
                "errors": report.get("errors", []),
            },
            ensure_ascii=False,
        )
    )
    return 1 if report.get("errors") else 0


if __name__ == "__main__":
    raise SystemExit(main())
