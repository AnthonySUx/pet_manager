#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077

exec python3 - "${BASH_SOURCE[0]}" "$@" <<'PY'
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile


COMPOSE = ["docker", "compose"]
if not os.environ.get("COMPOSE_FILE"):
    COMPOSE += ["-f", "docker-compose.prod.yml"]


ROOT = Path(sys.argv[1]).resolve().parents[1]
BACKUP_NAME = re.compile(r"backup-\d{8}T\d{12}Z-[a-z0-9_]{8}", re.ASCII)
PAYLOAD = "database.sql.gz"
MANIFEST = "manifest.json"
CHUNK_SIZE = 1024 * 1024
DUMP = (
    'export MYSQL_PWD="$MYSQL_PASSWORD"\n'
    'exec mysqldump --single-transaction --no-tablespaces --set-gtid-purged=OFF '
    '--comments --dump-date --user="$MYSQL_USER" "$MYSQL_DATABASE"'
)


class BackupError(Exception):
    pass


def private_destination(destination):
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = destination.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid() or metadata.st_mode & 0o077:
        raise BackupError("The backup destination must be a private directory owned by the current user.")
    return destination.resolve()


def export_database(payload):
    # Use the container's credential environment and do not forward its diagnostics.
    process = subprocess.Popen(
        COMPOSE + ["exec", "-T", "mysql", "sh", "-ec", DUMP],
        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    try:
        with process.stdout as dump, gzip.open(payload, "wb", compresslevel=6) as compressed:
            shutil.copyfileobj(dump, compressed, CHUNK_SIZE)
        if process.wait():
            raise BackupError("Database export failed. No backup published.")
    finally:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()


def write_manifest(directory):
    payload = directory / PAYLOAD
    tail = b""
    # Read through EOF to validate the gzip checksum before checking the dump footer.
    with gzip.open(payload, "rb") as compressed:
        for chunk in iter(lambda: compressed.read(CHUNK_SIZE), b""):
            tail = (tail + chunk)[-512:]
    if not re.search(rb"(?:^|\n)-- Dump completed on [^\r\n]+\r?\n\Z", tail):
        raise BackupError("Database export is missing its completion marker. No backup published.")

    digest = hashlib.sha256()
    with payload.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    manifest = {PAYLOAD: {"size_bytes": payload.stat().st_size, "sha256": digest.hexdigest()}}
    (directory / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def is_backup(directory):
    if not BACKUP_NAME.fullmatch(directory.name) or directory.is_symlink() or not directory.is_dir():
        return False
    try:
        with os.scandir(directory) as listing:
            files = {file.name: file.is_file(follow_symlinks=False) for file in listing}
    except FileNotFoundError:
        return False
    return files == {PAYLOAD: True, MANIFEST: True}


def prune(destination, keep):
    backups = sorted((path for path in destination.iterdir() if is_backup(path)), reverse=True)
    for old in backups[keep:]:
        try:
            shutil.rmtree(old)
        except FileNotFoundError:
            # Another completed backup can prune the same expired directory.
            continue


def interrupt(_signum, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(prog="backup_prod.sh")
    default = Path(os.environ.get("PROD_BACKUP_DIR") or Path.home() / "pet-manager-backups").expanduser()
    parser.add_argument("--dest", type=Path, default=default)
    parser.add_argument("--keep", type=int, default=14)
    args = parser.parse_args(sys.argv[2:])
    if args.keep < 1:
        parser.error("--keep requires a positive integer")

    handled_signals = (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)
    for signum in handled_signals:
        signal.signal(signum, interrupt)

    try:
        destination = private_destination(args.dest)
        with tempfile.TemporaryDirectory(prefix=".backup-", dir=destination) as temporary_name:
            temporary = Path(temporary_name)
            export_database(temporary / PAYLOAD)
            write_manifest(temporary)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            final = destination / f"backup-{stamp}-{temporary.name[-8:]}"

            # Once verified, finish publication without interrupting the commit phase.
            for signum in handled_signals:
                signal.signal(signum, signal.SIG_IGN)
            if final.exists() or final.is_symlink():
                raise BackupError("The backup name already exists. No backup published.")
            temporary.rename(final)
    except KeyboardInterrupt:
        print("Backup interrupted. No backup published.", file=sys.stderr)
        return 1
    except BackupError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, EOFError):
        print("Could not export or publish the database backup.", file=sys.stderr)
        return 1

    try:
        prune(destination, args.keep)
    except OSError:
        print("Backup completed, but expired backups could not all be removed.", file=sys.stderr)
    print(final)
    return 0


raise SystemExit(main())
PY
