# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT


import asyncio
import base64
import json
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing, nullcontext, suppress
from typing import Any

from starlette.responses import StreamingResponse

from services.chat_stream import streaming_chat
from services.inference_profile import spoken_summary
from services.voice_preview import VoiceAdmission
from services.voice_sentences import VoiceSentences
from transport.speech_response import Emitter, speech_frames

VOICE_TYPE = "application/vnd.kira.voice+ndjson"


def _first_frame(text_ready: bool, elapsed: float) -> bytes:
    if text_ready and elapsed <= 0.65:
        return b'{"startup":"ready","pcm":"'
    # A slow first window may indicate contention with the language model.
    if elapsed <= 0.5:
        return b'{"startup":"flow","pcm":"'
    if elapsed <= 0.65:
        return b'{"startup":"guarded","pcm":"'
    if text_ready:
        return b'{"startup":"settling","pcm":"'
    return b'{"pcm":"'


async def _audio(
    text: str,
    synthesize: Callable[[str, Emitter], Awaitable[None]],
    priority: VoiceAdmission | None,
) -> AsyncGenerator[bytes]:
    async with aclosing(speech_frames(lambda emit: synthesize(text, emit))) as frames:
        with priority.opening() if priority else nullcontext():
            block = await anext(frames, None)
        while block is not None:
            if len(block) == 4:
                return
            yield block[4:]
            block = await anext(frames, None)
    raise RuntimeError("Incomplete sentence audio")


def voice_response(
    operation: Callable[[], Awaitable[dict[str, Any]]],
    spoken: Callable[[str], str],
    synthesize: Callable[[str, Emitter], Awaitable[None]],
    admission: VoiceAdmission | None = None,
) -> StreamingResponse:
    stream = VoiceSentences()
    started = stream.started
    timing = stream.timing

    async def produce() -> None:
        # Keep the prediction budget for audible text in this request only.
        with streaming_chat(stream), spoken_summary():
            result = await operation()
        timing["text_ms"] = round((time.monotonic() - started) * 1000)
        await asyncio.to_thread(stream.finish, result, spoken(result.get("reply", "")))

    async def events() -> AsyncGenerator[bytes]:
        producer = asyncio.create_task(produce())
        interrupted = False
        total = 0
        try:
            while True:
                item = await asyncio.to_thread(stream.next_audio, bool(total))
                if item is None:
                    if producer.done() and stream.events.empty():
                        await producer
                        return
                    continue
                if "result" in item:
                    if total:
                        item["timing"] = timing
                    if interrupted:
                        item["interrupted"] = True
                    yield (json.dumps(item, ensure_ascii=False) + "\n").encode()
                    return
                if interrupted:
                    continue
                try:
                    requested = time.monotonic()
                    stream.mark("speech_request_ms")
                    priority = None if total else admission
                    async with aclosing(
                        _audio(item["sentence"], synthesize, priority)
                    ) as audio:
                        async for block in audio:
                            prefix = b'{"pcm":"'
                            if not total:
                                now = time.monotonic()
                                timing["audio_ms"] = round((now - started) * 1000)
                                timing["synthesis_ms"] = round((now - requested) * 1000)
                                prefix = _first_frame(
                                    "text_ms" in timing, now - requested
                                )
                            total += len(block)
                            if total > 180 * 48000:
                                raise ValueError("Voice response exceeds limit")
                            yield prefix + base64.b64encode(block) + b'"}\n'
                except OSError, RuntimeError, ValueError:
                    interrupted = True
                    logging.getLogger(__name__).warning("Voice playback interrupted")
        finally:
            stream.cancelled.set()
            producer.cancel()
            with suppress(asyncio.CancelledError):
                await producer

    return StreamingResponse(
        events(),
        media_type=VOICE_TYPE,
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "X-Content-Type-Options": "nosniff",
        },
    )
