# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Exercise transport reuse, PCM compatibility and sanitized provider failures."""

import contextlib
import importlib.util
import io
import os
import tempfile
import types
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, mock_open, patch

_UNSET = object()


def load_tts(output_format: str = "pcm_16000", *, speed: object = _UNSET, lead_in: object = _UNSET, overrides: dict | None = None) -> types.ModuleType:
    config = {
        "tts": {
            "piper_model": "synthetic",
            "piper_models_dir": "synthetic",
            "piper_speed": 1,
            "elevenlabs_enabled": True,
            "elevenlabs_voice_id": "synthetic",
            "elevenlabs_model_id": "synthetic",
            "xtts_speaker_wav": "synthetic",
            "xtts_language": "fr",
            "cache_enabled": False,
            "cache_db": "synthetic",
            "elevenlabs_output_format": output_format,
        }
    }
    if overrides:
        config["tts"].update(overrides)
    if speed is not _UNSET:
        config["tts"]["elevenlabs_speed"] = speed
    if lead_in is not _UNSET:
        config["tts"]["playback_lead_in_ms"] = lead_in
    spec = importlib.util.spec_from_file_location(
        "isolated_tts",
        Path(os.environ.get("HOMECORTEX_TEST_TTS", Path(__file__).parents[1] / "backends/tts.py")),
    )
    module = importlib.util.module_from_spec(spec)
    with (
        patch.dict(
            "sys.modules",
            {
                "dotenv": types.SimpleNamespace(load_dotenv=lambda: None),
                "yaml": types.SimpleNamespace(safe_load=lambda _: config),
            },
        ),
        patch("builtins.open", mock_open(read_data="synthetic")),
        patch("os.path.exists", return_value=True),
        patch.dict("os.environ", {"ELEVENLABS_API_KEY": "synthetic-test-key"}),
    ):
        spec.loader.exec_module(module)
    return module


