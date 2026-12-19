"""
backends/tts.py — Text-To-Speech abstraction layer

Backend selection:
  Set voxtral_enabled for local French synthesis on Apple Silicon.
  Otherwise elevenlabs_enabled selects ElevenLabs when credentials are available.
  Piper is the default.

Available backends:
  piper        : Local neural TTS, natural French
  elevenlabs   : Cloud API, natural voice
  espeak       : Basic TTS, zero dependencies
  none         : disabled

Config from kira.yaml:
  tts:
    elevenlabs_enabled: true
    elevenlabs_voice_id: 6vTyAgAT8PncODBcLjRf
    elevenlabs_model_id: eleven_turbo_v2_5
    piper_model: fr_FR-siwis-medium
    piper_models_dir: /usr/local/whisper-server/models/piper
    piper_speed: 1.0
    cache_enabled: true
    cache_db: data/tts_cache.db

Secrets from .env only:
  Load ELEVENLABS_API_KEY from the runtime environment.

Output format: WAV PCM mono 16-bit, ready to play via I2S on ESP32.
"""

import atexit
import hashlib
import io
import os
import sqlite3
import subprocess
import threading
import wave
from collections.abc import Callable
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from backends import voxtral
from services.stage_timing import record, span, timed

load_dotenv()


# ──------------------------- Load config from kira.yaml -------------------------

def _load_tts_config() -> dict:
    """Load TTS config from config/kira.yaml. Fallback to default values."""
    import yaml

    path = "config/kira.yaml"

    if not os.path.exists(path):

        raise FileNotFoundError(f"Missing required config file: {path}")

    with open(path, encoding="utf-8") as f:

        cfg = yaml.safe_load(f) or {}

    if "tts" not in cfg:

        raise KeyError("Missing required section: tts")

    return cfg["tts"]


_cfg = _load_tts_config()

TTS_MODEL      = _cfg["piper_model"]
TTS_MODELS_DIR = _cfg["piper_models_dir"]
TTS_SPEED      = float(_cfg["piper_speed"])

# ElevenLabs — API key from .env (secret), rest from kira.yaml
_el_enabled   = _cfg.get("elevenlabs_enabled", False)
EL_API_KEY    = os.getenv("ELEVENLABS_API_KEY", "")
EL_VOICE_ID = _cfg["elevenlabs_voice_id"]
EL_MODEL_ID = _cfg["elevenlabs_model_id"]
EL_OUTPUT_FORMAT = _cfg.get("elevenlabs_output_format", "pcm_16000")
if EL_OUTPUT_FORMAT not in {"pcm_16000", "pcm_48000", "mp3_44100_128"}:
    raise ValueError("Unsupported ElevenLabs output format")
EL_SPEED = _cfg.get("elevenlabs_speed", 1.0)
if type(EL_SPEED) not in (int, float) or not 0.7 <= EL_SPEED <= 1.2:
    raise ValueError("tts.elevenlabs_speed must be a number between 0.7 and 1.2")
EL_SPEED = float(EL_SPEED)

# XTTS : local voice cloning (Coqui TTS)
XTTS_SPEAKER_WAV = _cfg["xtts_speaker_wav"]
XTTS_LANGUAGE    = _cfg["xtts_language"]

_voxtral_enabled = _cfg.get("voxtral_enabled", False)
if not isinstance(_voxtral_enabled, bool) or not isinstance(_el_enabled, bool):
    raise TypeError("Voice provider flags must be boolean")
if _voxtral_enabled and _el_enabled:
    raise ValueError("Select only one speech provider")
_zone = ZoneInfo(_cfg.get("voxtral_timezone", "Europe/Zurich")) if _voxtral_enabled else None
TTS_BACKEND = "voxtral" if _voxtral_enabled else "elevenlabs" if _el_enabled and EL_API_KEY else "piper"

# Cache TTS
TTS_CACHE_ENABLED = _cfg["cache_enabled"]
TTS_CACHE_DB      = _cfg["cache_db"]
PLAYBACK_LEAD_IN_MS = _cfg.get("playback_lead_in_ms", 0)
if type(PLAYBACK_LEAD_IN_MS) is not int or not 0 <= PLAYBACK_LEAD_IN_MS <= 500:
    raise ValueError("tts.playback_lead_in_ms must be an integer between 0 and 500")
        
