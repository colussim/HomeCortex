# Signed TAB5 updates

Firmware 0.3.1 introduces an authenticated HTTPS maintenance listener on port
8444. It accepts only complete signed applications for project `kira_tab5` with
a strictly increasing three component version. The listener uses the existing
device TLS identity and a separate random administration credential. The device
stores only its SHA256 digest in the dedicated `ota_auth` NVS partition.

The software signature verifier trusts the RSA 3072 signing key selected during
the initial USB installation. Signing keys, tokens, certificates identifying a
household, device addresses, backups and compiled images stay outside Git.
Hardware Secure Boot, flash encryption and irreversible fuse changes are not
part of this migration. Software signatures protect the update path. They do
not establish protection against an attacker with physical flash access.

## Architecture

```mermaid
flowchart LR
  Operator[Operator CLI and private credential] -->|Verified HTTPS| Listener[OTA administration listener]
  Builder[Qualified build and private signing key] --> Bundle[Signed application and manifest]
  Bundle --> Operator
  Listener --> Auth[Credential and origin validation]
  Auth --> Writer[Bounded SDK OTA transaction]
  Writer --> Inactive[Inactive application slot]
  Inactive --> Signature[SDK image and signature verification]
  Signature --> Selection[Boot selection]
  Selection --> Startup[Resource and local startup checks]
  Startup -->|Ready for ten seconds| Confirm[Confirm application]
  Startup -->|Failure or sixty second deadline| Rollback[Restore valid application]
  Shared[Immutable resource partition] --> Startup
```

Configuration saves, power shutdown and updates share one maintenance lease.
The update handler also obtains the existing voice maintenance lease. New
recording and playback admissions stop while flash is being updated. Existing
physical settings pairing remains separate from OTA administration.

## Partition migration

| Partition | Offset | Capacity |
| --- | --- | --- |
| nvs | 0x9000 | 0x6000 |
| phy_init | 0xf000 | 0x1000 |
| ota_0 | 0x10000 | 0x540000 |
| ota_1 | 0x550000 | 0x540000 |
| model | 0xa90000 | 512 KiB |
| human_face_det | 0xb10000 | 256 KiB |
| face_profiles | 0xb50000 | 64 KiB |
| otadata | 0xb60000 | 0x2000 |
| ota_auth | 0xb62000 | 0x6000 |
| human_face_feat | 0xb70000 | 1536 KiB |
| kira_assets | 0xcf0000 | 0x310000 |

The initial USB procedure must preserve default NVS, PHY data and face profiles
at their original addresses. Read and hash a complete 16 MiB device backup
before replacing the partition table. Verify the three generic model files
against the original flash before relocating them. Write the new bootloader,
partition table, two signed bootstrap applications, relocated models, generated
resource pack, private credential digest partition and seeded OTA metadata.
Never use a whole device erase or a generic `idf.py flash` for this migration.
The generic flash arguments omit the shared resource pack and private provisioning.

Use `bootstrap_metadata()` from `scripts/tab5_ota.py` to generate two valid SDK
OTA selection records. Both installed bootstrap slots must contain the same
qualified 0.3.0 image. The metadata selects slot one and leaves slot zero as a
valid recovery baseline. Confirm preserved region hashes before releasing reset.
Keep the complete original backup private until physical acceptance is complete.
It permits USB restoration of the original partition layout and application.

Build with the existing pinned SDK and a private RSA signing key at the ignored
`.ota-private/ota-signing-key.pem` path. The build helper generates the shared
resource pack and metadata before invoking ESP-IDF. The bootstrap build uses
`bash scripts/build-firmware.sh -B build-bootstrap -DKIRA_FIRMWARE_VERSION=0.3.0`.
The normal build produces 0.3.1. Keep the signing key and administration token in
private operator storage with permissions 0600. Back them up securely. Losing
the signing key requires another USB provisioning procedure.

## Subsequent WiFi updates

The shared bitmap and PCM pack is validated against a compiled SHA256 digest
before the audio and display services start. Models and generic resource data
remain outside the application slots. OTA deliberately updates applications only.
A release that changes these shared files requires another controlled USB
migration. No asset, model, bootloader or partition table write is exposed over OTA.

Create a local bundle from a qualified signed image and its generated
`firmware/components/kira_assets/resource-pack.json` using `create_bundle()` in
`scripts/tab5_ota.py`. The output contains `firmware.bin` and `manifest.json`.
The manifest records version, ELF identity, image digest, size and resource digest.
The signature is verified by the device, rather than inferred from the manifest.

An operator configuration JSON contains `url`, `token_file` and `certificate_file`.
Use an HTTPS origin and the already verified device certificate. Keep this file
and its referenced credential outside the repository. The client rejects plain
HTTP, redirects through the absence of redirect handling, credential files with
shared permissions, incompatible resources, stale versions and oversized bundles.

From HomeCortex with its qualified Python environment:

```sh
python scripts/tab5_ota.py --device /private/operator/device.json
python scripts/tab5_ota.py --device /private/operator/device.json --bundle /private/releases/candidate
```

The client sends bounded 4096 byte fragments with an explicit total length.
This prevents one whole image socket write from sharing a single short timeout.
The client reports success only after the expected version and ELF identity run
in the other slot and startup validation is confirmed. It never blindly retries
a failed POST. If transport fails during upload, query status before deciding
whether to retry. The inactive image is not selected after a truncated upload,
wrong digest, invalid project, nonincreasing version or failed SDK signature check.

## Qualification and recovery

Run the complete native sanitizer suites, real LVGL settings regression, the
pinned native security and duplication profile, Python profile and SDK builds
against the delivered source identities. Optional `KIRA_COVERAGE_DIR` retains
Clang instrumentation and native binaries for coverage export with llvm tools.
Keep these generated reports and firmware images local.

Before initial acceptance, verify unauthenticated requests fail, incompatible
resource headers fail before a transaction, an unsigned candidate fails without
changing the boot slot, then transfer the qualified 0.3.1 application over HTTPS.
Confirm its new slot, signature requirement, valid startup and available rollback.
Also confirm the voice path physically. A source analyzer pass does not establish
acoustic acceptance, dependency security or a complete project Quality Gate.

An update receives a fresh boot attempt with rollback pending. Startup must verify
resources, initialize audio, display, voice, network and the administration service.
Confirmation occurs after ten seconds when local startup and the HTTPS listener
are ready. Lack of readiness after sixty seconds requests rollback. An earlier
reset while pending also triggers the SDK rollback behavior. Automatic recovery
covers application slots. It does not repair physical flash failure or corrupted
shared resources. Retain USB recovery and the private original backup.

See [the administration API](ota-openapi.yaml) for headers and responses.
