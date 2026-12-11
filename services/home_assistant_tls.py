# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Reject plaintext endpoints and preserve certificate checks for Home Assistant."""

from pathlib import Path
from typing import TypedDict
from urllib.parse import urlsplit


class RequestOptions(TypedDict):
    verify: str | bool
    allow_redirects: bool


def request_options(url: str, ca_bundle: str = "") -> RequestOptions:
    if not isinstance(url, str):
        raise TypeError("Home Assistant URL must be a string")
    if any(char.isspace() for char in url):
        raise ValueError("Home Assistant URL must be a valid HTTPS URL")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https" or not parsed.hostname
        or parsed.username is not None or parsed.password is not None
        or parsed.fragment or parsed.query
        or (parsed.port is not None and not 1 <= parsed.port <= 65535)
    ):
        raise ValueError("Home Assistant requires HTTPS without URL credentials or redirects")
    if not isinstance(ca_bundle, str):
        raise TypeError("Home Assistant CA bundle must be a path string")
    if ca_bundle:
        path = Path(ca_bundle).expanduser()
        if not path.is_file():
            raise ValueError("Home Assistant CA bundle is unavailable")
        return {"verify": str(path), "allow_redirects": False}
    return {"verify": True, "allow_redirects": False}
