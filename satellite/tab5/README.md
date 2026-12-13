# TAB5 firmware integration

## Connection freshness in 0.3.6

The [connection correction](patches/0009-refresh-health-from-voice.patch) and
[source identities](connection-source-manifest.json) extend accepted version 0.3.5.
The monitor defers background health checks during voice exchanges. Previously,
its last result expired after 45 seconds even when valid voice replies continued.
Validated authenticated transcript responses now publish a timestamp and network
generation. The cached indicator uses this evidence when it is newer than the
last monitor result. No concurrent health request is introduced during speech.

Invalid envelopes, cancelled transfers and changed network generations cannot
refresh availability. Newer monitor failures remain effective. Old evidence still
expires normally. Real WiFi loss and clock readiness retain their existing states.
The indicator measures HomeCortex availability, not physical device execution.
Home Assistant light confirmation remains a separate server state observation.

Verify baseline hashes and apply the zero context patch. Run native sanitizer
tests, source identified coverage, security and duplication checks and the signed
SDK build. Preserve the accepted identity audio, shared resources and settings.
Use backed up application only USB installation on the existing verified slot.
Steady state OTA transport remains separately unqualified after its recorded
watchdog failure. No partition, credential or model migration is required.

## Dedicated identity answer in 0.3.5

The [dedicated identity correction](patches/0008-use-dedicated-identity-answer.patch)
targets the exact 0.3.3 files in the
[identity answer manifest](identity-answer-source-manifest.json). It replaces the
greeting content after the operator rejected the repeated help question as an
answer to an identity request. Other voice changes remain outside this correction.

HomeCortex now sends `local_reply: identity` for the fixed French identity answer.
TAB5 0.3.4 recognizes this cue only for successful `SPEECH` responses with
`no_action` and a French device interface. It plays a dedicated synthetic
identity recording through the existing 16 kHz WAV path, with the same bounded
leading and trailing silence. The answer identifies Kira as the home assistant.
It does not repeat the wake acknowledgement or ask the help question.

Version 0.3.4 failed physical acoustic acceptance. The rejected 8.71275 second
synthetic recording produced unrelated content when its end was transcribed
independently. A whole recording transcript had masked this defect. Version
0.3.5 replaces that waveform with a 2.722 second recording from the same
configured voice, generated once with Multilingual v2 at normal speed. Runtime
voice settings remain unchanged. The native C and C++ implementation is identical
to 0.3.4. The correction archive retains the explicit 0.3.3 logic comparison.

For a source tree already at 0.3.4, do not reapply the full correction patch.
Verify the unchanged candidate C and C++ hashes, update the project version and
replace only the archived identity WAV before building the signed application.
The failed recording remains available in Git history and private test evidence.

Older firmware treats the new cue as unknown and synthesizes the ordinary reply.
Version 0.3.4 similarly treats the legacy `introduction` cue as unknown and retains
synthesis. Invalid cue types still fail validation. Cancellation, failure handling
and explicit session closure are preserved. Automatic continuation stays disabled.

Verify the baseline hashes, apply the zero context patch and copy
[the dedicated WAV](audio/identity_fr.wav) to the native path recorded in the
manifest. Verify every candidate hash before building. The WAV is part of the
signed application and does not replace shared resources. Retain the previous
application and qualify both the server reply and device version after installation.

```mermaid
flowchart LR
  Request[Identity request] --> Reply[Fixed localized identity answer]
  Reply --> Cue[Authenticated identity cue]
  Cue --> WAV[Dedicated application embedded 16 kHz WAV]
  WAV --> End[Explicit session closure]
  Unknown[Unknown cue or another language] --> Synthesis[Ordinary reply synthesis]
```

## Framed identity audio in 0.3.3

The [playback correction](patches/0007-use-framed-identity-audio.patch) targets
the exact 0.3.2 files in the [identity manifest](identity-source-manifest.json).
Version 0.3.2 did not pass physical acceptance. The wake acknowledgement was
reported as clear while identity playback remained unusable. Software completion
logs alone did not establish audible output quality.

The French identity cue now plays an application embedded 16 kHz mono WAV through
the WAV reader. It contains the complete existing introduction, with 250
milliseconds of leading silence and 150 milliseconds of trailing silence.
The words, voice and playback speed are preserved. The cue no longer uses the
48 kHz shared resource reader. The added silence provides a bounded codec start
and finish margin. This is a targeted playback correction, not a confirmed
diagnosis of every reported acoustic symptom.

