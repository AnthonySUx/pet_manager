"""Production MySQL maintenance for the local Compose project."""

import argparse
from contextlib import contextmanager
from datetime import datetime
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import signal
import subprocess
import sys
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose"]
if not os.environ.get("COMPOSE_FILE"):
    COMPOSE += ["-f", "docker-compose.prod.yml"]

DATABASE = "pet_manager"
BACKUP_HOME = Path(os.environ.get("PROD_BACKUP_DIR") or Path.home() / "pet-manager-backups").expanduser()
CORE_TABLES = {
    "alembic_version", "accounts", "account_sessions", "deleted_subjects", "spaces",
    "members", "write_receipts", "household_settings", "activity_log", "invitations",
}
PAYLOAD = "database.sql.gz"
CHUNK_SIZE = 1024 * 1024
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
MYSQL = COMPOSE + [
    "exec", "-T", "mysql", "sh", "-ec",
    'export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"\n'
    'exec mysql --user=root --batch --skip-column-names --local-infile=0',
]


class MaintenanceError(Exception):
    pass


def interrupt(_signum, _frame):
    raise KeyboardInterrupt


def run(command, failure, *, data=None, stream=None):
    with subprocess.Popen(
        command, cwd=ROOT, start_new_session=True,
        stdin=subprocess.PIPE if data is not None or stream is not None else subprocess.DEVNULL,
        stdout=subprocess.DEVNULL if stream is not None else subprocess.PIPE, stderr=subprocess.DEVNULL,
    ) as process:
        try:
            if stream is not None:
                # This process handles a single MySQL import and has no normal output.
                with process.stdin:
                    if data is not None:
                        process.stdin.write(data)
                    while chunk := stream.read(CHUNK_SIZE):
                        process.stdin.write(chunk)
                output = b""
                process.wait()
            else:
                output, _ = process.communicate(data)
        except BaseException:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=2)
                except ProcessLookupError:
                    process.wait()
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            raise
        if process.returncode:
            raise MaintenanceError(failure)
    return output.decode().strip()


def mysql(sql, failure="MySQL operation failed."):
    return run(MYSQL, failure, data=(sql + "\n").encode())


def backup(*options):
    return run(
        [str(ROOT / "scripts" / "backup_prod.sh"), *options],
        "The database backup failed.",
    )


def image_ref():
    model = run(COMPOSE + ["config", "--format", "json", "api"], "Could not read the API image from Compose.")
    value = json.loads(model)["services"]["api"]["image"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]*:current", value):
        raise MaintenanceError("The Compose API image must use the current tag.")
    return value


@contextmanager
def maintenance_lock():
    # Lock the repository directory itself so there is no lock file to publish or clean up.
    handle = os.open(ROOT, os.O_RDONLY)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise MaintenanceError("Another maintenance operation is running in this checkout.") from None
        yield
    finally:
        os.close(handle)


def verified_backup(directory, copy):
    fields = json.loads((directory / "manifest.json").read_text())[PAYLOAD]
    expected_size, expected_hash = fields["size_bytes"], fields["sha256"]
    digest = hashlib.sha256()
    size = 0
    with (directory / PAYLOAD).open("rb") as source, copy.open("wb") as destination:
        while chunk := source.read(CHUNK_SIZE):
            size += len(chunk)
            if size > expected_size:
                raise MaintenanceError("Backup size differs from the manifest.")
            digest.update(chunk)
            destination.write(chunk)
    if size != expected_size or digest.hexdigest() != expected_hash:
        raise MaintenanceError("Backup size or SHA-256 differs from the manifest.")
    tail = b""
    with gzip.open(copy, "rb") as archive:
        while chunk := archive.read(CHUNK_SIZE):
            tail = (tail + chunk)[-512:]
    timestamp = re.search(r"^backup-(\d{8}T\d{12}Z)-[a-z0-9_]{8}$", directory.name)
    if timestamp:
        return datetime.strptime(timestamp[1], "%Y%m%dT%H%M%S%fZ").isoformat() + " UTC"
    footer = re.search(rb"(?:^|\n)-- Dump completed on ([0-9 :\-]+)\r?\n\Z", tail)
    if not footer:
        raise MaintenanceError("Could not determine the backup time.")
    return footer[1].decode() + " (MySQL server time)"


