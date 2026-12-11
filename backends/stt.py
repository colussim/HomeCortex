# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""
backends/stt.py — Speech-To-Text abstraction layer

Available backends (configured via STT_BACKEND in config/kira.yaml) :
  - mlx_whisper   : Apple Silicon / Mac M-series  (current)
  - faster_whisper: Linux / ARM / Arduino Uno Q   (migration)
  - whisper_cpp   : Linux / ARM, very lightweight        (alternative migration)

To migrate to the Arduino Uno Q platform:
  1. Change STT_BACKEND=faster_whisper in config/kira.yaml
  2. Install : pip install faster-whisper
  3. No other modifications are needed in server.py
"""

import io
import os
import wave
from pathlib import Path

import librosa
import numpy as np
from dotenv import load_dotenv

load_dotenv()


def _load_stt_config():
    import yaml

    path = "config/kira.yaml"

    if not os.path.exists(path):
        raise FileNotFoundError(f"Missing required config file: {path}")

    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    if "stt" not in cfg:
        raise KeyError("Missing required section: stt")
    stt = cfg["stt"]
    warmup_on_startup = stt.get("warmup_on_startup", True)
    if type(warmup_on_startup) is not bool:
        raise ValueError("stt.warmup_on_startup must be a boolean")

    return {
        "backend": stt["backend"],
        "model": stt["model"],
        "language": cfg["language"],
        "temperature": float(stt["temperature"]),
        "best_of": int(stt["best_of"]),
        "suppress_tokens": str(stt["suppress_tokens"]),
        "condition_on_previous_text": bool(stt["condition_on_previous_text"]),
        "device": stt["device"],
        "compute_type": stt["compute_type"],
        "warmup_on_startup": warmup_on_startup,
    }


_cfg = _load_stt_config()

STT_BACKEND = _cfg["backend"]
MODEL_PATH = _cfg["model"]
LANGUAGE = _cfg["language"]
TEMPERATURE = _cfg["temperature"]
BEST_OF = _cfg["best_of"]
SUPPRESS_TOKENS = _cfg["suppress_tokens"]
CONDITION_ON_PREVIOUS_TEXT = _cfg["condition_on_previous_text"]
STT_DEVICE = _cfg["device"]
STT_COMPUTE_TYPE = _cfg["compute_type"]
WARMUP_ON_STARTUP = _cfg["warmup_on_startup"]


_backend_instance: _MlxWhisperBackend | _FasterWhisperBackend | _WhisperCppBackend | None = None
_warmup_complete = False


def _load_backend():
    global _backend_instance
    if _backend_instance is not None:
        return _backend_instance

    if STT_BACKEND == "mlx_whisper":
        _backend_instance = _MlxWhisperBackend()
    elif STT_BACKEND == "faster_whisper":
        _backend_instance = _FasterWhisperBackend()
    elif STT_BACKEND == "whisper_cpp":
        _backend_instance = _WhisperCppBackend()
    else:
        raise ValueError(
            f"Unknown STT_BACKEND: '{STT_BACKEND}'. "
            f"Valid values : mlx_whisper, faster_whisper, whisper_cpp"
        )

    print(f"✅ STT backend loaded : {STT_BACKEND} ({MODEL_PATH})")
    return _backend_instance


# ──------------------------- Public interface (server.py only calls this) -------------------------


def transcribe(audio_data: bytes, initial_prompt: str = "") -> str | None:
    """
    Transcribes a WAV/MP3/etc. audio buffer into text.
    Returns None if the segment is detected as noise only.
    """
    audio_array = _load_audio(audio_data)
    return _load_backend().transcribe(audio_array, initial_prompt)


def backend_name() -> str:
    return STT_BACKEND


def warmup(initial_prompt: str = "") -> bool:
    """Warm decoding and MLX inference using generated silence and cached weights."""
    global _warmup_complete
    if not WARMUP_ON_STARTUP or STT_BACKEND != "mlx_whisper":
        return False
    if _warmup_complete:
        return True
    backend = _load_backend()
    if not backend.cached_model_path:
        return False
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(bytes(16000 * 2))
    # Exercise the same WAV decoder and model instance used by real requests.
    backend.transcribe(_load_audio(buffer.getvalue()), initial_prompt)
    _warmup_complete = True
    return True


def _cached_model_directory() -> str | None:
    """Resolve a complete cached snapshot without network or global offline flags."""
    path = Path(MODEL_PATH).expanduser()
    if not path.is_dir():
        from huggingface_hub import snapshot_download

        try:
            path = Path(snapshot_download(repo_id=MODEL_PATH, local_files_only=True))
        except OSError, ValueError:
            return None
    if not (path / "config.json").is_file():
        return None
    if not any(
        (path / name).is_file() for name in ("weights.safetensors", "weights.npz")
    ):
        return None
    return str(path.resolve())


# ──------------------------- Common audio loading for all backends -------------------------


def _load_audio(audio_data: bytes) -> np.ndarray:
    with io.BytesIO(audio_data) as f:
        array, _ = librosa.load(f, sr=16000)
    return array


# ──------------------------- Backend : mlx_whisper (Apple Silicon) ─────────────────────────────────────


class _MlxWhisperBackend:
    def __init__(self):
        import mlx_whisper

        self._whisper = mlx_whisper
        self.cached_model_path = _cached_model_directory()
        self._model_path = self.cached_model_path or MODEL_PATH

    def transcribe(self, audio_array: np.ndarray, initial_prompt: str) -> str | None:
        result = self._whisper.transcribe(
            audio_array,
            path_or_hf_repo=self._model_path,
            initial_prompt=initial_prompt,
            temperature=TEMPERATURE,
            language=LANGUAGE,
            best_of=BEST_OF,
            suppress_tokens=SUPPRESS_TOKENS,
            condition_on_previous_text=CONDITION_ON_PREVIOUS_TEXT,
        )
        return _extract_text(result)


# ──------------------------- Backend : faster-whisper (Linux / ARM / Arduino Uno Q) -------------------------
#
# Installation  : pip install faster-whisper
# Model         : MODEL_STT=large-v3  (ou medium, small, tiny selon RAM dispo)
# Quantization  : STT_QUANTIZATION=int8  (int8 = nice compromise between speed and quality on NPU)
#
# Model download command :
#   python -c "from faster_whisper import WhisperModel; WhisperModel('large-v3', device='cpu', compute_type='int8')"


class _FasterWhisperBackend:
    def __init__(self):
        from faster_whisper import WhisperModel

        self._model = WhisperModel(
            MODEL_PATH, device=STT_DEVICE, compute_type=STT_COMPUTE_TYPE
        )

    def transcribe(self, audio_array: np.ndarray, initial_prompt: str) -> str | None:
        segments, _info = self._model.transcribe(
            audio_array,
            language=LANGUAGE,
            initial_prompt=initial_prompt or None,
            temperature=TEMPERATURE,
            best_of=BEST_OF,
            condition_on_previous_text=CONDITION_ON_PREVIOUS_TEXT,
            vad_filter=True,  # integrated noise filter
            vad_parameters={"min_silence_duration_ms": 500},
        )
        segs = list(segments)
        if not segs:
            return None

        # Filter no_speech via avg_logprob (equivalent to no_speech_prob)
        first = segs[0]
        if hasattr(first, "no_speech_prob") and first.no_speech_prob > 0.6:
            print(f"DEBUG STT : no_speech_prob={first.no_speech_prob:.2f} — ignored")
            return None

        return " ".join(s.text for s in segs).strip() or None


# ──------------------------- Backend : whisper.cpp via binding Python -------------------------
#
# Installation  : pip install pywhispercpp
# Model         : download a .bin from https://huggingface.co/ggerganov/whisper.cpp
#                 MODEL_STT=path/to/ggml-large-v3-q5_0.bin
# Advantage     : Very small memory footprint, ideal if NPU is not supported


class _WhisperCppBackend:
    def __init__(self):
        from pywhispercpp.model import Model

        self._model = Model(MODEL_PATH, language=LANGUAGE)

    def transcribe(self, audio_array: np.ndarray, initial_prompt: str) -> str | None:
        # pywhispercpp expects normalized float32
        audio_f32 = audio_array.astype(np.float32)
        segments = self._model.transcribe(
            audio_f32, initial_prompt=initial_prompt or ""
        )
        if not segments:
            return None
        text = "".join(s.text for s in segments).strip()
        return text or None


# ──------------------------- Shared utility function -------------------------


def _extract_text(result: dict) -> str | None:
    """Reject nonverbal output and preserve speech after silent segments."""
    segments = result.get("segments", [])
    if segments:
        speech = [
            text
            for segment in segments
            if segment.get("no_speech_prob", 0) <= 0.6
            if (text := _spoken_text(segment.get("text", ""))) is not None
        ]
        return " ".join(speech) or None
    return _spoken_text(result.get("text", ""))


def _spoken_text(value: str) -> str | None:
    text = value.strip()
    return text if any(character.isalnum() for character in text) else None
