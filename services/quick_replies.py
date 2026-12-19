# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Match complete social requests without consuming compound instructions."""

import re
import unicodedata
from collections.abc import Mapping, Sequence


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return re.sub(r"[^a-z0-9]+", " ", "".join(
        character for character in decomposed if not unicodedata.combining(character)
    )).strip()


class QuickReplies:
    def __init__(self, resources: Mapping, names: Sequence[str]):
        data = resources.get("quick_replies", {})
        if not isinstance(data, Mapping):
            raise TypeError("Quick reply resources must be a mapping")
        self.phrases: dict[str, set[str]] = {}
        self.replies: dict[str, str] = {}
        for kind in ("identity", "time", "date", "thanks", "compliment", "goodbye"):
            section = data.get(kind, {})
            if not isinstance(section, Mapping):
                raise TypeError("Quick reply sections must be mappings")
            phrases = section.get("phrases", [])
            if not isinstance(phrases, list) or any(
                not isinstance(phrase, str) or not normalize(phrase) for phrase in phrases
            ):
                raise ValueError("Quick reply phrases must be nonempty strings")
            self.phrases[kind] = {normalize(phrase) for phrase in phrases}
            if kind not in {"time", "date"}:
                reply = section.get("reply", "")
                if not isinstance(reply, str) or (phrases and not reply.strip()):
                    raise ValueError("Quick reply text must be nonempty")
                self.replies[kind] = reply
        prefixes = data.get("address_prefixes", [])
        if not isinstance(prefixes, list) or any(not isinstance(item, str) for item in prefixes):
            raise ValueError("Quick reply address prefixes must be strings")
        self.names = {normalize(name) for name in names if normalize(name)}
        self.addresses = sorted({
            normalize(prefix + " " + name)
            for prefix in ["", *prefixes] for name in self.names
        }, key=len, reverse=True)

    def match(self, text: str) -> str | None:
        candidate = normalize(text)
        for address in self.addresses:
            if candidate.startswith(address + " "):
                candidate = candidate[len(address) + 1:]
                break
        for kind, phrases in self.phrases.items():
            if candidate in phrases:
                return kind
            if kind == "thanks" and any(
                candidate == phrase + " " + name
                for phrase in phrases for name in self.names
            ):
                return kind
        return None
