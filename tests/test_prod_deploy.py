import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import stat
import subprocess
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
PASSWORD = secrets.token_hex(32)
PAYLOAD = "database.sql.gz"
TABLES = [
    "accounts", "account_sessions", "activity_log", "alembic_version", "deleted_subjects",
    "household_settings", "invitations", "members", "spaces", "write_receipts",
]


@pytest.fixture
def fake_docker(tmp_path):
    tool = tmp_path / "docker"
    tool.write_text("""#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys
import time

args = sys.argv[1:]
secret = os.environ["FAKE_PASSWORD"]
assert all(secret not in arg for arg in args)
mode = os.environ["FAKE_MODE"]
if args[:2] == ["image", "tag"]:
    action = "tag"
elif args[0] == "inspect":
    action = "inspect"
else:
    assert args[:3] == ["compose", "-f", "docker-compose.prod.yml"]
    action = args[3]
sql = ""
if action == "exec":
    command = args[8]
    if "mysqldump" in command:
        action = "dump"
    elif 'read -r MYSQL_PWD' in command:
        action = "import"
    else:
        sql = sys.stdin.read()
        assert "MYSQL_ROOT_PASSWORD" in command
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps([action, sql.splitlines()[0] if sql else ""]) + "\\n")
if action == "dump":
    if mode == "backup-failure":
        print(secret, file=sys.stderr)
        sys.exit(1)
    print("-- Dump completed on 2026-12-27 04:30:00")
elif action == "import":
    if mode == "interrupt-import":
        Path(os.environ["FAKE_GATE"]).touch()
        while True:
            time.sleep(0.01)
    staged_password = sys.stdin.buffer.readline().strip().decode()
    assert len(staged_password) == 64
    assert staged_password not in " ".join(args)
    assert sys.stdin.buffer.read().startswith(b"CREATE TABLE")
elif "information_schema.TABLES" in sql:
    for table in json.loads(os.environ["FAKE_TABLES"]):
        print(table, "BASE TABLE", "InnoDB", sep="\\t")
elif "SELECT version_num" in sql:
    print("0006")
elif action == "run":
    assert "heads" in args or "upgrade" in args
    print("0006 (head)")
elif action == "config":
    assert args[4:] == ["--format", "json", "api"]
    print(json.dumps({"services": {
        "mysql": {"image": "mysql:8.4"},
        "api": {"image": "pet-manager-prod:current", "environment": {"TEST_PASSWORD": secret}},
    }}))
elif action == "ps":
    print("test-container")
elif action == "inspect":
    print("sha256:container-image")
""")
    tool.chmod(0o700)

    def configure(mode="success"):
        env = dict(
            os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}", HOME=str(tmp_path),
            TMPDIR=str(tmp_path),
            FAKE_MODE=mode, FAKE_PASSWORD=PASSWORD, FAKE_TABLES=json.dumps(TABLES),
            FAKE_LOG=str(tmp_path / "commands.log"), FAKE_GATE=str(tmp_path / "importing"),
        )
        env.pop("COMPOSE_FILE", None)
        env.pop("PROD_BACKUP_DIR", None)
        return env

    def actions():
        path = tmp_path / "commands.log"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    return configure, actions


@pytest.fixture
def backup_dir(tmp_path):
    backup = tmp_path / "backup-20261227T043000000000Z-aaaaaaaa"
    backup.mkdir()
    compressed = gzip.compress(b"CREATE TABLE sample (id INT);\n-- Dump completed on 2026-12-27 04:30:00\n")
    (backup / PAYLOAD).write_bytes(compressed)
    manifest = {PAYLOAD: {"size_bytes": len(compressed), "sha256": hashlib.sha256(compressed).hexdigest()}}
    (backup / "manifest.json").write_text(json.dumps(manifest))
    return backup


@pytest.mark.parametrize("bad_field", ["size_bytes", "sha256", "gzip"])
def test_restore_rejects_corrupt_payload_before_docker(fake_docker, backup_dir, bad_field):
    env, actions = fake_docker
    manifest = backup_dir / "manifest.json"
    content = json.loads(manifest.read_text())
    if bad_field == "gzip":
        payload = backup_dir / PAYLOAD
        corrupted = payload.read_bytes()[:-1] + b"!"
        payload.write_bytes(corrupted)
        content[PAYLOAD]["sha256"] = hashlib.sha256(corrupted).hexdigest()
    else:
        content[PAYLOAD][bad_field] = 1 if bad_field == "size_bytes" else "0" * 64
    manifest.write_text(json.dumps(content))
    result = subprocess.run(
        [SCRIPTS / "restore_prod.sh", backup_dir], env=env(), capture_output=True, text=True, timeout=8,
    )
    assert result.returncode != 0
    assert PASSWORD not in result.stdout + result.stderr
    assert not actions()


def test_wrong_confirmation_never_stops_api_or_replaces_live_tables(fake_docker, backup_dir):
    env, actions = fake_docker
    result = subprocess.run(
        [SCRIPTS / "restore_prod.sh", backup_dir], env=env(), input="wrong\n",
        capture_output=True, text=True, timeout=8,
    )
    assert result.returncode != 0
    assert "Confirmation did not match" in result.stderr
    assert "2026-12-27" in result.stdout
    assert PASSWORD not in result.stdout + result.stderr
    assert "stop" not in [action for action, _ in actions()]
    assert any(sql.startswith("DROP USER IF EXISTS") for _, sql in actions())