class TTSTransportTests(unittest.TestCase):
    def test_completed_previous_window_reuses_only_the_matching_voice_and_tone(self):
        tts = load_tts(overrides={"voxtral_enabled": True, "elevenlabs_enabled": False})
        cache = Mock()
        pcm = b"ab" * 12500
        cache.get.side_effect = [None, tts._pcm_to_wav(pcm, 24000)]
        with (
            patch.object(tts, "_get_cache", return_value=cache),
            patch.object(tts.voxtral, "tone_at", return_value="night"),
            patch.object(tts, "_load_backend") as backend,
        ):
            replay = []
            tts.stream_pcm("test", replay.append)
            self.assertEqual(b"".join(replay), pcm)
            voice = tts._cache_backend_key("night")
            self.assertEqual(
                [c.args for c in cache.get.call_args_list],
                [("test", voice + ":stream:320ms"), ("test", voice + ":stream:480ms")],
            )
            backend.assert_not_called()
            cache.set.assert_not_called()

    def test_stream_cache_is_complete_and_profile_specific(self):
        tts = load_tts(overrides={"voxtral_enabled": True, "elevenlabs_enabled": False})
        backend, cache = Mock(), Mock()
        cache.get.return_value = None
        pcm = b"ab" * 11000
        backend.stream.side_effect = lambda text, tone, emit: emit(pcm)
        with patch.object(tts, "_load_backend", return_value=backend), patch.object(tts, "_get_cache", return_value=cache):
            original, replay = [], []
            tts.stream_pcm("test", original.append)
            cache.get.return_value = cache.set.call_args.args[2]
            tts.stream_pcm("test", replay.append)
            self.assertEqual(original, [pcm])
            self.assertEqual(b"".join(replay), pcm)
            self.assertTrue(cache.get.call_args.args[1].endswith(":stream:320ms"))
            self.assertEqual(cache.set.call_args.args[1], cache.get.call_args.args[1])
            backend.stream.assert_called_once()
            cache.get.return_value = None
            backend.stream.side_effect = EOFError()
            with self.assertRaises(EOFError):
                tts.stream_pcm("test", replay.append)
            cache.set.assert_called_once()

    def test_voxtral_selection_and_cache_isolation(self):
        for invalid in [True, "false", 1]:
            with self.assertRaises((ValueError, TypeError)):
                load_tts(overrides={"voxtral_enabled": invalid})
        tts = load_tts(overrides={"voxtral_enabled": True, "elevenlabs_enabled": False})
        self.assertEqual(tts.backend_name(), "voxtral")
        cache = Mock()
        cache.get.return_value = None
        with (
            patch.object(tts, "_get_cache", return_value=cache),
            patch.object(tts.voxtral, "tone_at", side_effect=["morning", "night"]),
            patch.object(tts.voxtral, "VoxtralBackend") as voice,
        ):
            voice.return_value.synthesize.return_value = b"x" * 80
            tts.synthesize("**Synthetic**")
            tts.synthesize("Synthetic")
            voice.assert_called_once_with()
            voice.return_value.synthesize.assert_called_with("Synthetic", "night")
            keys = [item.args[1] for item in cache.set.call_args_list]
            self.assertEqual(keys, [tts.voxtral.PROFILE + ":" + tone for tone in ("morning", "night")])

    def test_playback_lead_in_preserves_speech_samples_at_supported_rates(self):
        for rate in (16000, 48000):
            tts = load_tts(lead_in=150)
            pcm = b"\x01\x00\xff\x7f\x00\x80" * 100
            original = tts._pcm_to_wav(pcm, rate)
            prepared = tts._prepare_playback(original)
            with wave.open(io.BytesIO(prepared), "rb") as audio:
                self.assertEqual(audio.getframerate(), rate)
                self.assertEqual(audio.getnframes(), len(pcm) // 2 + rate * 150 // 1000)
                self.assertEqual(audio.readframes(audio.getnframes()), b"\x00\x00" * (rate * 150 // 1000) + pcm)
            self.assertEqual(load_tts(lead_in=0)._prepare_playback(original), original)

    def test_cached_and_generated_audio_receive_one_lead_in_without_polluting_cache(self):
        tts = load_tts(lead_in=150)
        original = tts._pcm_to_wav(b"\x01\x00" * 100)
        cache = Mock()
        cache.get.side_effect = [None, original]
        backend = Mock()
        backend.synthesize.return_value = original
        with patch.object(tts, '_get_cache', return_value=cache), patch.object(tts, '_load_backend', return_value=backend):
            generated = tts.synthesize('Synthetic')
            cached = tts.synthesize('Synthetic')
        self.assertEqual(generated, cached)
        cache.set.assert_called_once_with('Synthetic', tts._cache_backend_key(), original)
        backend.synthesize.assert_called_once()
        backend.synthesize.return_value = None
        with patch.object(tts, '_get_cache', return_value=None), patch.object(tts, '_load_backend', return_value=backend):
            self.assertIsNone(tts.synthesize('Synthetic'))

    def test_playback_lead_in_validates_configuration_and_wav_structure(self):
        for invalid in (-1, 501, True, 1.5, '150', None):
            with self.subTest(value=invalid), self.assertRaisesRegex(ValueError, 'playback_lead_in_ms'):
                load_tts(lead_in=invalid)
        tts = load_tts(lead_in=150)
        valid = tts._pcm_to_wav(b"\x01\x00" * 10)
        for invalid in (b'', b'invalid', valid[:-4]):
            with self.assertRaises(ValueError):
                tts._prepare_playback(invalid)
        for channels, width, rate in ((2, 2, 16000), (1, 1, 16000), (1, 2, 96000)):
            output = io.BytesIO()
            with wave.open(output, 'wb') as audio:
                audio.setnchannels(channels)
                audio.setsampwidth(width)
                audio.setframerate(rate)
                audio.writeframes(b'\x00' * 20)
            with self.assertRaises(ValueError):
                tts._prepare_playback(output.getvalue())

    def test_cached_speech_never_logs_private_memory_text(self):
        tts = load_tts()
        wav = tts._pcm_to_wav(b"\x00\x00" * 20)
        cache = Mock()
        cache.get.return_value = wav
        with (
            patch.object(tts, "_get_cache", return_value=cache),
            patch.object(tts, "_clean_for_voice", side_effect=lambda text: text),
            contextlib.redirect_stdout(io.StringIO()) as captured,
        ):
            self.assertEqual(tts.synthesize("Synthetic confidential preference"), wav)
        self.assertNotIn("confidential", captured.getvalue())

    def test_pcm_is_unchanged_in_canonical_satellite_wav(self):
        tts = load_tts()
        pcm = b"\x00\x00\xff\x7f\x00\x80"
        wav = tts._pcm_to_wav(pcm)
        self.assertEqual(len(wav), len(pcm) + 44)
        self.assertEqual(wav[36:40], b"data")
        with wave.open(io.BytesIO(wav), "rb") as audio:
            self.assertEqual(
                (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()),
                (1, 2, 16000),
            )
            self.assertEqual(audio.readframes(3), pcm)
        for invalid in (b"", b"\x00"):
            with self.assertRaises(ValueError):
                tts._pcm_to_wav(invalid)

    def test_connection_reused_with_tls_no_redirects_and_no_transcoder(self):
        tts = load_tts()
        session = Mock()
        from contextlib import nullcontext

        result = types.SimpleNamespace(
            status_code=200,
            headers={"Content-Type": "audio/pcm"},
            content=b"\x00\x00" * 100,
        )
        session.post.return_value = nullcontext(result)
        with (
            patch.dict(
                "sys.modules",
                {"requests": types.SimpleNamespace(Session=Mock(return_value=session))},
            ),
            patch.object(tts.atexit, "register"),
            patch.object(tts.subprocess, "run") as transcoder,
        ):
            backend = tts._ElevenLabsBackend()
            first = backend.synthesize("Synthetic")
            session.post.return_value = nullcontext(result)
            self.assertEqual(first, backend.synthesize("Synthetic"))
            self.assertEqual(session.post.call_count, 2)
            args = session.post.call_args.kwargs
            self.assertTrue(args["verify"])
            self.assertFalse(args["allow_redirects"])
            self.assertEqual(args["params"], {"output_format": "pcm_16000"})
            self.assertEqual(args["json"]["voice_settings"]["speed"], 1.0)
            transcoder.assert_not_called()

    def test_configured_speed_is_sent_without_changing_pcm_rate(self):
        from contextlib import nullcontext

        tts = load_tts(speed=0.9)
        backend = object.__new__(tts._ElevenLabsBackend)
        backend._session = Mock()
        backend._session.post.return_value = nullcontext(
            types.SimpleNamespace(status_code=200, headers={}, content=b"\x00\x00" * 100)
        )
        data = backend.synthesize("Synthetic")
        self.assertEqual(
            backend._session.post.call_args.kwargs["json"]["voice_settings"]["speed"],
            0.9,
        )
        with wave.open(io.BytesIO(data), "rb") as audio:
            self.assertEqual(audio.getframerate(), 16000)
            self.assertEqual(audio.getnframes(), 100)

    def test_pcm_48000_preserves_samples_and_matches_requested_provider_rate(self):
        from contextlib import nullcontext

        tts = load_tts("pcm_48000", speed=0.75)
        backend = object.__new__(tts._ElevenLabsBackend)
        backend._session = Mock()
        pcm = b"\x01\x00\xff\x7f\x00\x80" * 160
        backend._session.post.return_value = nullcontext(
            types.SimpleNamespace(status_code=200, headers={}, content=pcm)
        )
        data = backend.synthesize("Synthetic")
        args = backend._session.post.call_args.kwargs
        self.assertEqual(args["params"], {"output_format": "pcm_48000"})
        self.assertEqual(args["headers"]["Accept"], "application/octet-stream")
        self.assertEqual(args["json"]["voice_settings"]["speed"], 0.75)
        self.assertTrue(args["verify"])
        self.assertFalse(args["allow_redirects"])
        with wave.open(io.BytesIO(data), "rb") as audio:
            self.assertEqual(audio.getframerate(), 48000)
            self.assertEqual(audio.getnchannels(), 1)
            self.assertEqual(audio.getsampwidth(), 2)
            self.assertEqual(audio.getnframes(), len(pcm) // 2)
            self.assertEqual(audio.readframes(audio.getnframes()), pcm)
        for invalid in (0, 8000, 16000.0, 44100, True, None, "48000"):
            with self.subTest(rate=invalid), self.assertRaisesRegex(ValueError, "sample rate"):
                tts._pcm_to_wav(pcm, invalid)

    def test_pcm_rates_have_distinct_cache_entries(self):
        tts = load_tts()
        pcm = b"\x01\x00" * 480
        low_rate = tts._pcm_to_wav(pcm)
        high_rate = tts._pcm_to_wav(pcm, 48000)
        backend = Mock()
        backend.synthesize.side_effect = [low_rate, high_rate]
        with tempfile.TemporaryDirectory() as temporary:
            tts.TTS_CACHE_DB = str(Path(temporary) / "cache.sqlite")
            cache = tts.TTSCache()
            with (
                patch.object(tts, "_get_cache", return_value=cache),
                patch.object(tts, "_load_backend", return_value=backend),
                patch.object(tts, "_clean_for_voice", side_effect=lambda text: text),
            ):
                try:
                    self.assertEqual(tts.synthesize("Synthetic"), low_rate)
                    tts.EL_OUTPUT_FORMAT = "pcm_48000"
                    self.assertEqual(tts.synthesize("Synthetic"), high_rate)
                    self.assertEqual(tts.synthesize("Synthetic"), high_rate)
                    tts.EL_OUTPUT_FORMAT = "pcm_16000"
                    self.assertEqual(tts.synthesize("Synthetic"), low_rate)
                    self.assertEqual(backend.synthesize.call_count, 2)
                    self.assertEqual(cache.stats()["entries"], 2)
                finally:
                    cache._conn.close()

    def test_speed_validation_rejects_invalid_and_nonfinite_values(self):
        for value in [True, False, None, "0.9", 0.69, 1.21, float("nan"), float("inf")]:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "elevenlabs_speed"):
                load_tts(speed=value)
        for value in [0.7, 1, 1.2]:
            with self.subTest(value=value):
                self.assertEqual(load_tts(speed=value).EL_SPEED, float(value))

    def test_voice_profiles_do_not_reuse_legacy_or_other_speed_audio(self):
        tts = load_tts()
        normal = tts._pcm_to_wav(b"\x01\x00" * 20)
        slower = tts._pcm_to_wav(b"\x02\x00" * 20)
        backend = Mock()
        backend.synthesize.side_effect = [normal, slower]
        with tempfile.TemporaryDirectory() as temporary:
            tts.TTS_CACHE_DB = str(Path(temporary) / "cache.sqlite")
            cache = tts.TTSCache()
            cache.set("Synthetic", "elevenlabs", b"legacy fixture")
            with (
                patch.object(tts, "_get_cache", return_value=cache),
                patch.object(tts, "_load_backend", return_value=backend),
                patch.object(tts, "_clean_for_voice", side_effect=lambda text: text),
            ):
                try:
                    self.assertEqual(tts.synthesize("Synthetic"), normal)
                    tts.EL_SPEED = 0.9
                    self.assertEqual(tts.synthesize("Synthetic"), slower)
                    self.assertEqual(tts.synthesize("Synthetic"), slower)
                    tts.EL_SPEED = 1.0
                    self.assertEqual(tts.synthesize("Synthetic"), normal)
                    self.assertEqual(backend.synthesize.call_count, 2)
                    self.assertEqual(cache.stats()["entries"], 3)
                finally:
                    cache._conn.close()

    def test_profile_identity_includes_voice_model_format_and_speed(self):
        tts = load_tts()
        keys = {tts._cache_backend_key()}
        for attribute, value in [
            ("EL_VOICE_ID", "other voice"),
            ("EL_MODEL_ID", "other model"),
            ("EL_OUTPUT_FORMAT", "mp3_44100_128"),
            ("EL_SPEED", 0.9),
            ("EL_SPEED", 0.9001),
        ]:
            with patch.object(tts, attribute, value):
                keys.add(tts._cache_backend_key())
        self.assertEqual(len(keys), 6)
        tts.TTS_BACKEND = "piper"
        self.assertEqual(tts._cache_backend_key(), "piper")

    def test_http_and_json_failures_are_generic_and_not_retried(self):
        from contextlib import nullcontext

        tts = load_tts()
        backend = object.__new__(tts._ElevenLabsBackend)
        backend._session = Mock()
        for status, headers in [
            (401, {}),
            (302, {}),
            (200, {"Content-Type": "application/json"}),
        ]:
            backend._session.post.reset_mock()
            backend._session.post.return_value = nullcontext(
                types.SimpleNamespace(
                    status_code=status,
                    headers=headers,
                    content=b"private response",
                    text="private response",
                )
            )
            with self.assertRaises(RuntimeError) as caught:
                backend.synthesize("Synthetic")
            self.assertNotIn("private", str(caught.exception))
            self.assertEqual(backend._session.post.call_count, 1)

    def test_mp3_compatibility_and_invalid_config(self):
        from contextlib import nullcontext

        tts = load_tts("mp3_44100_128")
        backend = object.__new__(tts._ElevenLabsBackend)
        backend._session = Mock()
        backend._session.post.return_value = nullcontext(
            types.SimpleNamespace(status_code=200, headers={}, content=b"synthetic mp3")
        )
        with patch.object(
            tts, "_mp3_to_wav", return_value=b"synthetic wav"
        ) as conversion:
            self.assertEqual(backend.synthesize("Synthetic"), b"synthetic wav")
            conversion.assert_called_once_with(b"synthetic mp3")
        with self.assertRaises(ValueError):
            load_tts("unexpected")
