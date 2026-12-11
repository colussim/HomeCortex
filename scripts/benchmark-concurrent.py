#!/usr/bin/env python3
# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Measure concurrent synthetic requests using private, temporary audit identities."""

import argparse
import hashlib
import json
import os
import statistics
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path


def request(path, token=None, payload=None, delay=0, barrier=None):
    if barrier is not None:
        barrier.wait(timeout=10)
    if delay:
        time.sleep(delay)
    headers = {}
    if token:
        headers["X-Token"] = token
    if isinstance(payload, dict):
        payload = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    elif payload is not None:
        headers["Content-Type"] = "audio/wav"
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(
            urllib.request.Request(
                "http://127.0.0.1:8000" + path, data=payload, headers=headers
            ),
            timeout=45,
        ) as response:
            body = json.load(response)
            result = {
                "http_status": response.status,
                "status": body.get("status"),
                "ha_ack": body.get("ha_ack"),
            }
    except urllib.error.HTTPError as error:
        result = {
            "http_status": error.code,
            "retry_after": error.headers.get("Retry-After"),
        }
    except (OSError, TimeoutError) as error:
        result = {"error_type": type(error).__name__}
    result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
    return result


def benchmark(fixture, phase, rounds, overload):
    private = json.loads((fixture / "fixture-private.json").read_text())
    root = Path("/usr/local/homecortex")
    config = json.loads((root / "config/satellites.json").read_text())
    tokens = [
        next(c["token"] for c in config["chat_clients"] if c.get("id") == identifier)
        for identifier in private["ids"]
    ]
    audio = (fixture / "voice.wav").read_bytes()
    if hashlib.sha256(audio).hexdigest() != private["audio_sha256"]:
        raise ValueError("Synthetic audio changed")
    text = {"text": "Audit " + private["nonce"] + ", quelle heure est-il ?"}
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "phase": phase,
        "scope": "Loopback HTTP, two isolated temporary identities, synthetic clock question; no microphone, playback, TTS or device action",
        "source_sha256": {
            n: hashlib.sha256((root / n).read_bytes()).hexdigest()
            for n in ["server.py", "backends/stt.py", "backends/memory.py"]
        },
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "audio_sha256": private["audio_sha256"],
        "warmup": [],
        "voice_pairs": [],
        "mixed": [],
    }
    for token in tokens:
        report["warmup"].append(request("/transcribe", token, audio))
    with ThreadPoolExecutor(max_workers=8) as executor:
        for _ in range(rounds):
            barrier = threading.Barrier(2)
            started = time.perf_counter()
            jobs = [
                executor.submit(request, "/transcribe", token, audio, 0, barrier)
                for token in tokens
            ]
            report["voice_pairs"].append(
                {
                    "requests": [j.result() for j in jobs],
                    "wall_ms": round((time.perf_counter() - started) * 1000, 3),
                }
            )
        for _ in range(rounds):
            started = time.perf_counter()
            voice = executor.submit(request, "/transcribe", tokens[0], audio)
            fast = executor.submit(request, "/chat", tokens[1], text, 0.05)
            health = executor.submit(request, "/health", None, None, 0.10)
            report["mixed"].append(
                {
                    "voice": voice.result(),
                    "text": fast.result(),
                    "health": health.result(),
                    "wall_ms": round((time.perf_counter() - started) * 1000, 3),
                }
            )
        if overload:
            barrier = threading.Barrier(8)
            jobs = [
                executor.submit(request, "/transcribe", tokens[0], audio, 0, barrier)
                for _ in range(8)
            ]
            report["overload"] = [job.result() for job in jobs]
    report["summary"] = {
        "voice_pair_wall_median_ms": round(
            statistics.median(r["wall_ms"] for r in report["voice_pairs"]), 3
        ),
        "mixed_text_median_ms": round(
            statistics.median(r["text"]["elapsed_ms"] for r in report["mixed"]), 3
        ),
        "mixed_health_median_ms": round(
            statistics.median(r["health"]["elapsed_ms"] for r in report["mixed"]), 3
        ),
        "mixed_voice_median_ms": round(
            statistics.median(r["voice"]["elapsed_ms"] for r in report["mixed"]), 3
        ),
    }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--phase", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, choices=range(2, 6), default=3)
    parser.add_argument("--overload", action="store_true")
    args = parser.parse_args()
    descriptor = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        try:
            result = benchmark(args.fixture, args.phase, args.rounds, args.overload)
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            result = {"status": "failed", "error_type": type(error).__name__}
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(json.dumps(result.get("summary", result)))
    if result.get("status") == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
