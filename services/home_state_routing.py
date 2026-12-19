# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import re
from collections.abc import Iterable, Mapping, Sequence
from enum import Enum
from typing import Any

from services.home_command_routing import HomeCommandRouting
from services.quick_replies import normalize


class StateOverview(Enum):
    LIGHTS_ON = "lights_on"


def _contains(plain: str, phrases: Iterable[str]) -> bool:
    return any(
        f" {phrase} " in plain for item in phrases if (phrase := normalize(item))
    )


def _target(text: str, phrases: Iterable[str]) -> str:
    for phrase in sorted({normalize(item) for item in phrases}, key=len, reverse=True):
        if phrase:
            text = text.replace(f" {phrase} ", " ")
    return text.strip()


def state_targets(
    text: str,
    resources: Mapping[str, Any],
    commands: HomeCommandRouting,
    names: Mapping[str, set[str]],
    aliases: Mapping[str, str],
    groups: Mapping[str, list[str]],
) -> tuple[str, ...] | StateOverview | None:
    """Return None for other intents and an empty tuple for an unresolved state request."""
    if commands.is_command(text):
        return None
    policy = resources["device_state"]
    plain = f" {normalize(text)} "
    overview = resources.get("lights_on_overview")
    if overview:
        question_text = _target(
            plain, [*commands.wake_phrases, *commands.prefixes, *overview["modifiers"]]
        )
        if any(
            question_text == normalize(template.format(lights=noun))
            for template in overview["questions"]
            for noun in overview["nouns"]
        ):
            return StateOverview.LIGHTS_ON
    explicit = _contains(
        plain, resources["state_question_keywords"] + policy["requests"]
    )
    if not explicit and _contains(plain, policy["advice"]):
        return None
    predicate = _contains(plain, policy["predicates"])
    question = "?" in text or _contains(
        plain, resources["question_markers"] + resources["sensor_question_markers"]
    )
    if not (explicit or predicate or question):
        return None

    target = _target(
        plain,
        [
            *commands.wake_phrases,
            *commands.prefixes,
            *policy["requests"],
            *policy["predicates"],
            *policy["fillers"],
            *resources["question_markers"],
            *resources["sensor_question_markers"],
        ],
    )
    synonyms = {normalize(k): normalize(v) for k, v in resources["synonyms"].items()}
    articles = {normalize(word) for word in policy["articles"]}

    def canonical(name: str) -> str:
        return " ".join(
            synonyms.get(word, word)
            for word in normalize(name).split()
            if word not in articles
        )

    key = canonical(target)
    if key:
        # A current device name can also be a command group or an obsolete registry alias.
        current = {
            eid for name, ids in names.items() if canonical(name) == key for eid in ids
        }
        configured = [ids for name, ids in groups.items() if canonical(name) == key]
        if current or configured:
            return _resolve(current, configured)
        matches = {eid for name, eid in aliases.items() if canonical(name) == key}
        if matches:
            return _resolve(matches, [])

    device = _contains(plain, [*commands.generic_targets, *policy["devices"]])
    sensor = question and _contains(plain, policy["measurements"])
    if (
        explicit
        or (predicate and (device or not key))
        or (sensor and not _contains(plain, resources["weather_keywords"]))
    ):
        return ()
    return None


def _resolve(current: set[str], groups: Sequence[list[str]]) -> tuple[str, ...]:
    if len(current) == 1:
        return tuple(current)
    if len(groups) != 1:
        return ()
    members = groups[0]
    if (
        not isinstance(members, list)
        or not 0 < len(members) <= 8
        or any(
            not isinstance(eid, str)
            or not re.fullmatch(r"(?:light|switch)\.[a-z0-9_]+", eid)
            for eid in members
        )
    ):
        return ()
    if current and (len(members) != 1 or members[0] not in current):
        return ()
    return tuple(dict.fromkeys(members))