def test_restore_interrupt_cleans_temporary_database_and_file(fake_docker, backup_dir, tmp_path):
    env, actions = fake_docker
    process = subprocess.Popen(
        [SCRIPTS / "restore_prod.sh", backup_dir], env=env("interrupt-import"),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 5
        while not (tmp_path / "importing").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert (tmp_path / "importing").exists()
        process.send_signal(signal.SIGINT)
        output, errors = process.communicate(timeout=8)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
    assert process.returncode == 130
    assert PASSWORD not in output + errors
    assert "stop" not in [action for action, _ in actions()]
    assert any(sql.startswith("DROP USER IF EXISTS") for _, sql in actions())
    assert not list(tmp_path.glob("prod-restore-*"))


def test_upgrade_backup_failure_leaves_old_api_running(fake_docker):
    env, actions = fake_docker
    result = subprocess.run(
        [SCRIPTS / "upgrade_prod.sh"], env=env("backup-failure"), capture_output=True, text=True, timeout=8,
    )
    assert result.returncode != 0
    assert "backup failed" in result.stderr
    assert PASSWORD not in result.stdout + result.stderr
    assert [action for action, _ in actions()] == ["config", "ps", "inspect", "tag", "build", "dump", "tag"]


def test_upgrade_dry_run_does_not_call_docker(fake_docker):
    env, actions = fake_docker
    result = subprocess.run(
        [SCRIPTS / "upgrade_prod.sh", "--dry-run"], env=env(), capture_output=True, text=True, timeout=8,
    )
    assert result.returncode == 0
    assert not actions()


def test_init_env_is_private_and_refuses_overwrite(tmp_path):
    directory = tmp_path / "scripts"
    directory.mkdir()
    script = shutil.copy2(SCRIPTS / "init_env.sh", directory)
    args = [script, "--profile", "tunnel", "--domain", "pets.example.com"]
    first = subprocess.run(args, capture_output=True, text=True, timeout=8)
    assert first.returncode == 0
    path = tmp_path / ".env"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    original = path.read_text()
    fields = dict(line.split("=", 1) for line in original.splitlines())
    assert fields["COMPOSE_PROFILES"] == "tunnel"
    assert fields["PUBLIC_HOSTNAME"] == "pets.example.com"
    assert fields["TUNNEL_TOKEN"] == ""
    for name in ("MYSQL_ROOT_PASSWORD", "MYSQL_PASSWORD", "INVITE_CODE_SECRET"):
        assert re.fullmatch(r"[a-f0-9]{64}", fields[name])
        assert fields[name] not in first.stdout + first.stderr
    second = subprocess.run(args, capture_output=True, text=True, timeout=8)
    assert second.returncode != 0
    assert path.read_text() == original
    assert not list(tmp_path.glob(".env.*"))


@pytest.mark.parametrize("profile", ["", "caddy", "tunnel"])
def test_compose_config_preserves_isolation(profile):
    if not shutil.which("docker"):
        pytest.skip("Docker Compose CLI is unavailable")
    compose = ["docker", "compose"]
    if subprocess.run(compose + ["version"], capture_output=True, check=False).returncode:
        pytest.skip("Docker Compose CLI is unavailable")
    env = dict(
        os.environ, COMPOSE_PROFILES=profile, PUBLIC_HOSTNAME="pets.example.com",
        MYSQL_ROOT_PASSWORD=PASSWORD, MYSQL_PASSWORD=secrets.token_hex(32),
        TUNNEL_TOKEN=secrets.token_hex(32),
    )
    output = subprocess.run(
        compose + ["-f", "docker-compose.prod.yml", "config", "--format", "json"],
        cwd=ROOT, env=env, capture_output=True, check=True, timeout=15,
    )
    config = json.loads(output.stdout)
    networks, services = config["networks"], config["services"]
    assert not any(item.get("external") for item in (*networks.values(), *config["volumes"].values()))
    assert networks["database"]["internal"] is True
    assert not networks["edge"].get("internal")
    assert set(services["mysql"]["networks"]) == {"database"}
    assert set(services["api"]["networks"]) == {"database", "edge"}
    assert not services["api"].get("ports")
    assert not services["mysql"].get("ports")
    assert services["api"]["environment"]["API_DOCS_ENABLED"] == "false"
    assert {"MYSQL_ROOT_PASSWORD", "TUNNEL_TOKEN"}.isdisjoint(services["api"]["environment"])
    if profile:
        assert set(services[profile]["networks"]) == {"edge"}
        if profile == "caddy":
            assert {int(port["published"]) for port in services["caddy"]["ports"]} == {80, 443}
        else:
            assert not services["tunnel"].get("ports")

        required = "PUBLIC_HOSTNAME" if profile == "caddy" else "TUNNEL_TOKEN"
        entrypoint_script = services[profile]["command"][0].replace("$$", "$")
        missing = subprocess.run(
            ["/bin/sh", "-ec", entrypoint_script], env={required: ""},
            capture_output=True, text=True, timeout=5,
        )
        assert missing.returncode == 1
        assert f"{required} is required for the {profile} profile." in missing.stderr
    assert set(services) == {"mysql", "api", *([profile] if profile else [])}
