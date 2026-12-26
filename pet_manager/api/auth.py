"""Validate Pet Manager sessions through Stock Manager."""

import logging
import os
import re
from asyncio import Semaphore
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import Annotated
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from pet_manager.api.db import get_session
from pet_manager.api.errors import APIError
from pet_manager.api.space_services import ensure_personal_space

logger = logging.getLogger(__name__)
_bearer = HTTPBearer(auto_error=False, scheme_name="session")
_token_format = re.compile(r"[A-Za-z0-9_-]{43}")
_CACHE_TTL = 60
_CACHE_LIMIT = 10_000
_MAX_ACCOUNT_ID = 2**31 - 1


@dataclass(frozen=True, slots=True)
class AccountIdentity:
    id: int
    display_name: str


def stock_manager_account_url() -> httpx.URL:
    raw = os.getenv("STOCK_MANAGER_URL", "").strip()
    try:
        url = urlsplit(raw)
        if (
            url.scheme in ("http", "https")
            and url.hostname
            and url.username is None
            and "?" not in raw
            and "#" not in raw
            and not any(char.isspace() or ord(char) < 32 for char in raw)
            and (url.port is None or url.port > 0)
        ):
            return httpx.URL(raw.rstrip("/") + "/api/account")
    except (ValueError, httpx.InvalidURL):
        pass
    raise RuntimeError(
        "STOCK_MANAGER_URL must be an absolute HTTP(S) URL without credentials, a query or a fragment"
    )


def _invalid_session() -> APIError:
    return APIError(401, "session_invalid", "Missing, invalid or expired session")


def account_service_unavailable() -> APIError:
    return APIError(503, "account_service_unavailable", "The account service cannot be reached")


def _read_response(response: httpx.Response) -> object:
    try:
        return response.json()
    except (ValueError, RecursionError):
        return None


class AccountCheckFailed(Exception):
    """A sanitized reason to discard the nightly account check."""


def _invalid_json_constant(_value):
    raise ValueError("Invalid JSON constant")


class AccountService:
    def __init__(self, client: httpx.AsyncClient, endpoint: httpx.URL):
        self._client = client
        self._endpoint = endpoint
        self._cache: OrderedDict[bytes, tuple[float, AccountIdentity]] = OrderedDict()
        self._lock = Lock()
        self._household_requests = Semaphore(5)

    def _get_cached(self, key: bytes) -> AccountIdentity | None:
        with self._lock:
            entry = self._cache.get(key)
            if entry is not None:
                expiry, account = entry
                if monotonic() < expiry:
                    return account
                del self._cache[key]
        return None

    def _remember(self, key: bytes, account: AccountIdentity, received_at: float) -> None:
        with self._lock:
            self._cache.pop(key, None)
            if len(self._cache) == _CACHE_LIMIT:
                now = monotonic()
                expired = [key for key, (expiry, _) in self._cache.items() if expiry <= now]
                for expired_key in expired:
                    del self._cache[expired_key]
                if len(self._cache) == _CACHE_LIMIT:
                    self._cache.popitem(last=False)
            self._cache[key] = (received_at + _CACHE_TTL, account)

    async def existing_accounts(self, account_ids: list[int], service_key: bytes) -> set[int]:
        path = self._endpoint.raw_path.removesuffix(b"/api/account") + b"/api/internal/accounts/exists"
        try:
            response = await self._client.post(
                self._endpoint.copy_with(raw_path=path),
                json={"account_ids": account_ids},
                headers={"Authorization": b"Bearer " + service_key},
                follow_redirects=False,
            )
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise AccountCheckFailed(type(exc).__name__) from None
        if response.status_code != 200:
            raise AccountCheckFailed(f"HTTP {response.status_code}")
        try:
            body = response.json(object_pairs_hook=tuple, parse_constant=_invalid_json_constant)
        except (ValueError, RecursionError):
            raise AccountCheckFailed("invalid JSON") from None
        # Read the field once without trusting a duplicate key to overwrite the first answer.
        values = [value for name, value in body if name == "existing"] if isinstance(body, tuple) else []
        existing = values[0] if len(values) == 1 else None
        if not isinstance(existing, list) or any(type(account_id) is not int for account_id in existing):
            raise AccountCheckFailed("invalid existing list")
        result = set(existing)
        if len(result) != len(existing) or not result.issubset(account_ids):
            raise AccountCheckFailed("unexpected existing IDs")
        return result

    async def household_data(self, token: str, space_id: int | None = None) -> object:
        path = self._endpoint.path.removesuffix("account") + "spaces"
        if space_id is not None:
            path += f"/{space_id}/members"
        try:
            async with self._household_requests:
                response = await self._client.get(
                    self._endpoint.copy_with(path=path), headers={"Authorization": f"Bearer {token}"},
                )
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            logger.warning("Stock household request failed: %s", type(exc).__name__)
        else:
            if response.status_code == 200:
                body = _read_response(response)
                if not isinstance(body, list):
                    raise account_service_unavailable()
                return body
            if response.status_code == 404 and space_id is not None:
                return None
            if response.status_code == 401:
                body = _read_response(response)
                if isinstance(body, dict) and body.get("code") == "session_invalid":
                    with self._lock:
                        self._cache.pop(sha256(token.encode("ascii")).digest(), None)
                    raise _invalid_session()
            logger.warning("Stock household service returned an unusable response: %d", response.status_code)
        raise account_service_unavailable()

    async def identify(self, token: str) -> AccountIdentity:
        key = sha256(token.encode("ascii")).digest()
        account = self._get_cached(key)
        if account is not None:
            return account

        try:
            response = await self._client.get(
                self._endpoint, headers={"Authorization": f"Bearer {token}"},
            )
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            logger.warning("Account service request failed: %s", type(exc).__name__)
        else:
            received_at = monotonic()
            if response.status_code in (200, 401):
                body = _read_response(response)
                if isinstance(body, dict):
                    if response.status_code == 401 and body.get("code") == "session_invalid":
                        raise _invalid_session()
                    if response.status_code == 200:
                        account_id = body.get("id")
                        display_name = body.get("display_name")
                        if (
                            type(account_id) is int
                            and 1 <= account_id <= _MAX_ACCOUNT_ID
                            and isinstance(display_name, str)
                            and display_name.strip()
                        ):
                            account = AccountIdentity(account_id, display_name)
                            self._remember(key, account, received_at)
                            return account
            logger.warning("Account service returned an unusable response: %d", response.status_code)

        raise account_service_unavailable()


async def require_account(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> AccountIdentity:
    if credentials is None or _token_format.fullmatch(credentials.credentials) is None:
        raise _invalid_session()

    # The session acquires a connection only when it first issues a database operation.
    account = await request.app.state.account_service.identify(credentials.credentials)
    await run_in_threadpool(ensure_personal_space, db, account.id, account.display_name)
    db.info["account_id"] = account.id
    return account