Verify every baseline hash before applying the zero context patch. Copy
[the archived WAV](audio/introduction_fr.wav) to the native path recorded in the
manifest, then verify all candidate hashes. The source PCM hash and deterministic
FFmpeg transformation are recorded in the manifest. The compiled WAV is part of
the signed application. The shared resource digest, partition layout, models,
private settings and wake acknowledgement remain unchanged.

```mermaid
flowchart LR
  Request[Authenticated identity reply] --> Cue[French local introduction cue]
  Cue --> WAV[Application embedded 16 kHz WAV]
  WAV --> Reader[Existing WAV playback session]
  Reader --> End[Explicit conversation closure]
```

Run the native host tests with coverage, the native security and duplication
profile, and the full signed ESP-IDF build. Physical acceptance must separately
confirm the complete response on the actual TAB5. Keep automatic continuation
disabled until that acceptance and its separate dialogue qualification succeed.

## Local identity in 0.3.2

The [identity correction](patches/0006-use-local-identity-reply.patch) targets the
signed 0.3.1 source hashes in the [voice manifest](voice-source-manifest.json).
An authenticated successful speech reply may include `local_reply: introduction`.
When category is `SPEECH`, acknowledgement is `no_action` and the satellite
interface is French, the worker plays its existing introduction recording.
Other cases retain dynamic synthesis. Unknown cue values retain synthesis and
invalid cue types fail response validation. Explicit session closure still applies.

This avoids repeatedly synthesizing a fixed identity sentence after physical
reports of unusable short generated speech. The local introduction was already
part of the device resources. Its verified transcript matches the French resource.
The correction changes no shared assets, models, partition layout, audio format,
voice speed or private settings. Automatic continuation remains disabled on the
server pending separate physical qualification.

Run native host tests with coverage, the native security and duplication profile,
and the complete signed ESP-IDF build. Install the resulting 0.3.2 application
through the existing signed HTTPS OTA procedure. Keep the previous validated slot
available for rollback. Do not use the legacy single application USB instructions
on the migrated OTA partition layout.

## Signed updates in 0.3.1

The [OTA guide](OTA.md) describes the initial USB partition migration, signed
application updates over verified HTTPS, private administration credentials and
SDK rollback. The [OTA source manifest](ota-source-manifest.json) and
[exact source patch](patches/0004-add-signed-ota.patch) extend the 0.2.38 archive.
Verify every baseline hash before applying the zero context patch. Preserve the
previous dialogue and certificate corrections. This layout requires a controlled
USB migration, rather than the older application only installation procedure.

## Bounded dialogue in 0.2.38

The [dialogue correction](patches/0003-add-bounded-dialogue.patch) targets the
exact 0.2.37 identities in the [dialogue manifest](dialogue-source-manifest.json).
After successful reply playback, the existing codec settling delay precedes an
eight second local speech onset window. Confirmed speech starts a normal bounded
utterance with its beginning retained. Silence returns to wake detection without
an HTTP request. A session permits up to twelve turns. The optional boolean
`end_conversation` closes after playback, including a standalone thanks reply.
Empty replies, cancellation and failures also end the exchange. The existing
French household completion recording now allows a continuation window.

Verify all baseline hashes before applying this patch with `git apply --check`.
An exact candidate already needs no reapplication. Run native host checks and a
complete ESP-IDF build. Native security and duplication qualification uses an
explicit committed revision containing this patch and manifest:

```sh
make quality-tab5 TAB5_SOURCE=/path/to/candidate QUALITY_BASE_REF=<committed-dialogue-archive>
```

Update only the application at 0x10000 after preserving and verifying the previous
application, partition table and private settings. Keep NVS, models and companion
firmware unchanged. Confirm version 0.2.38 on boot. Physical dialogue and acoustic
timing acceptance remain separate from compilation and host tests.

## Root certificate preservation

Firmware 0.2.37 prevents the physical settings form from removing PEM certificate
line endings. The certificate field now enables multiline mode before loading
the saved text. Saving an unrelated setting preserves the original certificate.
This fixes the form behavior that can interrupt the satellite HTTPS connection.

The [reviewable patch](patches/0001-preserve-root-certificate-lines.patch)
contains the firmware correction, version update, real LVGL regression test and
synchronized satellite documentation. The [source manifest](source-manifest.json)
records exact file identities before and after application. It targets the
separate satellite source tree at version 0.2.36. Apply it only when those
baseline file identities match. An already corrected source needs no reapplication.

The compact patch uses zero context. Exact baseline SHA256 verification against
the manifest is required before application. From the matching satellite source
directory, first check the patch and then apply it:

```sh
git apply --unidiff-zero --check /path/to/HomeCortex/satellite/tab5/patches/0001-preserve-root-certificate-lines.patch
git apply --unidiff-zero /path/to/HomeCortex/satellite/tab5/patches/0001-preserve-root-certificate-lines.patch
sh firmware/tests/check.sh
sh firmware/tests/settings-ui.sh /path/to/local/reports/tab5-ui
bash scripts/build-firmware.sh
```

The integration test uses the actual LVGL textarea and checks displayed and saved
bytes across unrelated capture duration edits and repeated save and reload
cycles. It covers LF, CRLF, an absent final newline, an empty root and the three
existing interface languages. Its fixtures are synthetic. The regression fails
before the fix and passes after it. Other fields retain single line behavior.

The change preserves the NVS layout, API contract, token, certificate identity,
voice capture and playback. It prevents future form corruption. Existing malformed
PEM must be restored through verified local web configuration using the same
trusted certificate. The patch does not weaken certificate validation.

## Device installation

The application is identified as 0.2.37. Keep the previous application for rollback
and use the established USB installation procedure. On the current partition
layout, update only the application at offset 0x10000. Preserve NVS and existing
model partitions. Physical installation and acceptance are distinct from host
tests and compilation.

After installation, change capture duration in the physical settings form, save
and restart, then verify HomeCortex health and a spoken clock answer. Repeat the
cycle and compare root certificate bytes through verified web access when needed.
Rollback restores the previous application at the same offset and retains stored
settings. The older form can reintroduce the defect.

## Native security and duplication qualification

The versioned [native policy](quality-policy.json) defines the complete first
party C and C++ scope, explicit alert classifications, tool pins and a maximum
of 3 percent duplication on changed application lines. It scans application,
headers and native tests for security patterns. Duplication compares the entire
application, including unchanged files and headers, before intersecting clone
ranges with added or replaced physical lines. Native tests are outside application
duplication measurements and remain inside the security scope.

Prepare the existing isolated Python 3.14 verification environment from
requirements/python-quality.lock, install the locked web tooling for jscpd, and
place the project pinned OpenGrep on PATH. Run from HomeCortex:

```sh
make quality-tab5 PYTHON=.venv/bin/python TAB5_SOURCE=/path/to/AI-Voice-Satellite QUALITY_BASE_REF=73e3ff67dd5b9666b5dc609471c9f262a8399545
```

The reference is the committed archive of the 0.2.36 baseline identities and
correction patch. It is not presented as a clean Git revision of the external
firmware. The runner verifies corrected file hashes, records the external source
snapshot, checks TLS compilation flags, qualifies all security and duplication
fixtures, rejects scanner errors and findings including ignored findings, then
measures new duplication. Missing sources, invalid results, changed inputs or
missing native fixture evidence produce an incomplete result. Findings cannot be
waived and no threshold override is exposed.

The [native fixture declaration patch](patches/0002-use-portable-native-progress-fixtures.patch)
and its [source identities](quality-source-manifest.json) make the existing
voice shutdown test readable by the native parser. Apply it with the same exact
baseline hash check and `git apply --unidiff-zero` procedure. It defines the
already declared progress symbols directly, preserving the existing assembler
symbol names and native host behavior. Firmware runtime code is unchanged.

The seven security rules cover direct peer and hostname verification bypasses,
cleartext client transport, unbounded formatting, shell execution and direct
credential logging, plus direct flash writes that bypass the SDK OTA transaction. Every rule has positive and negative C and C++ fixtures.
The initializer fixtures also reject unrelated numeric initializations, which
must not be classified as hostname verification bypasses. Native duplication
fixtures require positive C and C++ clone pairs and separate negative C/header
fixtures with the same tokenizer settings used on the application.

Reports remain local under .local/reports/tab5-c-quality/runs. Every run retains
its source and tooling identities, comparison archive, raw analyzer outputs and
gate result. Failed and incomplete evidence is retained. No upload or automatic
cleanup is enabled. The Python verifier is itself qualified by the existing
Python profile and its unit tests, including malformed and stale evidence cases.

This completes a bounded native source security and duplication profile. It is
not a complete vulnerability audit, third party dependency audit or physical
installation acceptance. Dynamic aliases, indirect configuration, memory
ownership and authorization behavior require their corresponding reviews.
An analyzer alert does not establish a confirmed vulnerability. Existing native
sanitizer tests, real LVGL regression, compiler analysis, new line coverage and
ESP-IDF build remain separate evidence for the delivered application.
