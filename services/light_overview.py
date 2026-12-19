# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import re
from collections.abc import Mapping, Sequence
from typing import Any

from services.quick_replies import normalize

_LIGHT_ID = re.compile(r"(?:light|switch)\.[a-z0-9_]+")
_MAX_NAMES = 30


def _label(entity_id: str, attributes: dict) -> str:
    name = attributes.get("friendly_name")
    if isinstance(name, str) and name.strip():
        return " ".join(name.split())[:100]
    return entity_id.partition(".")[2].replace("_", " ")[:100]


def lights_on_reply(
    inventory: list[dict] | None,
    resources: Mapping[str, Any],
    groups: Mapping[str, list[str]],
    excluded: Sequence[str],
) -> str:
    prefixes = tuple(excluded)
    configured = {
        eid
        for group in groups.values()
        for eid in group
        if isinstance(eid, str)
        and _LIGHT_ID.fullmatch(eid)
        and not eid.startswith(prefixes)
    }
    keywords = {normalize(word) for word in resources["lamp_keywords"]}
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
    # Report members once even when several Home Assistant groups include them.
    for eid, members in aggregates.items():
        if not members.isdisjoint(observed):
            missing.update(members.difference(observed))
            lights.pop(eid)
    return _format(lights, bool(missing), resources["lights_on_overview"])


def _format(
    lights: dict[str, tuple[str, object]], missing: bool, messages: Mapping[str, str]
) -> str:
    verified = sum(state in ("on", "off") for _, state in lights.values())
    if not verified:
        return messages["unavailable"]
    partial = missing or verified != len(lights)
    names = sorted(
        (name for name, state in lights.values() if state == "on"), key=str.casefold
    )
    if names:
        labels = names[:_MAX_NAMES]
        if len(names) > _MAX_NAMES:
            labels.append(messages["more"].format(count=len(names) - _MAX_NAMES))
        template = messages["single" if len(names) == 1 else "multiple"]
        reply = template.format(count=len(names), names=", ".join(labels))
    else:
        reply = messages["none_verified" if partial else "none"]
    return f"{reply} {messages['partial']}" if partial else reply
