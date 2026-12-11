#!/usr/bin/env python3
# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Measure complete synthetic voice turns and retain numeric stage evidence only."""

import argparse
import hashlib
import io
import json
import os
import re
import sqlite3
import statistics
import time
import urllib.request
import wave
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path


def parse_timing(header):
    allowed = {
        "server",
        "queue",
        "whisper",
        "llm",
        "llm_load",
        "llm_prompt",
        "llm_generate",
        "tts",
        "tts_http",
        "tts_convert",
        "tts_cache",
        "cache_hit",
        "cache_miss",
    }
    result = {}
    for name, value in re.findall(
        r"(?:^|,)\s*([a-z_]+);dur=([0-9]+(?:\.[0-9]+)?)", header
    ):
        if name in allowed:
            result[name] = float(value)
    return result


def request(path, token, payload, content_type):
    started = time.perf_counter()
    req = urllib.request.Request(
        "http://127.0.0.1:8000" + path,
        data=payload,
        headers={"X-Token": token, "Content-Type": content_type},
    )
    with urllib.request.urlopen(req, timeout=60) as response:
        data = response.read()
        timing = parse_timing(response.headers.get("Server-Timing", ""))
        status = response.status
    return data, {
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        "http_status": status,
        "stages_ms": timing,
    }


def audio_details(data):
    with wave.open(io.BytesIO(data), "rb") as audio:
        result = {
            "sample_rate": audio.getframerate(),
            "channels": audio.getnchannels(),
            "sample_width": audio.getsampwidth(),
            "audio_duration_ms": round(
                audio.getnframes() / audio.getframerate() * 1000, 3
            ),
            "wav_bytes": len(data),
        }
    if (result["sample_rate"], result["channels"], result["sample_width"]) != (
        16000,
        1,
        2,
    ):
        raise ValueError("Incompatible satellite audio format")
    if data[:4] != b"RIFF" or data[36:40] != b"data":
        # The baseline FFmpeg WAV may have extra chunks; record compatibility accurately.
        result["canonical_44_byte_header"] = False
    else:
        result["canonical_44_byte_header"] = True
    return result


