# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Require observed state rather than an accepted service request."""

import json
import re
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from requests import Response


def read_state_response(response: Response, entity_id: str) -> dict | None:
    if response.status_code != 200:
        return None
    body = response.raw.read(65537, decode_content=True)
    if len(body) > 65536:
        return None
    data = json.loads(body)
    if not isinstance(data, dict) or data.get("entity_id") != entity_id:
        return None
    attrs = data.get("attributes", {})
    if not isinstance(attrs, dict) or not isinstance(attrs.get("friendly_name", ""), str):
        return None
    return data


def confirm_states(
    entities: Sequence[str],
    expected: str,
    read: Callable[[str, float], str | None],
    *,
    timeout: float = 3,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    if (
        not entities
        or len(entities) > 64
        or expected not in {"on", "off"}
        or not 0 < timeout <= 5
        or any(
            re.fullmatch(r"(?:light|switch)\.[a-z0-9_]+", entity) is None
            for entity in entities
        )
    ):
        raise ValueError("Invalid state confirmation request")
    deadline = clock() + timeout
    while clock() < deadline:
        complete = True
        for entity in dict.fromkeys(entities):
            remaining = deadline - clock()
            if remaining <= 0:
                return False
            state = read(entity, min(remaining, 1))
            if state != expected:
                complete = False
        if complete:
            return clock() <= deadline
        remaining = deadline - clock()
        if remaining > 0:
            sleep(min(0.2, remaining))
    return False


def conversation_action_result(payload: object) -> tuple[bool, str | None]:
    if not isinstance(payload, dict) or not isinstance(payload.get("response"), dict):
        return False, None
    response = payload["response"]
    speech_data = response.get("speech")
    plain = speech_data.get("plain") if isinstance(speech_data, dict) else None
    speech = plain.get("speech") if isinstance(plain, dict) else None
    speech = speech if isinstance(speech, str) and speech.strip() else None
    if response.get("response_type") == "error":
        return False, speech
    data = response.get("data")
    if not isinstance(data, dict) or response.get("response_type") != "action_done":
        return False, None
    succeeded, failed = data.get("success"), data.get("failed")
    confirmed = (
        isinstance(succeeded, list)
        and bool(succeeded)
        and all(
            isinstance(target, dict)
            and isinstance(target.get("name"), str)
            and bool(target["name"].strip())
            and isinstance(target.get("type"), str)
            for target in succeeded
        )
        and isinstance(failed, list)
        and not failed
    )
    return confirmed, speech if confirmed else None
