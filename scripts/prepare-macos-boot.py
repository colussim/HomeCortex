#!/usr/bin/env python3
# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Prepare reviewable launchd jobs; installation requires an administrator."""

from __future__ import annotations

import argparse
import os
import plistlib
import pwd
import shlex
from pathlib import Path


def validate_bind(
    bind: str, certificate: Path | None, key: Path | None, existing_http: bool = False
) -> None:
    if bool(certificate) != bool(key):
        raise ValueError("Both TLS certificate and key are required")
    if (
        bind not in ("127.0.0.1", "::1", "localhost")
        and not certificate
        and not existing_http
    ):
        raise ValueError(
            "LAN binding requires TLS; configure trusted satellite certificates or an HTTPS gateway first"
        )


def jobs(
    runtime: Path,
    home: Path,
    user: str,
    bind: str,
    certificate: Path | None,
    key: Path | None,
    existing_http: bool = False,
) -> dict:
    validate_bind(bind, certificate, key, existing_http)
    log_dir = home / "Library/Logs/HomeCortex"
    common = {
        "UserName": user,
        "GroupName": "staff",
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "Umask": 0o077,
        "ProcessType": "Interactive",
    }
    environment = {
        "HOME": str(home),
        "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
    }
    ollama = {
        **common,
        "Label": "io.homecortex.ollama",
        "ProgramArguments": [
            "/Applications/Ollama.app/Contents/Resources/ollama",
            "serve",
        ],
        "EnvironmentVariables": {**environment, "OLLAMA_HOST": "127.0.0.1:11434"},
        "StandardOutPath": str(log_dir / "ollama.log"),
        "StandardErrorPath": str(log_dir / "ollama.error.log"),
    }
    arguments = [
        str(runtime / "venv/bin/python3"),
        "-m",
        "uvicorn",
        "server:app",
        "--host",
        bind,
        "--port",
        "8000",
    ]
    if certificate:
        arguments.extend(
            ["--ssl-certfile", str(certificate), "--ssl-keyfile", str(key)]
        )
    core = {
        **common,
        "Label": "io.homecortex.core",
        "ProgramArguments": [
            "/bin/sh",
            str(runtime / "bin/start-core-service.sh"),
            *arguments,
        ],
        "WorkingDirectory": str(runtime),
        "EnvironmentVariables": {**environment, "PYTHONUNBUFFERED": "1"},
        "StandardOutPath": str(log_dir / "core.log"),
        "StandardErrorPath": str(log_dir / "core.error.log"),
    }
    return {"io.homecortex.ollama.plist": ollama, "io.homecortex.core.plist": core}


STARTER = """#!/bin/sh
# Author: Emmanuel COLUSSI
set -eu
attempt=0
while ! /usr/bin/curl --fail --silent --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 60 ]; then
    echo "Ollama did not become ready; launchd will retry." >&2
    exit 1
  fi
  sleep 1
done
exec "$@"
"""

INSTALL_RUNNER = """#!/bin/bash
# Author: Emmanuel COLUSSI
# Authentication stays on the terminal; only installer output is retained.
set -u
umask 077
prepared=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
log="$prepared/install-$(date -u +%Y%m%dT%H%M%SZ)-$$.log"
: > "$log"
chmod 600 "$log"
printf 'Installation log: %s\\n' "$log"
record_result() {
/usr/bin/python3 - "$prepared/install-last.json" "$log" "$1" "$2" <<'PY'
# Author: Emmanuel COLUSSI
import datetime
import json
import os
import sys
destination, log_path, exit_code, phase = sys.argv[1:]
temporary = destination + '.tmp'
with open(temporary, 'w') as stream:
    json.dump({'finished_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
               'log': log_path, 'exit_code': int(exit_code), 'phase': phase}, stream, indent=2)
os.chmod(temporary, 0o600)
os.replace(temporary, destination)
PY
}
/usr/bin/sudo -v
auth_exit=$?
if [ "$auth_exit" -ne 0 ]; then
  printf 'Administrator authentication failed; no installation was attempted.\\n' | tee -a "$log"
  record_result "$auth_exit" authentication
  exit "$auth_exit"
fi
/usr/bin/sudo -n /bin/sh "$prepared/install-as-root.sh" 2>&1 | /usr/bin/tee -a "$log"
install_exit=${PIPESTATUS[0]}
record_result "$install_exit" installation
printf 'Installer exit code: %s\\n' "$install_exit"
exit "$install_exit"
"""

MIGRATION = """
[ ! -e "$runtime" ] && [ ! -L "$runtime" ] || { echo "Migration target exists; stopped." >&2; exit 1; }
/bin/mv "$source" "$runtime"
if ! (umask 022; /bin/ln -s "$runtime" "$source"); then
  /bin/mv "$runtime" "$source"
  echo "Could not create compatibility link; source directory restored." >&2
  exit 1
fi
"""


