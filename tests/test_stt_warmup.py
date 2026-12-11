# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Exercise cached-only Whisper warm-up without installing AI dependencies."""

import copy
import importlib.util
import io
import sys
import tempfile
import types
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, mock_open, patch

CONFIG = {
    "language": "fr",
    "stt": {
        "backend": "mlx_whisper",
        "model": "synthetic/model",
        "temperature": 0,
        "best_of": 1,
        "suppress_tokens": "-1",
        "condition_on_previous_text": False,
        "device": "cpu",
        "compute_type": "int8",
    },
}


def load_stt(config=None):
    config = copy.deepcopy(CONFIG if config is None else config)
    spec = importlib.util.spec_from_file_location(
        "isolated_stt", Path(__file__).parents[1] / "backends/stt.py"
    )
    module = importlib.util.module_from_spec(spec)
    with (
        patch.dict(
            sys.modules,
            {
                "dotenv": types.SimpleNamespace(load_dotenv=lambda: None),
                "yaml": types.SimpleNamespace(safe_load=lambda _: config),
                "numpy": types.SimpleNamespace(ndarray=object),
                "librosa": Mock(),
            },
        ),
        patch("builtins.open", mock_open(read_data="synthetic config")),
        patch("os.path.exists", return_value=True),
    ):
        spec.loader.exec_module(module)
    return module


class WhisperWarmupTests(unittest.TestCase):
    def test_warmup_uses_real_decoder_with_synthetic_pcm_and_runs_once(self):
        module = load_stt()
        backend = Mock(cached_model_path="/cached/model")
        module._backend_instance = backend
        decoded = object()
        with patch.object(module, "_load_audio", return_value=decoded) as decoder:
            self.assertTrue(module.warmup("configured hint"))
            self.assertTrue(module.warmup("configured hint"))
        backend.transcribe.assert_called_once_with(decoded, "configured hint")
        with wave.open(io.BytesIO(decoder.call_args.args[0]), "rb") as wav:
            self.assertEqual(
                (
                    wav.getnchannels(),
                    wav.getsampwidth(),
                    wav.getframerate(),
                    wav.getnframes(),
                ),
                (1, 2, 16000, 16000),
            )
            self.assertEqual(wav.readframes(16000), bytes(32000))

    def test_failed_warmup_is_retryable(self):
        module = load_stt()
        module._backend_instance = Mock(cached_model_path="/cached/model")
        module._backend_instance.transcribe.side_effect = [
            RuntimeError("unavailable"),
            None,
        ]
        with patch.object(module, "_load_audio", return_value=object()):
            with self.assertRaises(RuntimeError):
                module.warmup()
            self.assertFalse(module._warmup_complete)
            self.assertTrue(module.warmup())

    def test_missing_cached_weights_skip_inference(self):
        module = load_stt()
        module._backend_instance = Mock(cached_model_path=None)
        with patch.object(module, "_load_audio") as decoder:
            self.assertFalse(module.warmup())
            decoder.assert_not_called()
        module._backend_instance.transcribe.assert_not_called()

    def test_disabled_or_other_backends_skip_model_loading(self):
        for backend, enabled in [
            ("mlx_whisper", False),
            ("faster_whisper", True),
            ("whisper_cpp", True),
        ]:
            with self.subTest(backend=backend, enabled=enabled):
                config = copy.deepcopy(CONFIG)
                config["stt"].update(backend=backend, warmup_on_startup=enabled)
                module = load_stt(config)
                with patch.object(module, "_load_backend") as loader:
                    self.assertFalse(module.warmup())
                    loader.assert_not_called()

    def test_invalid_warmup_flag_is_rejected(self):
        for value in ["false", 1, None]:
            config = copy.deepcopy(CONFIG)
            config["stt"]["warmup_on_startup"] = value
            with self.assertRaises(ValueError):
                load_stt(config)

    def test_cache_resolution_is_offline_and_requires_complete_files(self):
        module = load_stt()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config.json").write_text("{}")
            download = Mock(return_value=temporary)
            with patch.dict(
                sys.modules,
                {"huggingface_hub": types.SimpleNamespace(snapshot_download=download)},
            ):
                self.assertIsNone(module._cached_model_directory())
                (root / "weights.safetensors").touch()
                self.assertEqual(module._cached_model_directory(), str(root.resolve()))
            download.assert_called_with(
                repo_id="synthetic/model", local_files_only=True
            )

    def test_missing_cache_is_not_a_network_fallback(self):
        module = load_stt()
        download = Mock(side_effect=FileNotFoundError())
        with patch.dict(
            sys.modules,
            {"huggingface_hub": types.SimpleNamespace(snapshot_download=download)},
        ):
            self.assertIsNone(module._cached_model_directory())
        download.assert_called_once_with(
            repo_id="synthetic/model", local_files_only=True
        )

    def test_mlx_requests_reuse_resolved_path_after_warmup(self):
        module = load_stt()
        whisper = Mock()
        whisper.transcribe.return_value = {"text": "synthetic"}
        with (
            patch.dict(sys.modules, {"mlx_whisper": whisper}),
            patch.object(
                module, "_cached_model_directory", return_value="/cached/model"
            ),
        ):
            backend = module._MlxWhisperBackend()
        backend.transcribe(object(), "hint")
        self.assertEqual(
            whisper.transcribe.call_args.kwargs["path_or_hf_repo"], "/cached/model"
        )


class WhisperTextTests(unittest.TestCase):
    def setUp(self):
        self.backend = load_stt()

    def test_punctuation_and_whitespace_are_not_spoken_requests(self):
        for text in ["", "  ", "...", "…", "?!", "---", " 🎵 "]:
            with self.subTest(text=text):
                self.assertIsNone(self.backend._extract_text({"text": text}))
                self.assertIsNone(
                    self.backend._extract_text({"segments": [{"text": text}]})
                )

    def test_every_spoken_segment_is_preserved_in_order(self):
        self.assertEqual(
            self.backend._extract_text(
                {"segments": [{"text": " Quelle heure"}, {"text": " est-il ? "}]}
            ),
            "Quelle heure est-il ?",
        )

    def test_later_speech_survives_an_initial_silent_segment(self):
        self.assertEqual(
            self.backend._extract_text(
                {
                    "segments": [
                        {"text": "noise fixture", "no_speech_prob": 0.9},
                        {"text": " Quelle heure est-il ?", "no_speech_prob": 0.1},
                    ]
                }
            ),
            "Quelle heure est-il ?",
        )

    def test_silent_and_nonverbal_segments_do_not_pollute_speech(self):
        self.assertEqual(
            self.backend._extract_text(
                {
                    "segments": [
                        {"text": "..."},
                        {"text": " Hello. ", "no_speech_prob": 0.6},
                        {"text": "noise fixture", "no_speech_prob": 0.61},
                    ]
                }
            ),
            "Hello.",
        )

    def test_rejected_segments_cannot_reappear_from_the_summary(self):
        self.assertIsNone(
            self.backend._extract_text(
                {
                    "segments": [{"text": "noise fixture", "no_speech_prob": 0.9}],
                    "text": "untrusted summary fixture",
                }
            )
        )

    def test_short_accented_numeric_and_non_latin_speech_is_preserved(self):
        for text in [" Oui ", "éteins", "84", "你好", "42 ?"]:
            with self.subTest(text=text):
                self.assertEqual(
                    self.backend._extract_text({"text": text}), text.strip()
                )
