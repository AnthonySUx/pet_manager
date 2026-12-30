import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "backup_prod.sh"
PAYLOAD = "database.sql.gz"
MANIFEST = "manifest.json"
SQL = b"CREATE TABLE sample (id INTEGER);\n-- Dump completed on 2026-12-27 04:30:00\n"
BACKUP_NAME = re.compile(r"backup-\d{8}T\d{12}Z-[a-z0-9_]{8}")


@pytest.fixture
def fake_docker(tmp_path):
    tool = tmp_path / "docker"
    tool.write_text("""#!/usr/bin/env python3
import os
from pathlib import Path
import sys
import time

args = sys.argv[1:]
assert args[:-1] == ["compose", "-f", "docker-compose.prod.yml", "exec", "-T", "mysql", "sh", "-ec"]
command = args[-1]
assert "--single-transaction" in command
assert "--no-tablespaces" in command
assert "export MYSQL_PWD=" in command
assert "--password" not in command
assert os.environ["MYSQL_PASSWORD"] not in command
assert os.environ["MYSQL_ROOT_PASSWORD"] not in command
assert "--databases" not in command
assert Path.cwd() == Path(os.environ["REPO_ROOT"])

mode = os.environ["FAKE_MODE"]
sentinel = Path(os.environ["FAKE_MARKER"])
sys.stdout.buffer.write(b"CREATE TABLE sample (id INTEGER);\\n")
sys.stdout.buffer.flush()
sentinel.touch()
if mode in {"hang", "race"}:
    gate = Path(os.environ["FAKE_GATE"])
    while not gate.exists():
        time.sleep(0.01)
if mode == "fail":
    print(os.environ["MYSQL_PASSWORD"], os.environ["MYSQL_ROOT_PASSWORD"], file=sys.stderr)
    sys.exit(1)
if mode != "truncated":
    sys.stdout.buffer.write(b"-- Dump completed on 2026-12-27 04:30:00\\n")
""")
    tool.chmod(0o700)
    gate = tmp_path / "release"

    def start(*options, mode="ok", marker="started"):
        env = dict(
            os.environ,
            PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            HOME=str(tmp_path),
            REPO_ROOT=str(ROOT),
            FAKE_MODE=mode,
            FAKE_MARKER=str(tmp_path / marker),
            FAKE_GATE=str(gate),
            MYSQL_PASSWORD="synthetic-app-password",
            MYSQL_ROOT_PASSWORD="synthetic-root-password",
        )
        env.pop("COMPOSE_FILE", None)
        env.pop("PROD_BACKUP_DIR", None)
        return subprocess.Popen(
            [SCRIPT, *options], cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    return start, gate


def wait_until_exists(path):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.01)
    pytest.fail(f"Backup did not start: {path.name}")


def finish(process):
    try:
        stdout, stderr = process.communicate(timeout=8)
        return process.returncode, stdout.decode().strip(), stderr.decode()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def old_backup(destination, index):
    path = destination / f"backup-20200101T000000{index:06d}Z-aaaaaaaa"
    path.mkdir(mode=0o700)
    compressed = gzip.compress(SQL)
    (path / PAYLOAD).write_bytes(compressed)
    (path / MANIFEST).write_text(json.dumps({
        PAYLOAD: {"size_bytes": len(compressed), "sha256": hashlib.sha256(compressed).hexdigest()},
    }))
    return path


def assert_backup(path):
    assert path.is_dir() and not path.is_symlink()
    assert BACKUP_NAME.fullmatch(path.name)
    assert set(directory.name for directory in path.iterdir()) == {PAYLOAD, MANIFEST}
    assert stat.S_IMODE(path.stat().st_mode) == 0o700
    compressed = (path / PAYLOAD).read_bytes()
    assert gzip.decompress(compressed) == SQL
    assert json.loads((path / MANIFEST).read_text()) == {
        PAYLOAD: {"size_bytes": len(compressed), "sha256": hashlib.sha256(compressed).hexdigest()},
    }
    for member in path.iterdir():
        assert stat.S_IMODE(member.stat().st_mode) == 0o600


