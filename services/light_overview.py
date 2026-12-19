# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from services.light_followup import Targets
from services.quick_replies import normalize

_LIGHT_ID = re.compile(r"(?:light|switch)\.[a-z0-9_]+")
_MAX_NAMES = 30


def _label(entity_id: str, attributes: dict) -> str:
    name = attributes.get("friendly_name")
    if isinstance(name, str) and name.strip():
        return " ".join(name.split())[:100]
    return entity_id.partition(".")[2].replace("_", " ")[:100]


@dataclass(frozen=True)
class LightOverview:
    reply: str
    targets: Targets = ()
    inactive: frozenset[tuple[str, str]] = frozenset()


def light_overview(
    inventory: list[dict] | None,
    resources: Mapping[str, Any],
    groups: Mapping[str, list[str]],
    excluded: Sequence[str],
) -> LightOverview:
    messages = resources["lights_on_overview"]
    ignored = tuple(
        f" {normalize(term)} " for term in messages.get("excluded_terms", ())
    )
    prefixes = tuple(excluded)
    configured = {
        eid
        for group in groups.values()
        for eid in group
        if isinstance(eid, str)
        and _LIGHT_ID.fullmatch(eid)
        and not eid.startswith(prefixes)
    }
    keywords = {
        normalize(word)
        for word in messages.get("switch_keywords", resources["lamp_keywords"])
    }
    lights: dict[str, tuple[str, object]] = {}
    aggregates: dict[str, set[str]] = {}
    for item in inventory or []:
        if not isinstance(item, dict):
            continue
        eid = item.get("entity_id")
        if (
            not isinstance(eid, str)
            or not _LIGHT_ID.fullmatch(eid)
            or eid.startswith(prefixes)
        ):
            continue
        attributes = item.get("attributes")
        if not isinstance(attributes, dict):
            attributes = {}
        label = _label(eid, attributes)
        description = f" {normalize(label)} {normalize(eid.partition('.')[2])} "
        if any(term in description for term in ignored):
            configured.discard(eid)
            continue
        if (
            eid.startswith("switch.")
            and eid not in configured
            and keywords.isdisjoint(normalize(label).split())
        ):
            continue
        lights[eid] = label, item.get("state")
        members = attributes.get("entity_id")
        if isinstance(members, list):
            aggregates[eid] = {member for member in members if isinstance(member, str)}

    observed = set(lights)
    missing = configured.difference(observed)
    # A group can include devices outside the spoken selection.
    for eid, members in aggregates.items():
        lights.pop(eid)
        if not members or members.isdisjoint(observed):
            missing.add(eid)
    return _format(lights, bool(missing), messages)


def _format(
    lights: dict[str, tuple[str, object]], missing: bool, messages: Mapping[str, str]
) -> LightOverview:
    verified = sum(state in ("on", "off") for _, state in lights.values())
    if not verified:
        return LightOverview(messages["unavailable"])
    inactive = frozenset(
        (eid, name) for eid, (name, state) in lights.items() if state == "off"
    )
    partial = missing or verified != len(lights)
    active = sorted(
        ((eid, name) for eid, (name, state) in lights.items() if state == "on"),
        key=lambda pair: pair[1].casefold(),
    )
    if not active:
        return LightOverview(
            messages["none_verified" if partial else "none"], inactive=inactive
        )
    shown = active[:_MAX_NAMES]
    labels = [name for _, name in shown]
    unique = len({label.casefold() for label in labels}) == len(labels)
    if len(active) > _MAX_NAMES:
        labels.append(messages["more"].format(count=len(active) - _MAX_NAMES))
    key = "single" if len(active) == 1 else "multiple"
    if partial and "partial_" + key in messages:
        key = "partial_" + key
    reply = messages[key].format(count=len(active), names=", ".join(labels))
    if partial and "partial_single" not in messages:
        reply += " " + messages["partial"]
    return LightOverview(reply, tuple(shown) if unique else (), inactive)