def inspect_tables(schema):
    rows = mysql(f"""
        SELECT TABLE_NAME, TABLE_TYPE, COALESCE(ENGINE, '')
          FROM information_schema.TABLES WHERE TABLE_SCHEMA = '{schema}';
        SELECT 'unsupported' FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = '{schema}';
        SELECT 'unsupported' FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = '{schema}';
        SELECT 'unsupported' FROM information_schema.EVENTS WHERE EVENT_SCHEMA = '{schema}';
        SELECT 'unsupported' FROM information_schema.KEY_COLUMN_USAGE
         WHERE TABLE_SCHEMA = '{schema}' AND REFERENCED_TABLE_SCHEMA <> '{schema}';
        SELECT 'unsupported' FROM information_schema.KEY_COLUMN_USAGE
         WHERE REFERENCED_TABLE_SCHEMA = '{schema}' AND TABLE_SCHEMA <> '{schema}';
    """)
    tables = set()
    for row in rows.splitlines():
        table, *kind = row.split("\t")
        if kind != ["BASE TABLE", "InnoDB"] or not re.fullmatch(r"[a-zA-Z0-9_]+", table):
            raise MaintenanceError("The database has objects or foreign keys that cannot be safely moved.")
        tables.add(table)
    return tables


def validate_staging(schema):
    tables = inspect_tables(schema)
    if not CORE_TABLES <= tables:
        raise MaintenanceError("The backup is missing expected application tables.")
    installed = mysql(f"SELECT version_num FROM `{schema}`.alembic_version;")
    heads = run(
        COMPOSE + ["run", "--rm", "--no-deps", "-T", "api", "alembic", "heads"],
        "Could not read migration heads from the current API image.",
    )
    expected = [row.split()[0] for row in heads.splitlines() if row.strip()]
    if len(expected) != 1 or installed != expected[0]:
        raise MaintenanceError("The backup migration revision differs from the current API image. Use the matching release.")
    return tables


def import_staging(archive, schema, user):
    password = secrets.token_hex(32)
    mysql(
        f"CREATE DATABASE `{schema}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n"
        f"CREATE USER '{user}'@'localhost' IDENTIFIED BY '{password}';\n"
        f"GRANT ALL PRIVILEGES ON `{schema}`.* TO '{user}'@'localhost';",
        "Could not prepare an isolated MySQL restoration database.",
    )
    command = COMPOSE + [
        "exec", "-T", "mysql", "sh", "-ec",
        'IFS= read -r MYSQL_PWD\nexport MYSQL_PWD\n'
        'exec mysql --batch --local-infile=0 --binary-mode --user="$1" "$2"',
        "restore-import", user, schema,
    ]
    with gzip.open(archive, "rb") as stream:
        try:
            run(command, "Could not import the backup into the temporary database.",
                data=(password + "\n").encode(), stream=stream)
        except BrokenPipeError:
            raise MaintenanceError("Could not import the backup into the temporary database.") from None


def rename_tables(source, destination, tables):
    return [f"`{source}`.`{table}` TO `{destination}`.`{table}`" for table in sorted(tables)]


def after_restore(_args):
    print("The restored database is ready. Start the API manually with:")
    print(f"  {shlex.join(COMPOSE + ['up', '-d', '--no-build', '--wait', 'api'])}")


