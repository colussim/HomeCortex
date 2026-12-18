# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Validate conditional updates to a single stored memory."""

import json
import re
import unicodedata

from fastapi import HTTPException, Request


async def memory_change(request: Request, key: str) -> tuple[str, str | None]:
    if not re.fullmatch(r"(note|fact)-[1-9][0-9]{0,18}", key):
        raise HTTPException(400, "Invalid memory identifier")
    versions = request.headers.getlist("if-match")
    if len(versions) != 1 or not re.fullmatch(r'"[a-f0-9]{64}"', versions[0]):
        raise HTTPException(428, "A single memory revision is required")
    revision = versions[0][1:-1]
    if request.method == "DELETE":
        return revision, None
    if (
        request.headers.get("content-type", "").split(";")[0].strip()
        != "application/json"
    ):
        raise HTTPException(415, "Expected JSON")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 8192:
            raise HTTPException(413, "Memory request exceeds its bound")
        body.extend(chunk)
    try:
        data = json.loads(body)
        if not isinstance(data, dict) or data.keys() != {"content"}:
            raise ValueError("Invalid fields")
        content = data["content"]
        if (
            not isinstance(content, str)
            or not 1 <= len(content.strip()) <= 500
            or any(
                unicodedata.category(char) in {"Cc", "Cs", "Zl", "Zp"}
                for char in content
            )
        ):
            raise ValueError("Invalid memory text")
        return revision, content.strip()
    except (ValueError, RecursionError) as error:
        raise HTTPException(400, "Invalid memory content") from error