def test_backup_uses_private_default_and_retains_latest_fourteen(fake_docker, tmp_path):
    start, _ = fake_docker
    destination = tmp_path / "pet-manager-backups"
    destination.mkdir(mode=0o700)
    previous = [old_backup(destination, index) for index in range(16)]
    code, output, errors = finish(start())
    assert code == 0, errors
    final = Path(output)
    assert final.parent == destination.resolve()
    assert_backup(final)
    assert set(destination.iterdir()) == {final, *previous[-13:]}
    assert not (tmp_path / "backups").exists()


@pytest.mark.parametrize("mode", ["fail", "truncated", "hang"])
def test_failed_or_interrupted_export_never_publishes_or_prunes(fake_docker, tmp_path, mode):
    start, gate = fake_docker
    destination = tmp_path / "output"
    destination.mkdir(mode=0o700)
    previous = [old_backup(destination, index) for index in range(2)]
    process = start("--dest", destination, "--keep", "1", mode=mode)
    try:
        if mode == "hang":
            wait_until_exists(tmp_path / "started")
            process.send_signal(signal.SIGTERM)
        code, output, errors = finish(process)
    finally:
        gate.touch()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
    assert code != 0 and not output
    assert {
        "fail": "export failed", "truncated": "completion marker", "hang": "interrupted",
    }[mode] in errors
    assert "synthetic-app-password" not in errors
    assert "synthetic-root-password" not in errors
    assert set(destination.iterdir()) == set(previous)


def test_concurrent_exports_publish_distinct_backups_and_preserve_unrelated_paths(fake_docker, tmp_path):
    start, gate = fake_docker
    destination = tmp_path / "separate destination"
    destination.mkdir(mode=0o700)
    expired = [old_backup(destination, index) for index in range(2)]
    unrelated = destination / "notes.txt"
    unrelated.write_text("keep")
    outside = tmp_path / "outside"
    outside.mkdir()
    link = destination / "backup-20190101T000000000000Z-aaaaaaaa"
    link.symlink_to(outside, target_is_directory=True)
    regular_file = destination / "backup-20190102T000000000000Z-aaaaaaaa"
    regular_file.touch()
    unrelated_directory = destination / "backup-20190103T000000000000Z-aaaaaaaa"
    unrelated_directory.mkdir()
    (unrelated_directory / "notes").touch()

    processes = [
        start("--dest", destination, "--keep", "2", mode="race", marker=f"start-{index}")
        for index in range(2)
    ]
    try:
        for index in range(2):
            wait_until_exists(tmp_path / f"start-{index}")
        gate.touch()
        completed = [finish(process) for process in processes]
    finally:
        gate.touch()
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    destinations = set()
    for code, output, errors in completed:
        assert code == 0, errors
        backup = Path(output)
        assert_backup(backup)
        destinations.add(backup)
    assert len(destinations) == 2
    assert set(destination.iterdir()) == {unrelated, link, regular_file, unrelated_directory, *destinations}
    assert unrelated.read_text() == "keep"
    assert outside.is_dir() and link.is_symlink()
    assert all(not backup.exists() for backup in expired)


@pytest.mark.parametrize("mode", ["public", "symlink"])
def test_refuses_destination_that_is_not_a_private_real_directory(fake_docker, tmp_path, mode):
    start, _ = fake_docker
    existing = tmp_path / "existing"
    existing.mkdir(mode=0o700)
    if mode == "public":
        existing.chmod(0o755)
        destination = existing
    else:
        destination = tmp_path / "linked"
        destination.symlink_to(existing, target_is_directory=True)
    code, output, errors = finish(start("--dest", destination))
    assert code != 0 and not output
    assert "private directory" in errors
    assert not (tmp_path / "started").exists()
    assert not list(existing.iterdir())


def test_backup_creates_destination_with_private_permissions(fake_docker, tmp_path):
    start, _ = fake_docker
    destination = tmp_path / "new directory"
    code, output, errors = finish(start("--dest", destination))
    assert code == 0, errors
    assert stat.S_IMODE(destination.stat().st_mode) == 0o700
    assert_backup(Path(output))


@pytest.mark.parametrize("count", ["0", "-1", "invalid"])
def test_backup_rejects_nonpositive_or_invalid_retention(fake_docker, tmp_path, count):
    start, _ = fake_docker
    code, output, errors = finish(start("--keep", count))
    assert code != 0 and not output
    assert "--keep" in errors
    assert not (tmp_path / "pet-manager-backups").exists()