def core_readiness(certificate: Path | None) -> str:
    """Do not disable TLS verification for a certificate with an unknown hostname."""
    if certificate:
        return 'echo "Validate core HTTPS using the certificate hostname before accepting readiness."'
    return """attempt=0
while ! /usr/bin/curl --fail --silent --max-time 2 http://127.0.0.1:8000/health >/dev/null; do
  attempt=$((attempt + 1))
  [ "$attempt" -lt 30 ] || { echo "HomeCortex did not become ready; inspect its private error log." >&2; exit 1; }
  sleep 1
done
"""


def prepare(
    runtime: Path,
    output: Path,
    user: str,
    bind: str,
    certificate: Path | None,
    key: Path | None,
    existing_http: bool = False,
    migrate_from: Path | None = None,
) -> None:
    account = pwd.getpwnam(user)
    if account.pw_uid == 0:
        raise ValueError("Services must run as a non-root account")
    home = Path(account.pw_dir)
    source = migrate_from or runtime
    if migrate_from and (runtime.exists() or runtime.is_symlink()):
        raise ValueError("Migration target must not already exist")
    if migrate_from and (
        migrate_from.is_symlink()
        or runtime.parent != migrate_from.parent
        or runtime == migrate_from
    ):
        raise ValueError(
            "Migration requires distinct sibling directories and a real source directory"
        )
    if (
        not (source / "server.py").is_file()
        or not (source / "venv/bin/python3").is_file()
    ):
        raise ValueError(
            "Expected the existing legacy runtime with server.py and venv/bin/python3"
        )
    for path in [certificate, key]:
        if path and not path.is_file():
            raise ValueError("TLS files must exist before preparing the service")
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, content in jobs(
        runtime, home, user, bind, certificate, key, existing_http
    ).items():
        (output / name).write_bytes(plistlib.dumps(content))
    (output / "start-core-service.sh").write_text(STARTER)
    (output / "start-core-service.sh").chmod(0o755)
    (output / "run-install.sh").write_text(INSTALL_RUNNER)
    (output / "run-install.sh").chmod(0o700)
    runtime_q, output_q = shlex.quote(str(runtime)), shlex.quote(str(output))
    source_q = shlex.quote(str(source))
    home_q, uid, group = shlex.quote(str(home)), account.pw_uid, account.pw_gid
    migration = MIGRATION if migrate_from else ""
    script = f"""#!/bin/sh
# Author: Emmanuel COLUSSI
# Review this generated script before running it with sudo.
set -eu
umask 077
mode=${{1:-apply}}
case "$mode" in apply|--check) ;; *) echo "Usage: install-as-root.sh [--check]" >&2; exit 2 ;; esac
phase=preflight
trap 'install_exit=$?; if [ "$install_exit" -ne 0 ]; then printf "Installation stopped in phase %s (exit %s).\\n" "$phase" "$install_exit" >&2; fi' EXIT
if [ "$mode" = apply ]; then
  [ "$(id -u)" -eq 0 ] || {{ echo "Administrator privileges are required; use run-install.sh." >&2; exit 1; }}
fi
runtime={runtime_q}
source={source_q}
prepared={output_q}
[ -f "$source/server.py" ] || {{ echo "Runtime source is missing." >&2; exit 1; }}
if [ "$source" != "$runtime" ]; then
  [ ! -e "$runtime" ] && [ ! -L "$runtime" ] || {{ echo "Migration target already exists." >&2; exit 1; }}
fi
for name in io.homecortex.ollama io.homecortex.core; do
  /usr/bin/plutil -lint "$prepared/$name.plist"
done
validate_listener() {{
  port=$1
  for pid in $(/usr/sbin/lsof -nP -iTCP:"$port" -sTCP:LISTEN -t | /usr/bin/sort -u); do
    process_uid=$(/bin/ps -p "$pid" -o uid= | /usr/bin/tr -d ' ')
    command=$(/bin/ps -p "$pid" -o command=)
    [ "$process_uid" = "{uid}" ] || {{ echo "Port $port belongs to another user; stopped." >&2; exit 1; }}
    case "$command" in
      "/Applications/Ollama.app/Contents/Resources/ollama serve"*) ;;
      "$source/venv/bin/python"*|"$runtime/venv/bin/python"*|/opt/homebrew/*/Frameworks/Python.framework/*/Python.app/Contents/MacOS/Python\\ server.py|/opt/homebrew/*/Frameworks/Python.framework/*/Python.app/Contents/MacOS/Python\\ -m\\ uvicorn\\ server:app*)
        cwd=$(/usr/sbin/lsof -a -p "$pid" -d cwd -Fn | /usr/bin/sed -n 's/^n//p')
        [ "$cwd" = "$source" ] || [ "$cwd" = "$runtime" ] || {{ echo "Python listener has another working directory; stopped." >&2; exit 1; }}
        ;;
      *) echo "Unexpected listener on port $port; stopped." >&2; exit 1 ;;
    esac
  done
}}
validate_listener 8000
validate_listener 11434
if [ "$mode" = --check ]; then
  echo "Read-only preflight passed. No files or services were changed."
  exit 0
fi
phase=stop-services
echo "[1/5] Stopping verified HomeCortex and Ollama listeners"
for name in io.homecortex.core io.homecortex.ollama; do
  if /bin/launchctl print "system/$name" >/dev/null 2>&1; then
    /bin/launchctl bootout "system/$name"
  fi
done
for port in 8000 11434; do
  validate_listener "$port"
  for pid in $(/usr/sbin/lsof -nP -iTCP:"$port" -sTCP:LISTEN -t | /usr/bin/sort -u); do kill -TERM "$pid"; done
done
attempt=0
while /usr/sbin/lsof -nP -iTCP:8000 -iTCP:11434 -sTCP:LISTEN -t | /usr/bin/grep -q .; do
  attempt=$((attempt + 1))
  [ "$attempt" -lt 15 ] || {{ echo "Existing services did not stop; no migration performed." >&2; exit 1; }}
  sleep 1
done
archive="$prepared/runtime-before-boot-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
phase=backup
echo "[2/5] Backing up configuration, data and source"
/usr/bin/tar -C "$source" -czf "$archive" .env config data server.py backends services
chmod 600 "$archive"
phase=migration
echo "[3/5] Preparing runtime directory and compatibility path"
{migration}
phase=service-files
backup="$runtime/backups/boot-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$backup" "$runtime/bin" {home_q}/Library/Logs/HomeCortex
chmod 755 "$runtime/bin"
chmod 700 "$backup" {home_q}/Library/Logs/HomeCortex
chown {uid}:{group} {home_q}/Library/Logs/HomeCortex
for log in ollama.log ollama.error.log core.log core.error.log; do
  touch {home_q}/Library/Logs/HomeCortex/"$log"
  chown {uid}:{group} {home_q}/Library/Logs/HomeCortex/"$log"
  chmod 600 {home_q}/Library/Logs/HomeCortex/"$log"
done
for name in io.homecortex.ollama io.homecortex.core; do
  if [ -f "/Library/LaunchDaemons/$name.plist" ]; then cp -p "/Library/LaunchDaemons/$name.plist" "$backup/"; fi
done
install -m 755 -o root -g wheel "$prepared/start-core-service.sh" "$runtime/bin/start-core-service.sh"
phase=bootstrap
echo "[4/5] Installing non-root system LaunchDaemons"
for name in io.homecortex.ollama io.homecortex.core; do
  if /bin/launchctl print "system/$name" >/dev/null 2>&1; then
    /bin/launchctl bootout "system/$name"
  fi
  install -m 644 -o root -g wheel "$prepared/$name.plist" "/Library/LaunchDaemons/$name.plist"
  /bin/launchctl bootstrap system "/Library/LaunchDaemons/$name.plist"
done
phase=readiness
echo "[5/5] Checking service startup"
attempt=0
while ! /usr/bin/curl --fail --silent --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; do
  attempt=$((attempt + 1))
  [ "$attempt" -lt 30 ] || {{ echo "Ollama did not become ready; inspect its private error log." >&2; exit 1; }}
  sleep 1
done
{core_readiness(certificate)}
echo "LaunchDaemons installed. A planned reboot test is still required."
echo "Previous service files, if present: $backup"
"""
    installer = output / "install-as-root.sh"
    installer.write_text(script)
    installer.chmod(0o700)
    print(f"Prepared: {output}")
    transport = (
        "TLS"
        if certificate
        else (
            "explicit existing-LAN HTTP exception" if existing_http else "loopback only"
        )
    )
    print(f"Core binding: {bind}; transport: {transport}")
    print(
        "Nothing installed or stopped. Review the generated files before administrator installation."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--user", default=pwd.getpwuid(os.getuid()).pw_name)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    parser.add_argument(
        "--existing-http-exception",
        action="store_true",
        help="Only for an existing LAN endpoint after an explicit operator exception; never the default",
    )
    parser.add_argument(
        "--migrate-from",
        type=Path,
        help="Move a sibling legacy directory and retain its old path as a compatibility symlink",
    )
    args = parser.parse_args()
    prepare(
        args.root.resolve(),
        args.output.resolve(),
        args.user,
        args.bind,
        args.tls_cert,
        args.tls_key,
        args.existing_http_exception,
        args.migrate_from.resolve() if args.migrate_from else None,
    )


if __name__ == "__main__":
    main()
