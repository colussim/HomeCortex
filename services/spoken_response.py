# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Keep generated reference footers in written answers without speaking their URLs."""

import re
from collections.abc import Mapping

_LINK = r"\[[^\[\]\n]+\]\(https://[^\s()]+\)"
_REFERENCES = re.compile(_LINK + r"(?:\s*,\s*" + _LINK + r")*")


def spoken_text(text: str, resources: Mapping[str, object]) -> str:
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
    if len(footer) > 8192 or not footer.startswith(prefix) or not footer.endswith(suffix):
        return text
    references = footer[len(prefix):len(footer) - len(suffix) if suffix else None]
    if not _REFERENCES.fullmatch(references):
        return text
    return body.rstrip()
