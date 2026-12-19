# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Adapt clock and date replies and generated reference footers for speech."""

import re
from collections.abc import Mapping
from datetime import date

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


def _under_hundred(value: int, words: Mapping) -> str:
    if value in words["exceptions"]:
        return words["exceptions"][value]
    if value < 20:
        return words["numbers"][value]
    base = max(number for number in words["tens"] if number <= value)
    prefix = words["tens"][base]
    if value == base:
        return prefix
    join = words["conjunction"] if value in words["joined"] else "-"
    return prefix + join + words["numbers"][value - base]


def _spoken_year(year: int, words: Mapping) -> str:
    thousands, remainder = divmod(year, 1000)
    hundreds, units = divmod(remainder, 100)
    parts = []
    if thousands:
        template = words["thousand" if thousands == 1 else "thousands"]
        parts.append(template.format(count=words["numbers"][thousands]))
    if hundreds:
        key = "hundreds" if units else "exact_hundreds"
        template = words["hundred" if hundreds == 1 else key]
        parts.append(template.format(count=words["numbers"][hundreds]))
    if units:
        parts.append(_under_hundred(units, words))
    return " ".join(parts)


def _spoken_date(text: str, responses: Mapping, words: Mapping) -> str:
    fields = re.findall(r"[0-9]+", text)
    if len(fields) != 2 or len(fields[0]) > 2 or len(fields[1]) != 4:
        return text
    day, year = map(int, fields)
    template = responses["date_format"]
    for index, month in enumerate(responses["months"], start=1):
        if month not in text:
            continue
        try:
            reading = date(year, index, day)
        except ValueError:
            continue
        weekday = responses["weekdays"][reading.weekday()]
        if template.format(weekday=weekday, day=day, month=month, year=year) == text:
            spoken_day = words["days"].get(day) or _under_hundred(day, words)
            return template.format(
                weekday=weekday,
                day=spoken_day,
                month=month,
                year=_spoken_year(year, words),
            )
    return text


def spoken_text(text: str, resources: Mapping[str, object]) -> str:
    words, responses = resources.get("date_speech"), resources.get("responses")
    if (
        len(text) <= 120
        and isinstance(words, Mapping)
        and isinstance(responses, Mapping)
    ):
        text = _spoken_date(text, responses, words)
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
