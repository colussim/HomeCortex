# TAB5 root certificate preservation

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

## Verification scope

Local evidence is retained outside Git under .local/reports/tab5-root-ca-fix.
The host suite, real LVGL checks and ESP-IDF build qualify this scoped change.
The HomeCortex OpenGrep rules cover their documented Go and web patterns. They do
not establish C security coverage or a complete firmware Quality Gate. Review of
the modified field confirms that TLS configuration, authentication and bounded
input limits retain their existing behavior.