def restore(args):
    suffix = secrets.token_hex(8)
    staging, parked, user = (f"restore_{role}_{suffix}" for role in ("stage", "old", "user"))
    recovery = None
    attempted_stop = False
    swap_started = False
    keep_parked = False
    with tempfile.TemporaryDirectory(prefix="prod-restore-") as work:
        archive = Path(work) / PAYLOAD
        timestamp = verified_backup(args.backup, archive)
        mysql_started = False
        try:
            mysql_started = True
            import_staging(archive, staging, user)
            staged_tables = validate_staging(staging)
            print(f"Backup time: {timestamp}\nDatabase to replace: {DATABASE}", flush=True)
            if input("Type the database name to confirm: ") != DATABASE:
                raise MaintenanceError("Confirmation did not match. The current database was preserved.")

            attempted_stop = True
            run(COMPOSE + ["stop", "api"], "Could not confirm the API stopped.")
            recovery = backup("--dest", str(BACKUP_HOME / "pre-restore"))
            print(f"Pre-restore backup: {recovery}", flush=True)
            live_tables = inspect_tables(DATABASE)
            mysql(f"CREATE DATABASE `{parked}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;")
            swaps = rename_tables(DATABASE, parked, live_tables) + rename_tables(staging, DATABASE, staged_tables)
            # A single InnoDB RENAME has only a before state and an after state.
            # Finish the command and verify its result even when a signal arrives.
            for sig in SIGNALS:
                signal.signal(sig, signal.SIG_IGN)
            swap_started = keep_parked = True
            try:
                mysql("SET SESSION lock_wait_timeout = 10;\nRENAME TABLE " + ",\n".join(swaps) + ";")
                if inspect_tables(DATABASE) != staged_tables:
                    raise MaintenanceError("Could not verify the active database after replacement.")
                keep_parked = False
            finally:
                for sig in SIGNALS:
                    signal.signal(sig, interrupt)
        except BaseException:
            if attempted_stop:
                print("The API may be stopped. The script will leave it stopped.", file=sys.stderr)
            if swap_started and keep_parked:
                print(
                    f"Check the active database before restarting. If needed, restore {recovery}. "
                    f"The previous tables were retained in {parked} if the replacement committed.",
                    file=sys.stderr,
                )
            raise
        finally:
            if mysql_started:
                for sig in SIGNALS:
                    signal.signal(sig, signal.SIG_IGN)
                try:
                    sql = f"DROP USER IF EXISTS '{user}'@'localhost';\nDROP DATABASE IF EXISTS `{staging}`;"
                    if not keep_parked:
                        sql += f"\nDROP DATABASE IF EXISTS `{parked}`;"
                    mysql(sql)
                except (OSError, MaintenanceError):
                    print(f"Could not clean temporary MySQL objects {user}, {staging}, {parked}.", file=sys.stderr)
                finally:
                    for sig in SIGNALS:
                        signal.signal(sig, interrupt)
    after_restore(args)


def upgrade(args):
    if args.dry_run:
        print("Would tag the running API as previous, build current, back up, stop the API, migrate and wait for health.")
        return
    image = image_ref()
    previous = image.removesuffix(":current") + ":previous"
    container = run(COMPOSE + ["ps", "--quiet", "--status", "running", "api"], "Could not locate the running API.")
    if not container:
        raise MaintenanceError("Start the API before upgrading.")
    current = run(["docker", "inspect", "--format", "{{.Image}}", container], "Could not identify the running API image.")
    run(["docker", "image", "tag", current, previous], "Could not tag the running API image as previous.")
    try:
        run(COMPOSE + ["build", "api"], "Could not build the new API image.")
        recovery = backup()
    except (KeyboardInterrupt, MaintenanceError, OSError):
        run(["docker", "image", "tag", previous, image], "Could not restore the current image tag. The old API is running.")
        raise

    print(f"Pre-upgrade backup: {recovery}", flush=True)
    try:
        run(COMPOSE + ["stop", "api"], "Could not confirm the API stopped.")
        run(
            COMPOSE + ["run", "--rm", "--no-deps", "-T", "api", "alembic", "upgrade", "head"],
            "Migration failed. The API remains stopped.",
        )
        run(COMPOSE + ["up", "-d", "--no-deps", "--wait", "--wait-timeout", "90", "api"],
            "The upgraded API did not report healthy.",
        )
    except (KeyboardInterrupt, MaintenanceError, OSError):
        print("Before rolling back, let any running migration finish or stop it. Then run:", file=sys.stderr)
        print(f"  {shlex.join(COMPOSE + ['stop', 'api'])}", file=sys.stderr)
        print(f"  {shlex.join(['docker', 'image', 'tag', previous, image])}", file=sys.stderr)
        print(f"  {shlex.join(['./scripts/restore_prod.sh', recovery])}", file=sys.stderr)
        print("Follow the restore script's instructions before starting the API.", file=sys.stderr)
        raise
    print("The upgraded API is healthy.")


def main():
    parser = argparse.ArgumentParser()
    subcommands = parser.add_subparsers(dest="action", required=True)
    restore_parser = subcommands.add_parser("restore")
    restore_parser.add_argument("backup", type=Path)
    upgrade_parser = subcommands.add_parser("upgrade")
    upgrade_parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    for sig in SIGNALS:
        signal.signal(sig, interrupt)
    try:
        with maintenance_lock():
            if args.action == "restore":
                restore(args)
            else:
                upgrade(args)
    except KeyboardInterrupt:
        print("Maintenance interrupted.", file=sys.stderr)
        return 130
    except MaintenanceError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (EOFError, OSError, ValueError, KeyError, TypeError, zlib.error):
        print("Could not read or verify the maintenance input or complete the operation.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
