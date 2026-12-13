# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import argparse
import binascii
import hashlib
import http.client
import json
import os
import re
import ssl
import stat
import struct
import time
from pathlib import Path
from urllib.parse import urlsplit

MAXIMUM_IMAGE_BYTES = 0x540000
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+\Z")


def image_identity(image: bytes) -> dict:
    if not 4096 < len(image) <= MAXIMUM_IMAGE_BYTES or image[0] != 0xE9:
        raise ValueError("Invalid TAB5 application image.")
    if struct.unpack_from("<I", image, 32)[0] != 0xABCD5432:
        raise ValueError("Invalid TAB5 application descriptor.")
    version = image[48:80].split(b"\0", 1)[0].decode("ascii")
    project = image[80:112].split(b"\0", 1)[0]
    if project != b"kira_tab5" or not VERSION.fullmatch(version):
        raise ValueError("Unsupported TAB5 application identity.")
    if len(image) % 4096 or image[-4096:-4094] != b"\xe7\x02":
        raise ValueError("A signed application image is required.")
    return {
        "version": version,
        "build_id": image[176:208].hex(),
        "image_sha256": hashlib.sha256(image).hexdigest(),
        "image_bytes": len(image),
    }


def bootstrap_metadata() -> bytes:
    data = bytearray(b"\xff" * 8192)
    for index, sequence in enumerate((1, 2)):
        offset = index * 4096
        struct.pack_into("<I", data, offset, sequence)
        struct.pack_into("<I", data, offset + 24, 2)
        checksum = binascii.crc32(struct.pack("<I", sequence), 0xFFFFFFFF)
        struct.pack_into("<I", data, offset + 28, checksum & 0xFFFFFFFF)
    return bytes(data)


def create_bundle(image_path: Path, resources: Path, output: Path) -> dict:
    image = image_path.read_bytes()
    metadata = image_identity(image)
    asset_digest = json.loads(resources.read_text())["sha256"]
    if not isinstance(asset_digest, str) or not DIGEST.fullmatch(asset_digest):
        raise ValueError("Invalid resource digest.")
    metadata["assets_sha256"] = asset_digest
    metadata["format_version"] = 1
    output.mkdir(parents=True, exist_ok=False)
    (output / "firmware.bin").write_bytes(image)
    (output / "manifest.json").write_text(json.dumps(metadata, indent=2) + "\n")
    return metadata


def load_bundle(path: Path) -> tuple[bytes, dict]:
    manifest_path = path / "manifest.json"
    image_path = path / "firmware.bin"
    if (
        manifest_path.stat().st_size > 4096
        or image_path.stat().st_size > MAXIMUM_IMAGE_BYTES
    ):
        raise ValueError("Firmware bundle exceeds its size bound.")
    metadata = json.loads(manifest_path.read_text())
    image = image_path.read_bytes()
    identity = image_identity(image)
    if any(metadata.get(key) != value for key, value in identity.items()):
        raise ValueError("Firmware bundle differs from its manifest.")
    if metadata.get("format_version") != 1 or not DIGEST.fullmatch(
        metadata.get("assets_sha256", "")
    ):
        raise ValueError("Unsupported firmware bundle format.")
    return image, metadata


def read_token(path: Path) -> str:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise ValueError(
                "The OTA credential must be a private operator owned regular file."
            )
        token = stream.read(66).rstrip(b"\n").decode("ascii")
    if not DIGEST.fullmatch(token):
        raise ValueError("The OTA credential format is invalid.")
    return token


class Device:
    def __init__(self, configuration: Path) -> None:
        settings = json.loads(configuration.read_text())
        self.url = urlsplit(settings["url"])
        if (
            self.url.scheme != "https"
            or not self.url.hostname
            or self.url.username
            or self.url.password
            or self.url.path not in ("", "/")
            or self.url.query
            or self.url.fragment
        ):
            raise ValueError("The OTA device requires an HTTPS origin.")
        self.token = read_token(Path(settings["token_file"]))
        self.context = ssl.create_default_context(cafile=settings["certificate_file"])
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2

    def request(self, image: bytes | None = None, metadata: dict | None = None) -> dict:
        headers = {
            "Authorization": "Bearer " + self.token,
            "Accept": "application/json",
        }
        if image is not None:
            if metadata is None:
                raise ValueError("Firmware metadata is required for an upload.")
            headers.update(
                {
                    "Origin": "https://" + self.url.netloc,
                    "X-Kira-Request": "1",
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(image)),
                    "X-Kira-Firmware-SHA256": metadata["image_sha256"],
                    "X-Kira-Assets-SHA256": metadata["assets_sha256"],
                }
            )
        connection = http.client.HTTPSConnection(
            self.url.hostname, self.url.port or 443, timeout=30, context=self.context
        )
        payload = (
            None
            if image is None
            else (
                memoryview(image)[offset : offset + 4096]
                for offset in range(0, len(image), 4096)
            )
        )
        try:
            connection.request(
                "GET" if image is None else "POST", "/api/firmware", payload, headers
            )
            response = connection.getresponse()
            body = response.read(4097)
            expected = 200 if image is None else 202
            if response.status != expected or len(body) > 4096:
                raise ValueError(
                    "OTA request rejected with HTTP status "
                    + str(response.status)
                    + "."
                )
            result = json.loads(body)
            if not isinstance(result, dict):
                raise TypeError("Invalid OTA response.")
            return result
        finally:
            connection.close()

    def install(self, bundle: Path, timeout: float = 180) -> dict:
        image, metadata = load_bundle(bundle)
        before = self.request()
        current = before.get("version", "")
        if (
            not VERSION.fullmatch(current)
            or not before.get("boot_validated")
            or before.get("updating")
        ):
            raise ValueError("The running application is not ready for an update.")
        if tuple(map(int, metadata["version"].split("."))) <= tuple(
            map(int, current.split("."))
        ):
            raise ValueError("The firmware version must increase.")
        if before.get("assets_sha256") != metadata["assets_sha256"] or before.get(
            "slot_capacity", 0
        ) < len(image):
            raise ValueError(
                "The firmware is incompatible with the device resources or capacity."
            )
        self.request(image, metadata)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(2)
            try:
                after = self.request()
            except OSError, http.client.HTTPException:
                continue
            if (
                after.get("build_id") == metadata["build_id"]
                and after.get("version") == metadata["version"]
                and after.get("boot_validated")
                and after.get("running_slot") != before.get("running_slot")
            ):
                return after
        raise TimeoutError(
            "The candidate did not confirm its new slot before the deadline."
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    options = parser.parse_args()
    device = Device(options.device)
    result = device.install(options.bundle) if options.bundle else device.request()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
