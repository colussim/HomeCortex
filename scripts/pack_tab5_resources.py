# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import argparse
import hashlib
import json
import os
import re
import struct
from itertools import pairwise
from pathlib import Path

RESOURCE_NAMES = (
    "base",
    "mouth_rest",
    "mouth_m_small",
    "mouth_m_mid",
    "mouth_m_open",
    "mouth_m_round",
    "mouth_m_ou",
    "mouth_m_teeth",
    "eyes_rest",
    "eyes_e_closed",
    "audio_greeting",
    "audio_home",
    "audio_completed",
)
MAGIC = b"KIRAAS01"
MAXIMUM_PACK_BYTES = 0x310000


def pack_resources(resources: list[bytes]) -> bytes:
    if len(resources) != len(RESOURCE_NAMES):
        raise ValueError("The resource count differs from the supported layout.")
    offset = 32 + 16 * len(resources)
    table = bytearray()
    payload = bytearray()
    for index, data in enumerate(resources):
        if not data or len(data) % 2:
            raise ValueError("Every resource must contain complete 16 bit samples.")
        padding = (-offset) % 16
        payload.extend(bytes(padding))
        offset += padding
        table.extend(struct.pack("<4I", index, offset, len(data), 0))
        payload.extend(data)
        offset += len(data)
    if offset > MAXIMUM_PACK_BYTES:
        raise ValueError("The resource pack exceeds its partition capacity.")
    header = MAGIC + struct.pack(
        "<6I", 1, len(resources), offset, 32, 32 + len(table), 0
    )
    return header + table + payload


def storage_source(manifest: dict, generated: str, pack: bytes) -> str:
    artwork = manifest["artwork"]
    if (artwork["width"], artwork["height"]) != (720, 720):
        raise ValueError("The resource dimensions differ from the supported display.")
    lines = [
        "// Author: Emmanuel COLUSSI",
        "// Copyright (c) 2026 Emmanuel COLUSSI",
        "// SPDX-License-Identifier: MIT",
        "// Generated resource metadata. Regenerate through the build helper.",
        f"#define KIRA_RESOURCE_PACK_SIZE {len(pack)}U",
        "static const uint8_t resource_expected_sha256[32] = {"
        + ",".join(str(value) for value in hashlib.sha256(pack).digest())
        + "};",
        "kira_blob_t kira_base;",
        "kira_blob_t kira_mouth_frames[KIRA_MOUTH_COUNT];",
        "kira_blob_t kira_eyes_frames[2];",
    ]
    for name in ("mouth", "eyes"):
        region = artwork["regions"][name]
        values = [region[key] for key in ("x", "y", "w", "h")]
        if any(type(value) is not int or value < 0 for value in values):
            raise ValueError("A resource region has invalid coordinates.")
        x, y, width, height = values
        if not width or not height or x + width > 720 or y + height > 720:
            raise ValueError("A resource region exceeds the display bounds.")
        lines.append(
            f"const kira_region_t kira_{name}_region = {{{x},{y},{width},{height}}};"
        )
    messages = []
    for name in ("greeting", "home", "completed"):
        pattern = (
            rf"static const kira_cue_t cues_{name}\[\] = (\{{(?:\{{\d+, \d+\}},?)+\}});"
        )
        match = re.search(pattern, generated)
        message = re.search(
            rf"\{{\{{audio_{name}_start, audio_{name}_end\}}, cues_{name}, (\d+), (\d+)\}}",
            generated,
        )
        if not match or not message:
            raise ValueError("The generated audio cue metadata is incomplete.")
        cues = [
            (int(time), int(shape))
            for time, shape in re.findall(r"\{(\d+), (\d+)\}", match[1])
        ]
        count, duration = map(int, message.groups())
        if (
            len(cues) != count
            or not 0 < count <= 4096
            or not 0 < duration <= 120000
            or any(shape >= 7 or time > duration for time, shape in cues)
            or any(first[0] >= second[0] for first, second in pairwise(cues))
        ):
            raise ValueError("The generated audio cue metadata is invalid.")
        lines.append(f"static const kira_cue_t cues_{name}[] = {match[1]};")
        messages.append(f"{{{{NULL,NULL}},cues_{name},{count},{duration}}}")
    lines.append(
        "kira_message_t kira_messages[KIRA_MESSAGE_COUNT] = {"
        + ",".join(messages)
        + "};"
    )
    return "\n".join(lines) + "\n"


def atomic_write(path: Path, data: bytes) -> None:
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def prepare(source: Path) -> dict:
    component = source / "firmware/components/kira_assets"
    manifest = json.loads((component / "asset-manifest.json").read_text())
    files = manifest["files"]
    if [item["name"] for item in files] != list(RESOURCE_NAMES):
        raise ValueError("The generated resource inventory changed.")
    resources = []
    for item in files:
        data = (component / "data" / (item["name"] + ".bin")).read_bytes()
        if (
            len(data) != item["bytes"]
            or hashlib.sha256(data).hexdigest() != item["sha256"]
        ):
            raise ValueError("Generated resource content differs from its manifest.")
        resources.append(data)
    pack = pack_resources(resources)
    metadata = storage_source(
        manifest, (component / "kira_assets_generated.inc").read_text(), pack
    )
    result = {
        "formatVersion": 1,
        "bytes": len(pack),
        "sha256": hashlib.sha256(pack).hexdigest(),
        "resourceCount": len(resources),
    }
    atomic_write(component / "data/resource-pack.bin", pack)
    atomic_write(component / "kira_assets_storage.inc", metadata.encode())
    atomic_write(
        component / "resource-pack.json", (json.dumps(result, indent=2) + "\n").encode()
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    options = parser.parse_args()
    print(json.dumps(prepare(options.source.resolve())))


if __name__ == "__main__":
    main()
