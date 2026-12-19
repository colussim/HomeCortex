# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT


import io
import socket
import subprocess
import sys
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import numpy as np

from backends import voxtral as v


class VoxtralTests(unittest.TestCase):
    def test_local_schedule(self):
        zone = ZoneInfo("Europe/Zurich")
        with patch.object(v, "datetime") as clock:
            for hour, expected in [
                (0, "night"),
                (5, "night"),
                (6, "morning"),
                (10, "morning"),
                (11, "day"),
                (17, "day"),
                (18, "evening"),
                (21, "evening"),
                (22, "night"),
                (23, "night"),
            ]:
                clock.now.return_value.hour = hour
                self.assertEqual(v.tone_at(zone), expected)
                clock.now.assert_called_with(zone)

    def test_segment_boundaries(self):
        first = "a" * 140 + "!"
        self.assertEqual(v._segments(first + " " + "b" * 150), [first, "b" * 150])
        self.assertEqual(v._segments("a" * 221), ["a" * 220, "a"])
        self.assertEqual(v._segments("a" * 200 + " " + "b" * 40), ["a" * 200, "b" * 40])

    def test_filter_preserves_pcm_contract(self):
        pcm = b"\x01\x00" * 12000
        with patch.object(v.subprocess, "run") as run:
            run.return_value.stdout = pcm
            for tone, eq in v.TONES.items():
                audio = v._render(pcm, tone)
                args = run.call_args.args[0]
                self.assertIn("atempo=0.95," + eq, args[args.index("-af") + 1])
                with wave.open(io.BytesIO(audio)) as wav:
                    self.assertEqual(wav.getparams()[:4], (1, 2, 24000, 12000))
                    self.assertEqual(wav.readframes(12000), pcm)
            run.return_value.stdout = b""
            for wrong in [pcm, b"x", b"xx", bytes(12000)]:
                with self.assertRaises(ValueError):
                    v._render(wrong, "day")

    def test_stream_filter_preserves_tone_order_and_leaves_wav_unchanged(self):
        for tone in v.TONES:
            original = v._command(tone)
            streamed = v._command(tone, streaming=True)
            position = original.index("-af") + 1
            self.assertTrue(original[position].startswith("atempo=0.95,"))
            self.assertEqual(
                streamed[position], "asetnsamples=n=480:p=0," + original[position]
            )
            self.assertEqual(streamed[position + 1 :], original[position + 1 :])

    def test_frames_and_timeouts(self):
        reader, writer = socket.socketpair()
        with reader, writer:
            v._send(writer, b"ab")
            self.assertEqual(v._receive(reader, 2), b"ab")
            with self.assertRaises(TimeoutError):
                v._read(reader, 1, 0)
            v._send(writer, b"abc")
            with self.assertRaises(ValueError):
                v._receive(reader, 2)

    def test_reuse_and_shutdown(self):
        backend = v.VoxtralBackend()
        self.addCleanup(backend.close)
        with (
            patch.object(v.subprocess, "Popen") as start,
            patch.object(v, "_render", return_value=b"wav"),
            patch.object(v, "_send"),
            patch.object(v, "_receive", side_effect=[b"pcm", b"pcm", EOFError()]),
        ):
            start.return_value.poll.return_value = None
            for text in ["one", "two"]:
                self.assertEqual(backend.synthesize(text, "day"), b"wav")
            start.assert_called_once()
            self.assertNotIn("ELEVENLABS_API_KEY", start.call_args.kwargs["env"])
            start.return_value.wait.side_effect = [
                subprocess.TimeoutExpired("worker", 2),
                1,
            ]
            with self.assertRaises(RuntimeError):
                backend.synthesize("request", "day")
            start.return_value.kill.assert_called_once()
            self.assertIsNone(backend._channel)
            self.assertIsNone(backend._child)
            for text, tone in [("", "day"), ("a" * 8001, "day"), ("a", "invalid")]:
                with self.assertRaises(ValueError):
                    backend.synthesize(text, tone)

    def test_generation(self):
        mx = Mock(float32=np.float32)
        model = Mock()
        chunk = SimpleNamespace(audio=np.array([1.0, -1.0, 0.0]), sample_rate=24000)
        model.generate.return_value = [chunk]
        self.assertEqual(
            v._generate(model, mx, "test"),
            np.array([32767, -32767, 0], dtype="<i2").tobytes(),
        )
        self.assertEqual(model.generate.call_args.kwargs["voice"], "fr_female")
        self.assertEqual(model.generate.call_args.kwargs["streaming_interval"], 0.64)
        self.assertTrue(list(v._chunks(model, mx, "test", True)))
        self.assertEqual(model.generate.call_args.kwargs["streaming_interval"], 0.32)
        with patch.object(v, "MAX_PCM", 2), self.assertRaises(ValueError):
            v._generate(model, mx, "long")
        chunk.audio[0] = float("nan")
        with self.assertRaises(ValueError):
            v._generate(model, mx, "bad")
        model.generate.return_value = []
        with self.assertRaises(ValueError):
            v._generate(model, mx, "empty")

    def test_private_worker(self):
        mx = Mock(float32=np.float32)
        model = Mock()
        model.generate.return_value = [
            SimpleNamespace(audio=np.ones(10), sample_rate=24000)
        ]
        loader = Mock(return_value=model)
        modules = {
            "mlx": SimpleNamespace(core=mx),
            "mlx.core": mx,
            "mlx_audio.tts.utils": SimpleNamespace(load_model=loader),
        }
        reader, writer = socket.socketpair()
        with (
            reader,
            writer,
            patch.dict(sys.modules, modules),
            patch.object(v, "ROOT") as root,
        ):
            root.__truediv__.return_value.__truediv__.return_value.is_file.return_value = False
            with self.assertRaises(FileNotFoundError):
                v._serve(reader)
            root.__truediv__.return_value.__truediv__.return_value.is_file.return_value = True
            v._send(writer, b"sample")
            writer.shutdown(socket.SHUT_WR)
            v._serve(reader)
            self.assertEqual(len(v._receive(writer, 20)), 20)
            loader.assert_called_once()
