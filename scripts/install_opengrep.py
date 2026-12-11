# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import argparse
import hashlib
import json
import os
import platform
import ssl
import tempfile
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
MAX_BINARY_BYTES = 128 * 1024 * 1024


class HTTPSRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        request: urllib.request.Request,
        response: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> urllib.request.Request | None:
        if urlsplit(new_url).scheme != "https":
            raise ValueError("Scanner downloads require HTTPS redirects.")
        return super().redirect_request(
            request, response, code, message, headers, new_url
        )


def install_release(release: dict, directory: Path, system: str, machine: str) -> Path:
    artifact = release["platforms"][f"{system.lower()}-{machine.lower()}"]
    url = urlsplit(artifact["url"])
    if (
        url.scheme != "https"
        or url.hostname != "github.com"
        or url.username
        or url.password
        or url.port not in (None, 443)
        or url.query
        or url.fragment
        or not url.path.startswith(
            f"/opengrep/opengrep/releases/download/v{release['version']}/"
        )
    ):
        raise ValueError("A verified official HTTPS release URL is required.")
    expected = artifact["sha256"]
    if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
        raise ValueError("The release checksum is invalid.")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "opengrep"
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
        return target
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    opener = urllib.request.build_opener(
        HTTPSRedirects(), urllib.request.HTTPSHandler(context=context)
    )
    with opener.open(artifact["url"], timeout=60) as response:
        data = response.read(MAX_BINARY_BYTES + 1)
    if len(data) > MAX_BINARY_BYTES or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("The scanner binary size or checksum is invalid.")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(0o700)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--directory", type=Path, default=ROOT / ".local/tools/opengrep"
    )
    args = parser.parse_args()
    release = json.loads((ROOT / ".opengrep/release.json").read_text())
    target = install_release(
        release, args.directory, platform.system(), platform.machine()
    )
    print(f"Verified OpenGrep {release['version']}: {target}")


if __name__ == "__main__":
    main()
