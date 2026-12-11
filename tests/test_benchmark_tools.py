# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import contextlib
import hashlib
import importlib.util
import io
import json
import sqlite3
import struct
import sys
import tempfile
import unittest
import urllib.error
import wave
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def load_tool(name):
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), ROOT / "scripts" / (name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def synthetic_audio(channels=1):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setnchannels(channels)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes(b"\0" * 3200)
    return buffer.getvalue()


class BenchmarkToolsTests(unittest.TestCase):
    def setUp(self):
        self.concurrent = load_tool("benchmark-concurrent")
        self.voice = load_tool("benchmark-voice")

    def fixture(self, base):
        root = base / "runtime"
        fixture = base / "fixture"
        fixture.mkdir()
        for name in (
            "server.py",
            "backends/stt.py",
            "backends/memory.py",
            "backends/tts.py",
            "services/stage_timing.py",
            "services/request_scheduler.py",
            "config/satellites.json",
        ):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("synthetic source")
        (root / "config/satellites.json").write_text(
            json.dumps(
                {
                    "chat_clients": [
                        {"id": -1001, "token": "synthetic-one"},
                        {"id": -1002, "token": "synthetic-two"},
                    ]
                }
            )
        )
        audio = synthetic_audio()
        (fixture / "voice.wav").write_bytes(audio)
        (fixture / "fixture-private.json").write_text(
            json.dumps(
                {
                    "ids": [-1001, -1002],
                    "audio_sha256": hashlib.sha256(audio).hexdigest(),
                    "nonce": "synthetic",
                    "cache_db": "cache.db",
                }
            )
        )
        return root, fixture

    def test_request_helpers_keep_only_timing_status_and_safe_failure_types(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.read.return_value = b'{"status":"success","ha_ack":"no_action","reply":"synthetic private response"}'
        response.headers = {
            "Server-Timing": "whisper;dur=1.5, llm;dur=2, unknown;dur=3"
        }
        barrier = Mock()
        with (
            patch.object(
                self.concurrent.urllib.request, "urlopen", return_value=response
            ),
            patch.object(self.concurrent.time, "sleep"),
        ):
            result = self.concurrent.request(
                "/chat", "synthetic-one", {"text": "synthetic"}, 0.01, barrier
            )
            self.assertEqual(result["http_status"], 200)
            self.assertNotIn("private response", json.dumps(result))
            barrier.wait.assert_called_once_with(timeout=10)
            self.concurrent.request("/transcribe", payload=b"synthetic audio")
            self.concurrent.request("/health")
        for error in (
            OSError("synthetic private diagnostic"),
            urllib.error.HTTPError(
                "https://example.invalid", 429, "Busy", {"Retry-After": "1"}, None
            ),
        ):
            with patch.object(
                self.concurrent.urllib.request, "urlopen", side_effect=error
            ):
                result = self.concurrent.request("/health")
                self.assertNotIn("private diagnostic", json.dumps(result))
        self.assertEqual(result["retry_after"], "1")
        with patch.object(self.voice.urllib.request, "urlopen", return_value=response):
            body, timing = self.voice.request(
                "/tts", "synthetic-one", b"synthetic", "text/plain"
            )
            self.assertEqual(body, response.read.return_value)
            self.assertEqual(timing["stages_ms"], {"whisper": 1.5, "llm": 2.0})

    def test_concurrent_runs_cover_two_identities_and_never_retain_tokens(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, fixture = self.fixture(Path(temporary))
            remap = lambda value: (
                root if str(value) == "/usr/local/homecortex" else Path(value)
            )
            with (
                patch.object(self.concurrent, "Path", side_effect=remap),
                patch.object(
                    self.concurrent,
                    "request",
                    return_value={
                        "elapsed_ms": 1,
                        "http_status": 200,
                        "ha_ack": "no_action",
                    },
                ) as request,
            ):
                report = self.concurrent.benchmark(fixture, "before", 2, True)
                self.assertEqual(len(report["voice_pairs"]), 2)
                self.assertEqual(len(report["mixed"]), 2)
                self.assertEqual(len(report["overload"]), 8)
                self.assertEqual(report["summary"]["mixed_text_median_ms"], 1)
                self.assertNotIn("synthetic-one", json.dumps(report))
                self.assertTrue(
                    any(
                        call.args[1] == "synthetic-two"
                        for call in request.call_args_list
                        if len(call.args) > 1
                    )
                )
                report = self.concurrent.benchmark(fixture, "after", 2, False)
                self.assertNotIn("overload", report)
                (fixture / "voice.wav").write_bytes(b"tampered")
                with self.assertRaises(ValueError):
                    self.concurrent.benchmark(fixture, "after", 2, False)

    def test_voice_measurements_restore_only_owned_cache_rows_and_reject_tampering(
        self,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            root, fixture = self.fixture(Path(temporary))
            schema = (
                "CREATE TABLE tts_cache (hash TEXT PRIMARY KEY, text TEXT, wav BLOB)"
            )
            for path in (root / "cache.db", fixture / "tts-original.sqlite3"):
                with contextlib.closing(sqlite3.connect(path)) as connection:
                    connection.execute(schema)
                    connection.commit()
            audio = synthetic_audio()
            reply = "Synthetic clock response"

            def request(path, token, payload, content_type):
                if path == "/transcribe":
                    return json.dumps(
                        {"status": "success", "ha_ack": "no_action", "reply": reply}
                    ).encode(), {"stages_ms": {"whisper": 1, "llm": 2}, "elapsed_ms": 1}
                text = payload.decode()
                key = hashlib.md5(("elevenlabs:" + text).encode()).hexdigest()
                with contextlib.closing(sqlite3.connect(root / "cache.db")) as cache:
                    hit = cache.execute(
                        "SELECT 1 FROM tts_cache WHERE hash=?", (key,)
                    ).fetchone()
                    if not hit:
                        cache.execute(
                            "INSERT INTO tts_cache VALUES (?,?,?)", (key, text, audio)
                        )
                        cache.commit()
                return audio, {
                    "elapsed_ms": 1,
                    "stages_ms": {"cache_hit" if hit else "cache_miss": 1},
                }

            remap = lambda value: (
                root if str(value) == "/usr/local/homecortex" else Path(value)
            )
            with (
                patch.object(self.voice, "Path", side_effect=remap),
                patch.object(self.voice, "request", side_effect=request),
            ):
                report = self.voice.benchmark(fixture, "before", 2)
                self.assertEqual(len(report["voice_turns"]), 2)
                self.assertEqual(report["summary"]["cached_tts_median_ms"], 1)
                self.assertNotIn(reply, json.dumps(report))
                self.assertNotIn("synthetic-one", json.dumps(report))
                self.assertEqual(
                    (fixture / "tts-rows-private.json").stat().st_mode & 0o777, 0o600
                )
                with contextlib.closing(sqlite3.connect(root / "cache.db")) as cache:
                    cache.execute("UPDATE tts_cache SET wav=?", (b"tampered",))
                    cache.commit()
                with self.assertRaisesRegex(ValueError, "ownership"):
                    self.voice.benchmark(fixture, "after", 2)
                key = hashlib.md5(("elevenlabs:" + reply).encode()).hexdigest()
                with contextlib.closing(
                    sqlite3.connect(fixture / "tts-original.sqlite3")
                ) as original:
                    original.execute(
                        "INSERT INTO tts_cache VALUES (?,?,?)", (key, "original", audio)
                    )
                    original.commit()
                with self.assertRaisesRegex(ValueError, "collides"):
                    self.voice.benchmark(fixture, "after", 2)

    def test_audio_format_and_noncanonical_headers_are_reported_accurately(self):
        audio = synthetic_audio()
        self.assertTrue(self.voice.audio_details(audio)["canonical_44_byte_header"])
        extended = audio[:36] + b"JUNK" + struct.pack("<I", 4) + b"test" + audio[36:]
        extended = extended[:4] + struct.pack("<I", len(extended) - 8) + extended[8:]
        self.assertFalse(self.voice.audio_details(extended)["canonical_44_byte_header"])
        with self.assertRaises(ValueError):
            self.voice.audio_details(synthetic_audio(2))

    def test_cli_outputs_are_private_exclusive_and_failures_are_redacted(self):
        with (
            tempfile.TemporaryDirectory() as temporary,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            base = Path(temporary)
            output = base / "report.json"
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "benchmark-concurrent.py",
                        "--fixture",
                        str(base),
                        "--phase",
                        "before",
                        "--output",
                        str(output),
                    ],
                ),
                patch.object(
                    self.concurrent, "benchmark", return_value={"summary": {"count": 1}}
                ),
            ):
                self.concurrent.main()
                self.assertEqual(output.stat().st_mode & 0o777, 0o600)
                with self.assertRaises(FileExistsError):
                    self.concurrent.main()
            failed = base / "failure.json"
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "benchmark-concurrent.py",
                        "--fixture",
                        str(base),
                        "--phase",
                        "after",
                        "--output",
                        str(failed),
                    ],
                ),
                patch.object(
                    self.concurrent,
                    "benchmark",
                    side_effect=ValueError("synthetic confidential response"),
                ),
                self.assertRaises(SystemExit),
            ):
                self.concurrent.main()
            self.assertNotIn("confidential response", failed.read_text())
            with (
                patch.object(
                    sys,
                    "argv",
                    ["benchmark-voice.py", "--fixture", str(base), "--phase", "before"],
                ),
                patch.object(
                    self.voice, "benchmark", return_value={"summary": {"count": 1}}
                ),
            ):
                self.voice.main()
                self.assertEqual((base / "before.json").stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
