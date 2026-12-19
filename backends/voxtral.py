# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

"""Local Voxtral synthesis in a private interpreter with its own MLX runtime."""

import atexit
import io
import os
import re
import socket
import subprocess
import sys
import threading
import time
import wave
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1] / "models" / "voxtral"
RATE = 24000
STREAM_WINDOW_MS = 320
MAX_TEXT = 32000
MAX_PCM = 480 * RATE * 2
PROFILE = "voxtral:2603-4bit:fr_female:0.95:v1"
# Subtle equalization preserves the speaker and the words at each transition.
TONES = {
    "morning": "treble=g=1.5:f=3500",
    "day": "anull",
    "evening": "bass=g=1.5:f=220,treble=g=-1.5:f=3500",
    "night": "bass=g=1.5:f=220,treble=g=-2.5:f=3200,volume=-2dB",
}


def tone_at(zone: ZoneInfo) -> str:
    hour = datetime.now(zone).hour
    if 6 <= hour < 11:
        return "morning"
    if 11 <= hour < 18:
        return "day"
    if 18 <= hour < 22:
        return "evening"
    return "night"


def _read(channel: socket.socket, size: int, deadline: float | None) -> bytes:
    data = bytearray()
    while len(data) < size:
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Voxtral deadline exceeded")
            channel.settimeout(remaining)
        block = channel.recv(min(65536, size - len(data)))
        if not block:
            raise EOFError("Voxtral channel closed")
        data.extend(block)
    return bytes(data)


def _receive(
    channel: socket.socket, limit: int, deadline: float | None = None
) -> bytes:
    size = int.from_bytes(_read(channel, 4, deadline), "big")
    if not 0 < size <= limit:
        raise ValueError("Invalid Voxtral frame size")
    return _read(channel, size, deadline)


def _send(channel: socket.socket, data: bytes) -> None:
    channel.sendall(len(data).to_bytes(4, "big"))
    channel.sendall(data)


def _command(tone: str, *, streaming: bool = False) -> list[str]:
    filters = f"atempo=0.95,{TONES[tone]},volume=3dB,alimiter=limit=0.94:level=false:latency=true"
    if streaming:
        # Feed the tempo filter every 20 ms without padding the last frame.
        filters = "asetnsamples=n=480:p=0," + filters
    return [
        "/opt/homebrew/bin/ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-probesize",
        "32",
        "-analyzeduration",
        "0",
        "-f",
        "s16le",
        "-ar",
        str(RATE),
        "-ac",
        "1",
        "-i",
        "pipe:0",
        "-af",
        filters,
        "-flush_packets",
        "1",
        "-f",
        "s16le",
        "pipe:1",
    ]


def _render(pcm: bytes, tone: str) -> bytes:
    if len(pcm) % 2 or len(pcm) < RATE // 2 or not any(pcm):
        raise ValueError("Invalid Voxtral output")
    result = subprocess.run(
        _command(tone), input=pcm, capture_output=True, check=True, timeout=10
    )
    if not result.stdout or len(result.stdout) % 2:
        raise ValueError("Invalid Voxtral playback audio")
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setparams((1, 2, RATE, 0, "NONE", "NONE"))
        target.writeframes(result.stdout)
    return output.getvalue()


class VoxtralBackend:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._child: subprocess.Popen[bytes] | None = None
        self._channel: socket.socket | None = None
        atexit.register(self.close)

    def _connect(self) -> socket.socket:
        if self._child is not None and self._child.poll() is not None:
            self._stop()
        if self._channel is not None:
            return self._channel
        parent, child = socket.socketpair()
        self._channel = parent
        with child:
            # Only the inherited descriptor carries text. The child needs no Core credentials.
            self._child = subprocess.Popen(
                [
                    str(ROOT / "runtime/bin/python"),
                    "-I",
                    "-B",
                    str(Path(__file__).resolve()),
                    str(child.fileno()),
                ],
                pass_fds=(child.fileno(),),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={
                    "HOME": str(Path.home()),
                    "PATH": "/opt/homebrew/bin:/usr/bin:/bin",
                    "HF_HOME": str(ROOT / "cache"),
                    "HF_HUB_OFFLINE": "1",
                    "HF_HUB_DISABLE_TELEMETRY": "1",
                    "TOKENIZERS_PARALLELISM": "false",
                    "TRANSFORMERS_OFFLINE": "1",
                    "DO_NOT_TRACK": "1",
                },
            )
        return parent

    def _stop(self) -> None:
        if self._channel is not None:
            self._channel.close()
            self._channel = None
        if self._child is not None:
            try:
                self._child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._child.kill()
                self._child.wait()
            self._child = None

    def close(self) -> None:
        with self._lock:
            self._stop()

    def ensure_ready(self) -> bool:
        with self._lock:
            if self._child is not None and self._child.poll() is None:
                return False
            # Exercise lazy MLX kernels and the audio filter without caching or playback.
            self.stream("Kira.", "day", lambda _: None)
            return True

    def synthesize(self, text: str, tone: str) -> bytes:
        if not text.strip() or len(text) > 8000 or tone not in TONES:
            raise ValueError("Invalid Voxtral request")
        with self._lock:
            try:
                channel = self._connect()
                channel.settimeout(5)
                _send(channel, text.encode())
                pcm = _receive(channel, MAX_PCM, time.monotonic() + 90)
            except (OSError, EOFError, ValueError) as exc:
                self._stop()
                raise RuntimeError("Local Voxtral synthesis failed") from exc
        return _render(pcm, tone)

    def stream(self, text: str, tone: str, emit: Callable[[bytes], None]) -> None:
        if not text.strip() or len(text) > 8000 or tone not in TONES:
            raise ValueError("Invalid streaming request")
        with self._lock:
            complete = False
            try:
                channel = self._connect()
                channel.settimeout(5)
                _send(channel, b"\xff" + tone.encode() + b"\x00" + text.encode())
                deadline = time.monotonic() + 90
                total = 0
                while True:
                    block = _receive(channel, 65536, deadline)
                    if block == b"\x00":
                        if total < RATE // 2:
                            raise ValueError("Missing streaming audio")
                        complete = True
                        return
                    total += len(block)
                    if len(block) % 2 or total > 180 * RATE * 2:
                        raise ValueError("Invalid streaming audio")
                    emit(block)
            finally:
                # A cancelled response must never leave samples for the next request.
                if not complete:
                    self._stop()