_tts_cache: TTSCache | None = None


# ──------------------------- Cache TTS -------------------------

class TTSCache:
    """
    SQLite cache for frequent TTS responses.
    MD5 hash of the text → WAV bytes.
    Avoids calling ElevenLabs for the same phrases.
    Gain: 0ms instead of ~400ms for cached phrases.
    """
    def __init__(self):
        os.makedirs(os.path.dirname(TTS_CACHE_DB) or ".", exist_ok=True)
        self._conn = sqlite3.connect(TTS_CACHE_DB, check_same_thread=False)
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS tts_cache (
                hash     TEXT PRIMARY KEY,
                text     TEXT NOT NULL,
                wav      BLOB NOT NULL,
                backend  TEXT NOT NULL,
                hits     INTEGER DEFAULT 1,
                created  TEXT DEFAULT (datetime('now')),
                last_hit TEXT DEFAULT (datetime('now'))
            )
        """)
        self._conn.commit()
        count = self._conn.execute("SELECT COUNT(*) FROM tts_cache").fetchone()[0]
        print(f"✅ TTS Cache: {count} entries in database")

    def get(self, text: str, backend: str) -> bytes | None:
        key = hashlib.md5(f"{backend}:{text}".encode()).hexdigest()
        row = self._conn.execute(
            "SELECT wav FROM tts_cache WHERE hash=? AND backend=?", (key, backend)
        ).fetchone()
        if row:
            self._conn.execute(
                "UPDATE tts_cache SET hits=hits+1, last_hit=datetime('now') WHERE hash=?",
                (key,)
            )
            self._conn.commit()
            return bytes(row[0])
        return None

    def set(self, text: str, backend: str, wav: bytes):
        key = hashlib.md5(f"{backend}:{text}".encode()).hexdigest()
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO tts_cache (hash, text, wav, backend) VALUES (?,?,?,?)",
                (key, text[:200], wav, backend)
            )
            self._conn.commit()
        except (sqlite3.Error, OSError, ValueError) as e:
            print(f"⚠️  TTS Cache write error: {e}")

    def stats(self) -> dict:
        rows = self._conn.execute(
            "SELECT COUNT(*), SUM(hits), SUM(LENGTH(wav)) FROM tts_cache"
        ).fetchone()
        return {
            "entries":    rows[0] or 0,
            "total_hits": rows[1] or 0,
            "size_bytes": rows[2] or 0,
        }

    def clear(self):
        self._conn.execute("DELETE FROM tts_cache")
        self._conn.commit()


def _get_cache() -> TTSCache | None:
    global _tts_cache
    if not TTS_CACHE_ENABLED:
        return None
    if _tts_cache is None:
        try:
            _tts_cache = TTSCache()
        except (sqlite3.Error, OSError, ValueError) as e:
            print(f"⚠️  TTS Cache init failed: {e}")
    return _tts_cache


# ── Backend loader ─────────────────────────────────────────────────────────────

_backend_instance: voxtral.VoxtralBackend | _ElevenLabsBackend | _XTTSBackend | _PiperBackend | _ESpeakBackend | _NoneBackend | None = None

def _load_backend_unlocked():
    global _backend_instance
    if _backend_instance is not None:
        return _backend_instance
    if TTS_BACKEND == "voxtral":
        _backend_instance = voxtral.VoxtralBackend()
    elif TTS_BACKEND == "elevenlabs":
        _backend_instance = _ElevenLabsBackend()
    elif TTS_BACKEND == "xtts":
        _backend_instance = _XTTSBackend()
    elif TTS_BACKEND == "piper":
        _backend_instance = _PiperBackend()
    elif TTS_BACKEND == "espeak":
        _backend_instance = _ESpeakBackend()
    elif TTS_BACKEND == "none":
        _backend_instance = _NoneBackend()
    else:
        raise ValueError(f"TTS_BACKEND inconnu : '{TTS_BACKEND}'")
    print(f"✅ TTS backend chargé : {TTS_BACKEND}")
    return _backend_instance


_backend_lock = threading.Lock()


def _load_backend():
    """Thread-safe: the warm-up thread and a first request may race."""
    with _backend_lock:
        return _load_backend_unlocked()



# ── Interface publique ─────────────────────────────────────────────────────────

def _cache_backend_key(tone: str = "") -> str:
    """Pace changes must never reuse audio generated for another voice profile."""
    if TTS_BACKEND == "voxtral":
        return f"{voxtral.PROFILE}:{tone}"
    if TTS_BACKEND == "elevenlabs":
        return f"elevenlabs:{EL_MODEL_ID}:{EL_VOICE_ID}:{EL_OUTPUT_FORMAT}:{EL_SPEED!r}"
    return TTS_BACKEND


@timed("tts")
def synthesize(text: str) -> bytes | None:
    """
    Synthesizes text into mono PCM16 WAV at the configured provider rate.
    Checks the cache first — calls the backend only if absent.
    Returns None if backend=none.
    """
    if not text or not text.strip():
        return None

    clean = _clean_for_voice(text)
    cache = _get_cache()
    tone = voxtral.tone_at(_zone) if _zone is not None else ""
    profile = _cache_backend_key(tone)

    # Cache hit — 0ms instead of ~400ms ElevenLabs
    if cache:
        with span("tts_cache"):
            cached = cache.get(clean, profile)
        if cached:
            record("cache_hit", 0)
            print(f"TTS cache hit ({TTS_BACKEND})")
            return _prepare_playback(cached)

    # Cache miss — generate via the backend
    record("cache_miss", 0)
    backend = _load_backend()
    wav = backend.synthesize(clean, tone) if tone else backend.synthesize(clean)

    # Save to cache if successful
    if cache and wav and len(wav) > 44:
        cache.set(clean, profile, wav)

    return _prepare_playback(wav) if wav else wav


def stream_pcm(text: str, emit: Callable[[bytes], None]) -> None:
    if _zone is None:
        raise RuntimeError("Streaming requires Voxtral")
    clean = _clean_for_voice(text)
    tone = voxtral.tone_at(_zone)
    voice = _cache_backend_key(tone)
    profile = voice + f":stream:{voxtral.STREAM_WINDOW_MS}ms"
    cache = _get_cache()
    cached = cache.get(clean, profile) if cache else None
    if cache and cached is None:
        # Complete recordings retain the same voice, pace and tone across window sizes.
        cached = cache.get(clean, voice + ":stream:480ms")
    if cached:
        with wave.open(io.BytesIO(cached), "rb") as audio:
            if audio.getparams()[:3] != (1, 2, voxtral.RATE):
                raise ValueError("Invalid cached speech")
            while part := audio.readframes(8192):
                emit(part)
        return
    samples = bytearray()

    def forward(part: bytes) -> None:
        emit(part)
        if cache:
            samples.extend(part)

    _load_backend().stream(clean, tone, forward)
    if cache:
        cache.set(clean, profile, _pcm_to_wav(bytes(samples), voxtral.RATE))


def _prepare_playback(wav_bytes: bytes) -> bytes:
    """Let the satellite output settle without changing speech samples or pace."""
    if not PLAYBACK_LEAD_IN_MS:
        return wav_bytes
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as source:
            if source.getnchannels() != 1 or source.getsampwidth() != 2:
                raise ValueError("Playback preparation requires mono PCM16 WAV")
            rate = source.getframerate()
            if rate not in {8000, 16000, 22050, 24000, 32000, 44100, 48000}:
                raise ValueError("Unsupported playback sample rate")
            frames = source.getnframes()
            pcm = source.readframes(frames)
            if len(pcm) != frames * 2:
                raise ValueError("Playback WAV contains incomplete audio frames")
    except (wave.Error, EOFError):
        raise ValueError("Invalid playback WAV") from None
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(b"\x00\x00" * (rate * PLAYBACK_LEAD_IN_MS // 1000) + pcm)
    return output.getvalue()


def warmup() -> bool:
    if TTS_BACKEND == "none":
        return False
    backend = _load_backend()
    if TTS_BACKEND == "voxtral":
        return backend.ensure_ready()
    return True


def close_voice() -> None:
    if isinstance(_backend_instance, voxtral.VoxtralBackend):
        _backend_instance.close()


def cache_stats() -> dict:
    """TTS cache statistics."""
    cache = _get_cache()
    return cache.stats() if cache else {"entries": 0, "total_hits": 0, "size_bytes": 0}


def cache_clear():
    """Clears the TTS cache — called by DELETE /tts/cache."""
    cache = _get_cache()
    if cache:
        cache.clear()
        print("✅ TTS Cache cleared")


def backend_name() -> str:
    return TTS_BACKEND


def is_enabled() -> bool:
    return TTS_BACKEND != "none"


def _clean_for_voice(text: str) -> str:
    import re
    text = re.sub(r'\*+', '', text)
    text = re.sub(r'#{1,6}\s', '', text)
    text = re.sub(r'\[([^\]]+)\]\([^\)]+\)', r'\1', text)
    text = re.sub(r'`+', '', text)
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


# ── Backends ──────────────────────────────────────────────────────────────────

class _ElevenLabsBackend:
    """Reuse verified HTTPS and request satellite-rate PCM without transcoding."""

    def __init__(self):
        import requests

        if not EL_API_KEY:
            raise ValueError(
                "ELEVENLABS_API_KEY missing in .env\nAdd: ELEVENLABS_API_KEY=sk_..."
            )
        print(f"✅ ElevenLabs voice: {EL_VOICE_ID} | model: {EL_MODEL_ID}")
        self._session = requests.Session()
        atexit.register(self._session.close)

    def synthesize(self, text: str) -> bytes:
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{EL_VOICE_ID}"
        headers = {
            "xi-api-key": EL_API_KEY,
            "Content-Type": "application/json",
            "Accept": "application/octet-stream"
            if EL_OUTPUT_FORMAT.startswith("pcm_")
            else "audio/mpeg",
        }
        payload = {
            "text": text,
            "model_id": EL_MODEL_ID,
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.75,
                "speed": EL_SPEED,
            },
        }

        with span("tts_http"), self._session.post(
            url,
            params={"output_format": EL_OUTPUT_FORMAT},
            json=payload,
            headers=headers,
            timeout=(3.05, 15),
            verify=True,
            allow_redirects=False,
        ) as response:
            if response.status_code != 200:
                raise RuntimeError(f"ElevenLabs HTTP {response.status_code}")
            if "json" in response.headers.get("Content-Type", "").lower():
                raise RuntimeError("ElevenLabs returned a non-audio response")
            audio_bytes = response.content
        if not audio_bytes:
            raise RuntimeError("ElevenLabs returned 0 bytes")
        if EL_OUTPUT_FORMAT.startswith("pcm_"):
            return _pcm_to_wav(audio_bytes, int(EL_OUTPUT_FORMAT.removeprefix("pcm_")))
        return _mp3_to_wav(audio_bytes)


@timed("tts_convert")
def _pcm_to_wav(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    """Preserve PCM samples and declare their qualified provider rate in the WAV header."""
    if type(sample_rate) is not int or sample_rate not in {16000, 24000, 48000}:
        raise ValueError("Unsupported PCM sample rate")
    if not pcm_bytes or len(pcm_bytes) % 2:
        raise ValueError("Invalid PCM sample alignment")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(pcm_bytes)
    return buffer.getvalue()


@timed("tts_convert")
def _mp3_to_wav(mp3_bytes: bytes, target_rate: int = 16000) -> bytes:
    """Converts MP3 bytes to 16kHz mono 16-bit WAV via ffmpeg."""
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f_in:
        f_in.write(mp3_bytes)
        mp3_path = f_in.name
    wav_path = mp3_path.replace(".mp3", ".wav")
    try:
        subprocess.run([
            "ffmpeg", "-y", "-i", mp3_path,
            "-ar", str(target_rate),
            "-ac", "1",
            "-sample_fmt", "s16",
            wav_path
        ], check=True, capture_output=True)
        with open(wav_path, "rb") as f:
            return f.read()
    finally:
        os.unlink(mp3_path)
        if os.path.exists(wav_path):
            os.unlink(wav_path)


class _XTTSBackend:
    """Local TTS with voice cloning via Coqui XTTS v2."""

    def __init__(self):
        if not os.path.exists(XTTS_SPEAKER_WAV):
            raise FileNotFoundError(
                f"XTTS speaker sample not found: {XTTS_SPEAKER_WAV}\n"
                f"Run first: python3 extract_speaker_sample.py"
            )
        try:
            from TTS.api import TTS as CoquiTTS
        except ImportError:
            raise ImportError("Coqui TTS not installed — run: pip install TTS")

        print("⏳ Loading XTTS v2 (first launch ~30s)...")
        self._tts = CoquiTTS("tts_models/multilingual/multi-dataset/xtts_v2")
        print(f"✅ XTTS v2 ready — speaker: {XTTS_SPEAKER_WAV}")

    def synthesize(self, text: str) -> bytes:
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            self._tts.tts_to_file(
                text=text,
                speaker_wav=XTTS_SPEAKER_WAV,
                language=XTTS_LANGUAGE,
                file_path=tmp_path,
                speed=1.0,
            )
            with open(tmp_path, "rb") as f:
                wav_bytes = f.read()
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

        if len(wav_bytes) <= 44:
            raise RuntimeError(f"XTTS WAV empty: {len(wav_bytes)} bytes")

        wav_bytes = _resample_wav_to_16k(wav_bytes)
        duration = (len(wav_bytes) - 44) / (16000 * 2)
        print(f"  XTTS: {len(wav_bytes)} bytes WAV = {duration:.2f}s @ 16kHz")
        return wav_bytes


def _resample_wav_to_16k(wav_bytes: bytes) -> bytes:
    """Resample a WAV to 16kHz mono via ffmpeg."""
    import tempfile
    with tempfile.NamedTemporaryFile(suffix="_in.wav", delete=False) as f_in:
        f_in.write(wav_bytes)
        in_path = f_in.name
    out_path = in_path.replace("_in.wav", "_out.wav")
    try:
        subprocess.run([
            "ffmpeg", "-y", "-i", in_path,
            "-ar", "16000", "-ac", "1", "-sample_fmt", "s16",
            out_path,
        ], check=True, capture_output=True)
        with open(out_path, "rb") as f:
            return f.read()
    finally:
        for p in [in_path, out_path]:
            if os.path.exists(p):
                os.unlink(p)


class _PiperBackend:
    """TTS neural local via Piper."""

    def __init__(self):
        try:
            from piper import PiperVoice
            model_path = os.path.join(TTS_MODELS_DIR, f"{TTS_MODEL}.onnx")
            if not os.path.exists(model_path):
                raise FileNotFoundError(
                    f"Piper model not found: {model_path}\n"
                    f"Download: wget -P {TTS_MODELS_DIR} "
                    f"https://huggingface.co/rhasspy/piper-voices/resolve/main/"
                    f"fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx"
                )
            self._voice = PiperVoice.load(model_path)
        except ImportError:
            raise ImportError("pip install piper-tts")

    def synthesize(self, text: str) -> bytes:
        buf      = io.BytesIO()
        with wave.open(buf, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(self._voice.config.sample_rate)
            self._voice.synthesize_wav(text, wav_file)

        wav_bytes = buf.getvalue()
        if len(wav_bytes) <= 44:
            raise RuntimeError(f"Piper WAV empty: {len(wav_bytes)} bytes")

        sample_rate = self._voice.config.sample_rate
        duration    = (len(wav_bytes) - 44) / (sample_rate * 2)
        print(f"  Piper: {len(wav_bytes)} bytes WAV = {duration:.2f}s @ {sample_rate}Hz")
        return wav_bytes


class _ESpeakBackend:
    """Basic TTS via espeak — zero dependencies."""

    def __init__(self):
        r = subprocess.run(["which", "espeak-ng"], capture_output=True, check=False)
        self._cmd = "espeak-ng" if r.returncode == 0 else "espeak"

    def synthesize(self, text: str) -> bytes:
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            subprocess.run(
                [self._cmd, "-v", "fr", "-s", str(int(130 * TTS_SPEED)),
                 "-w", tmp_path, text],
                check=True, capture_output=True
            )
            with open(tmp_path, "rb") as f:
                return f.read()
        finally:
            os.unlink(tmp_path)


class _NoneBackend:
    """TTS disabled — satellite uses its fixed audio files."""

    def __init__(self):
        print("ℹ️  TTS disabled — satellite uses its fixed audio files")

    def synthesize(self, text: str) -> None:
        return None