def benchmark(base, phase, samples):
    root = Path("/usr/local/homecortex")
    fixture = json.loads((base / "fixture-private.json").read_text())
    cfg = json.loads((root / "config/satellites.json").read_text())
    token = next(
        x["token"] for x in cfg["chat_clients"] if x.get("id") == fixture["ids"][0]
    )
    audio = (base / "voice.wav").read_bytes()
    if hashlib.sha256(audio).hexdigest() != fixture["audio_sha256"]:
        raise ValueError("Synthetic audio checksum changed")
    cache_path = root / fixture["cache_db"]
    with closing(sqlite3.connect(
        "file:" + str(base / "tts-original.sqlite3") + "?mode=ro", uri=True
    )) as original, closing(sqlite3.connect(cache_path)) as cache:
        ledger_path = base / "tts-rows-private.json"
        ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else {}

        def prepare_cold(text):
            clean = re.sub(r"\*+", "", text)
            clean = re.sub(r"#{1,6}\s", "", clean)
            clean = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", clean)
            clean = re.sub(r"`+", "", clean)
            clean = re.sub(r"\s+", " ", clean).strip()
            key = hashlib.md5(("elevenlabs:" + clean).encode()).hexdigest()
            if original.execute("SELECT 1 FROM tts_cache WHERE hash=?", (key,)).fetchone():
                raise ValueError("Synthetic reply collides with a production cache entry")
            existing = cache.execute(
                "SELECT text,wav FROM tts_cache WHERE hash=?", (key,)
            ).fetchone()
            if existing:
                if key not in ledger or hashlib.sha256(existing[1]).hexdigest() != ledger[key]["wav_sha256"]:
                    raise ValueError("Diagnostic cache row ownership cannot be verified")
                with cache:
                    cache.execute("DELETE FROM tts_cache WHERE hash=?", (key,))
            return key

        def remember(key):
            row = cache.execute("SELECT wav FROM tts_cache WHERE hash=?", (key,)).fetchone()
            if row is None:
                raise RuntimeError("The synthetic cache row is missing")
            ledger[key] = {"wav_sha256": hashlib.sha256(row[0]).hexdigest()}
            ledger_path.write_text(json.dumps(ledger))
            ledger_path.chmod(0o600)

        report = {
            "created_at": datetime.now(UTC).isoformat(),
            "phase": phase,
            "scope": "Loopback: recorded WAV submitted to /transcribe then generated reply to /tts; ends when entire playable WAV is received. Excludes capture, VAD, satellite network, playback and human listening.",
            "source_sha256": {
                p: hashlib.sha256((root / p).read_bytes()).hexdigest()
                for p in [
                    "server.py",
                    "backends/tts.py",
                    "services/stage_timing.py",
                    "services/request_scheduler.py",
                ]
            },
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "audio_sha256": fixture["audio_sha256"],
            "voice_turns": [],
            "fixed_tts": [],
        }
        for _ in range(samples):
            started = time.perf_counter()
            data, pipeline = request("/transcribe", token, audio, "audio/wav")
            result = json.loads(data)
            if result.get("status") != "success" or result.get("ha_ack") != "no_action":
                raise ValueError("Diagnostic request did not complete without device actions")
            if pipeline["stages_ms"].get("llm", 0) <= 0:
                raise ValueError("Diagnostic pipeline bypassed inference")
            reply = result["reply"]
            key = prepare_cold(reply)
            wav, synthesis = request(
                "/tts", token, reply.encode(), "text/plain; charset=utf-8"
            )
            remember(key)
            if "cache_miss" not in synthesis["stages_ms"]:
                raise ValueError("The synthetic cold request did not miss the cache")
            cold_ms = round((time.perf_counter() - started) * 1000, 3)
            warm_wav, warm = request(
                "/tts", token, reply.encode(), "text/plain; charset=utf-8"
            )
            if "cache_hit" not in warm["stages_ms"] or warm_wav != wav:
                raise ValueError("Warm cache response differs from the synthetic cold response")
            report["voice_turns"].append(
                {
                    "complete_ms": cold_ms,
                    "pipeline": pipeline,
                    "synthesis": synthesis,
                    "cached_tts": warm,
                    "reply_characters": len(reply),
                    "reply_sha256": hashlib.sha256(reply.encode()).hexdigest(),
                    **audio_details(wav),
                }
            )
        fixed = (
            "La balise synthétique "
            + fixture["nonce"]
            + " confirme que deux plus trois font cinq."
        )
        report["fixed_text_sha256"] = hashlib.sha256(fixed.encode()).hexdigest()
        for _ in range(samples):
            key = prepare_cold(fixed)
            wav, timing = request(
                "/tts", token, fixed.encode(), "text/plain; charset=utf-8"
            )
            remember(key)
            if "cache_miss" not in timing["stages_ms"]:
                raise ValueError("The fixed synthetic request did not miss the cache")
            report["fixed_tts"].append({**timing, **audio_details(wav)})
        report["summary"] = {
            "complete_median_ms": round(
                statistics.median(x["complete_ms"] for x in report["voice_turns"]), 3
            ),
            "whisper_median_ms": round(
                statistics.median(
                    x["pipeline"]["stages_ms"]["whisper"] for x in report["voice_turns"]
                ),
                3,
            ),
            "llm_median_ms": round(
                statistics.median(
                    x["pipeline"]["stages_ms"]["llm"] for x in report["voice_turns"]
                ),
                3,
            ),
            "cold_tts_median_ms": round(
                statistics.median(
                    x["synthesis"]["elapsed_ms"] for x in report["voice_turns"]
                ),
                3,
            ),
            "cached_tts_median_ms": round(
                statistics.median(
                    x["cached_tts"]["elapsed_ms"] for x in report["voice_turns"]
                ),
                3,
            ),
            "fixed_tts_median_ms": round(
                statistics.median(x["elapsed_ms"] for x in report["fixed_tts"]), 3
            ),
        }
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--phase", required=True, choices=["before", "after"])
    parser.add_argument("--samples", type=int, default=3, choices=range(2, 5))
    args = parser.parse_args()
    out = args.fixture / (args.phase + ".json")
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        report = benchmark(args.fixture, args.phase, args.samples)
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps({"phase": args.phase, "summary": report["summary"]}, indent=2))


if __name__ == "__main__":
    main()
