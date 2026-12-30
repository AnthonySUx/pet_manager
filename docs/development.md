# Backend development

English · [简体中文](development.zh-CN.md) · [Production deployment](deploy.md)

## Start locally

Run from the repository root with Python 3.11 and Docker Compose.

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r pet_manager/requirements.lock
python -m pip check
cp .env.example .env
```

Replace both password placeholders in `.env`. Use the same application password in `MYSQL_PASSWORD` and `DATABASE_URL`. Percent-encode reserved characters in the URL. Compose binds MySQL 8.4 to `127.0.0.1:3308`. Its named volume keeps data and credentials between runs.

Set `ACCOUNT_SERVICE_URL`, `ACCOUNT_SERVICE_ID`, and `ACCOUNT_SERVICE_KEY`. The URL must be HTTP(S) without credentials, a query or a fragment. Use the account service UUID and the key assigned to Pet Manager. `ACCOUNT_NOTIFY_KEYS` accepts one notification key or two comma-separated keys during rotation.

Set a dedicated `INVITE_CODE_SECRET`. Changing it invalidates unused invitation codes. All keys must be distinct and at least 32 bytes. Set both `STOCK_MANAGER_URL` and `STOCK_MANAGER_SERVICE_KEY` to enable imports. Use one of Stock Manager's `PET_MANAGER_SERVICE_KEYS`, or leave both settings empty to leave imports disabled. Startup does not check whether an upstream service is available.

```sh
docker compose up --wait mysql
python -m alembic upgrade head
python -m uvicorn pet_manager.api.main:create_app --factory --host 127.0.0.1 --port 8001
```

In a second terminal, check the public endpoint.

```sh
curl --fail http://127.0.0.1:8001/health
```

To use SQLite for local development, set `DATABASE_URL=sqlite:///./pet_manager.db` in `.env` and run the migration and API commands above. The API requires a database URL and the latest migration. Set `API_DOCS_ENABLED=true` in `.env` and restart to enable `/docs`, `/redoc`, and `/openapi.json`.

Status sync starts in the background and runs every 60 seconds. `/api/health/account-sync` returns 503 after 10 minutes without a complete sync. Container health checks use the independent `/health` endpoint.

Cleanup runs daily at 19:00 UTC. A deletion must have been observed locally for more than 20 hours and freshly confirmed. Cleanup stops if a batch fails, or if more than three confirmations exceed 20% of local accounts. Migrating to local accounts requires that the old database has no spaces, members, invitations or write receipts. If the preflight finds existing data, keep that database and use a fresh one.

Before restoring an account service backup, run `python -m pet_manager.admin deleted-subjects` to export deleted UUIDs.

## Run tests

With the virtual environment activated, install the development lock and run lint and the default SQLite suite. The concurrent write test uses a SQLite file so both requests get separate connections.

```sh
python -m pip install -r tests/requirements.lock -c pet_manager/requirements.lock
python -m pip check
python -m ruff check .
python -m pytest -q --cov --cov-report=term-missing
```

To run the same suite on MySQL 8.4, set `PET_MANAGER_TEST_URL` in your shell to a disposable MySQL database URL. The database name must end in `_test` and the user must be able to create and drop tables. The suite performs migration downgrades and writes. It reads the test URL from the shell and skips loading `.env`.

```sh
DATABASE_URL="$PET_MANAGER_TEST_URL" python -m alembic upgrade head
TEST_DATABASE_URL="$PET_MANAGER_TEST_URL" python -m pytest -q
```

## Add a migration

After updating the SQLAlchemy models, generate a revision against an up-to-date development database. Review the generated upgrade and downgrade, then run them against disposable databases before committing.

```sh
python -m alembic revision --autogenerate -m "Describe the change"
python -m alembic upgrade head
python -m alembic downgrade -1
python -m alembic upgrade head
python -m alembic heads
```

Keep a single Alembic head.

## Household data

Use `record_day` when saving a record that belongs to a household day. Pass the UTC timestamp and the household settings at the time of the write.

A model that supports recently deleted records must inherit `Trashable` and `SpaceScoped`, then register its kind and title function. Lock the space before moving a record to trash. Use `include_deleted=True` explicitly for maintenance or restore queries. The startup and hourly jobs purge records after 30 days.

## Update dependency locks

Install `uv` and update the ranges in `pyproject.toml` as needed. Compile the runtime lock first and use it to constrain the development lock.

```sh
uv pip compile pyproject.toml --universal --python-version 3.11 --no-annotate --no-header -o pet_manager/requirements.lock
uv pip compile pyproject.toml --extra dev --universal --python-version 3.11 --no-annotate --no-header -c pet_manager/requirements.lock -o tests/requirements.lock
```