def _segments(text: str) -> list[str]:
    parts = []
    while len(text) > 220:
        matches = list(re.finditer(r"(?<=[.!?…])\s+", text[:221]))
        end = matches[-1].start() if matches else text.rfind(" ", 0, 221)
        if end <= 0:
            end = 220
        parts.append(text[:end])
        text = text[end:].lstrip()
    if text:
        parts.append(text)
    return parts


def _chunks(model: Any, mx: Any, text: str, stream: bool) -> Iterator[bytes]:
    import numpy as np

    total = 0
    for part in _segments(text):
        mx.random.seed(42)
        output = model.generate(
            text=part,
            voice="fr_female",
            max_tokens=600,
            verbose=False,
            stream=stream,
            streaming_interval=STREAM_WINDOW_MS / 1000 if stream else 0.64,
        )
        start = total
        for chunk in output:
            audio = np.asarray(chunk.audio.astype(mx.float32)).reshape(-1)
            if chunk.sample_rate != RATE or not np.isfinite(audio).all():
                raise ValueError("Invalid Voxtral samples")
            total += audio.size * 2
            if total > MAX_PCM:
                raise ValueError("Voxtral response too long")
            if audio.size:
                yield (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
        if total == start:
            raise ValueError("Missing Voxtral segment")


def _generate(model: Any, mx: Any, text: str) -> bytes:
    return b"".join(_chunks(model, mx, text, False))


def _drain(channel: socket.socket, fd: int) -> None:
    while block := os.read(fd, 8192):
        _send(channel, block)


def _filtered(channel: socket.socket, tone: str, chunks: Iterator[bytes]) -> None:
    # Keep filter state across codec frames and drain the output concurrently.
    with subprocess.Popen(
        _command(tone, streaming=True), stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        if proc.stdout is None or proc.stdin is None:
            raise RuntimeError("Missing audio pipe")
        with ThreadPoolExecutor(max_workers=1) as pool:
            reader = pool.submit(_drain, channel, proc.stdout.fileno())
            try:
                for block in chunks:
                    if reader.done():
                        reader.result()
                        raise RuntimeError("Audio filter ended early")
                    proc.stdin.write(block)
                    proc.stdin.flush()
            finally:
                proc.stdin.close()
            reader.result()
        if proc.wait(timeout=5):
            raise RuntimeError("Audio filter failed")
    _send(channel, b"\x00")


def _serve(channel: socket.socket) -> None:
    import mlx.core as mx
    from mlx_audio.tts.utils import load_model

    mx.set_cache_limit(256 << 20)
    mx.set_memory_limit(6 << 30)
    weights = ROOT / "weights"
    if not (weights / "voice_embedding/fr_female.safetensors").is_file():
        raise FileNotFoundError("Missing French Voxtral voice")
    model = load_model(str(weights))
    while True:
        try:
            request = _receive(channel, MAX_TEXT + 16)
        except EOFError:
            return
        if request.startswith(b"\xff"):
            tone, text = request[1:].split(b"\x00", 1)
            _filtered(channel, tone.decode(), _chunks(model, mx, text.decode(), True))
        else:
            _send(channel, _generate(model, mx, request.decode()))


if __name__ == "__main__":
    os.umask(0o077)
    with socket.socket(fileno=int(sys.argv[1])) as inherited:
        _serve(inherited)
