# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Adapt clock replies and generated reference footers for speech."""

import re
from collections.abc import Mapping

_LINK = r"\[[^\[\]\n]+\]\(https://[^\s()]+\)"
_REFERENCES = re.compile(_LINK + r"(?:\s*,\s*" + _LINK + r")*")


def _spoken_clock(text: str, clock: Mapping) -> str:
    # Match only a complete generated answer and keep its original minute on replay.
    digits = re.findall(r"[0-9]{2}", text)
    if len(digits) != 2:
        return text
    h, m = map(int, digits)
    if h >= 24 or m >= 60 or text != clock["display"].format(h=h, m=m):
        return text
    if not m and h in clock["special"]:
        return clock["special"][h]
    hour = clock["hours"][h]
    period = clock["periods"][h // 12]
    if not m:
        return clock["exact"].format(hour=hour, period=period)
    if m < 20:
        minute = clock["small"][m]
        if m < 10 and "single_digit" in clock:
            minute = clock["single_digit"].format(minute=minute)
    else:
        tens, units = divmod(m, 10)
        minute = clock["tens"][tens - 2]
        if units:
            joiner = clock["join_one" if units == 1 else "join"]
            minute += joiner + clock["small"][units]
    template = clock["one" if m == 1 else "past"]
    return template.format(hour=hour, minute=minute, period=period)


def spoken_text(text: str, resources: Mapping[str, object]) -> str:
    clock = resources.get("clock")
    if isinstance(clock, Mapping) and len(text) <= 80:
        text = _spoken_clock(text, clock)
    template = resources.get("search_sources")
    if template is None:
        return text
    if not isinstance(template, str):
        raise TypeError("Search source presentation must be a string")
    prefix, marker, suffix = template.partition("{sources}")
    if not marker or any(character in prefix + suffix for character in "{}"):
        raise ValueError("Search source presentation must contain one sources field")
    parts = text.rstrip().rsplit("\n", 1)
    if len(parts) != 2:
        return text
    body, footer = parts
    if (
        len(footer) > 8192
        or not footer.startswith(prefix)
        or not footer.endswith(suffix)
    ):
        return text
    references = footer[len(prefix) : len(footer) - len(suffix) if suffix else None]
    if not _REFERENCES.fullmatch(references):
        return text
    return body.rstrip()
