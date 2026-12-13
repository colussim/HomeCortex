# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Send optional progress headers while preserving the final JSON response."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import suppress
from typing import Any

from starlette.exceptions import HTTPException
from starlette.responses import StreamingResponse

from services.inference_progress import inference_progress


async def _finish(producer: asyncio.Task[dict[str, Any]]) -> AsyncIterator[bytes]:
    try:
        result = await producer
    except (HTTPException, OSError, RuntimeError, ValueError, TypeError) as error:
        logging.getLogger(__name__).warning(
            "Inference response failed after progress headers",
            extra={"error_type": type(error).__name__},
        )
        result = {"status": "error", "error_code": "processing_failed"}
    finally:
        if not producer.done():
            producer.cancel()
            with suppress(asyncio.CancelledError):
                await producer
    yield json.dumps(result, ensure_ascii=False).encode("utf-8")


async def inference_response(
    operation: Callable[[], Coroutine[Any, Any, dict[str, Any]]],
    *,
    enabled: bool,
    language: str,
    delay_seconds: float = 0,
) -> dict[str, Any] | StreamingResponse:
    if not enabled:
        return await operation()
    started = asyncio.Event()
    loop = asyncio.get_running_loop()
    def notify() -> None:
        loop.call_soon_threadsafe(started.set)

    with inference_progress(notify):
        producer = asyncio.create_task(operation())
    notification = asyncio.create_task(started.wait())
    try:
        await asyncio.wait(
            (producer, notification), return_when=asyncio.FIRST_COMPLETED
        )
        if not producer.done() and delay_seconds:
            await asyncio.wait((producer,), timeout=delay_seconds)
        if producer.done():
            return await producer
    except asyncio.CancelledError:
        producer.cancel()
        with suppress(asyncio.CancelledError):
            await producer
        raise
    finally:
        notification.cancel()
        with suppress(asyncio.CancelledError):
            await notification
    selected_language = language if language in {"en", "fr"} else "en"
    return StreamingResponse(
        _finish(producer),
        media_type="application/json",
        headers={
            "X-Kira-Progress": "thinking-" + selected_language,
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
