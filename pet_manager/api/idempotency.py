"""Account-scoped retry receipts for writes."""

import hashlib
import json
import logging
from contextvars import ContextVar
from datetime import timedelta
from functools import wraps
from inspect import iscoroutinefunction
from uuid import UUID, uuid4

from fastapi import Request
from fastapi.routing import APIRoute
from sqlalchemy import JSON, delete, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from pet_manager.api.errors import APIError
from pet_manager.api.models import WriteReceipt, utcnow

logger = logging.getLogger(__name__)
_RETENTION = timedelta(days=7)
_MYSQL_DEADLOCK = 1213
_MAX_CLAIM_ATTEMPTS = 4
_request: ContextVar[Request | None] = ContextVar("retry_request", default=None)


def prune_receipts(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(delete(WriteReceipt).where(WriteReceipt.created_at <= utcnow() - _RETENTION))


def _claim(request: Request, body: bytes, db: Session) -> Response | None:
    raw = request.headers["Idempotency-Key"]
    try:
        key = str(UUID(raw))
        if raw != key:
            raise ValueError
    except ValueError:
        raise APIError(422, "idempotency_key_invalid", "Idempotency-Key must be a UUID") from None

    account_id = db.info.get("account_id")
    if type(account_id) is not int:
        raise RuntimeError("Idempotent writes require an integer db.info['account_id']")

    # Hash the original request bytes so a retry cannot silently change the operation.
    metadata = [
        request.method, request.url.path, request.url.query, request.headers.getlist("X-Space-Id"),
    ]
    digest = hashlib.sha256(json.dumps(metadata).encode())
    digest.update(body)

    now = utcnow()
    receipt_id = str(uuid4())
    table = WriteReceipt.__table__
    values = dict(
        id=receipt_id, account_id=account_id, request_key=key,
        fingerprint=digest.hexdigest(), created_at=now,
    )
    # Acquire the unique key before reading it so a concurrent request waits for the write.
    is_mysql = db.get_bind().dialect.name == "mysql"
    if is_mysql:
        statement = mysql_insert(table).values(**values).on_duplicate_key_update(request_key=key)
    else:
        statement = sqlite_insert(table).values(**values).on_conflict_do_nothing(
            index_elements=["account_id", "request_key"],
        )
    lookup = select(table, table.c.response_json.is_(None).label("empty_response")).where(
        table.c.account_id == account_id, table.c.request_key == key,
    ).with_for_update()
    for attempt in range(1, _MAX_CLAIM_ATTEMPTS + 1):
        try:
            db.execute(statement)
            row = db.execute(lookup).one()
            expired = row.created_at <= now - _RETENTION
            if expired:
                # A new receipt ID prevents a late response from overwriting the replacement.
                db.execute(delete(table).where(table.c.id == row.id))
                db.execute(table.insert().values(**values))
            break
        except OperationalError as exc:
            if (
                not is_mysql
                or exc.orig.args[:1] != (_MYSQL_DEADLOCK,)
                or attempt == _MAX_CLAIM_ATTEMPTS
            ):
                raise
            # InnoDB aborted the transaction, so retry only the receipt claim on a clean session.
            db.rollback()

    if row.id != receipt_id and not expired:
        if row.fingerprint != values["fingerprint"]:
            raise APIError(422, "idempotency_key_reused", "Key already used for another request")
        if row.status_code is None:
            raise APIError(409, "request_already_applied", "Already applied, refresh to see the result")
        headers = {"Idempotency-Replayed": "true"}
        if row.empty_response:
            return Response(status_code=row.status_code, headers=headers)
        return JSONResponse(row.response_json, status_code=row.status_code, headers=headers)

    request.state.pending_receipt = db, receipt_id
    return None


def _save_response(db: Session, receipt_id: str, response: Response) -> None:
    # Distinguish an empty response from a JSON response containing null.
    payload = None
    if response.body:
        payload = json.loads(response.body)
        if payload is None:
            payload = JSON.NULL
    db.execute(update(WriteReceipt).where(WriteReceipt.id == receipt_id).values(
        status_code=response.status_code, response_json=payload,
    ))
    db.commit()


def retryable(endpoint):
    """Use with WriteRoute and a request-scoped dependency named `db`.

    Commit the domain write and its receipt together. The route stores the
    rendered response in a separate transaction after the endpoint returns.
    Dependencies must commit their own writes before the endpoint runs because
    retrying a deadlocked claim rolls back pending writes in the shared session.
    """
    @wraps(endpoint)
    async def guarded(*args, **kwargs):
        request = _request.get()
        if request is not None:
            replay = await run_in_threadpool(_claim, request, await request.body(), kwargs["db"])
            if replay is not None:
                return replay
        if iscoroutinefunction(endpoint):
            return await endpoint(*args, **kwargs)
        return await run_in_threadpool(endpoint, *args, **kwargs)

    return guarded


class WriteRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def dispatch(request: Request):
            if "Idempotency-Key" not in request.headers:
                return await handle(request)
            token = _request.set(request)
            try:
                response = await handle(request)
                pending = getattr(request.state, "pending_receipt", None)
                if pending and 200 <= response.status_code < 300:
                    db, receipt_id = pending
                    try:
                        # Store the public response after FastAPI has applied the response model.
                        await run_in_threadpool(_save_response, db, receipt_id, response)
                    except Exception:
                        await run_in_threadpool(db.rollback)
                        logger.exception("Could not save the response for an applied write")
                return response
            finally:
                _request.reset(token)

        return dispatch
