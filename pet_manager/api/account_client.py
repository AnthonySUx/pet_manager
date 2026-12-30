"""Bounded, strictly validated requests to the shared account service."""

import asyncio
import logging
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from pydantic import AfterValidator, BaseModel, Field, StringConstraints, TypeAdapter, ValidationError

from pet_manager.api.errors import APIError

logger = logging.getLogger(__name__)


def _uuid(raw: str) -> str:
    if str(UUID(raw)) != raw:
        raise ValueError("Expected canonical UUID")
    return raw


Subject = Annotated[str, AfterValidator(_uuid)]
InboundUUID = Annotated[str, AfterValidator(lambda value: _uuid(value.lower()))]
PositiveID = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
Credential = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]
Name = Annotated[str, StringConstraints(min_length=1, max_length=30)]
Locale = Literal["zh-CN", "en"]


class PublicConfig(BaseModel):
    service_id: Subject
    email_verification: bool
    client_iterations: Annotated[int, Field(strict=True, ge=600000, le=2**31 - 1)]


class LoginIdentity(BaseModel):
    service_id: Subject
    kind: Literal["login"]
    account_id: Subject
    session_version: PositiveID
    display_name: Name
    locale: Locale


class RemovalResource(BaseModel):
    space_id: PositiveID
    member_id: PositiveID


class Confirmation(BaseModel):
    service_id: Subject
    kind: str
    account_id: Subject
    session_version: PositiveID
    action: str
    resource: RemovalResource


class ActiveStatus(BaseModel):
    account_id: Subject
    state: Literal["active"]
    session_version: PositiveID


class InactiveStatus(BaseModel):
    account_id: Subject
    state: Literal["unknown", "deleted"]


AccountStatus = Annotated[ActiveStatus | InactiveStatus, Field(discriminator="state")]


class StatusBatch(BaseModel):
    service_id: Subject
    accounts: list[AccountStatus]


_login = TypeAdapter(LoginIdentity)
_confirmation = TypeAdapter(Confirmation)
_status = TypeAdapter(StatusBatch)
_config = TypeAdapter(PublicConfig)
_retryable = (TimeoutError, httpx.TimeoutException, httpx.ReadError, httpx.WriteError,
              httpx.ConnectError, httpx.RemoteProtocolError)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate object key")
        result[key] = value
    return result


def _constant(_value):
    raise ValueError("Invalid JSON constant")


def read_json(response: httpx.Response):
    try:
        return response.json(object_pairs_hook=_pairs, parse_constant=_constant)
    except (ValueError, RecursionError):
        return None


def account_service_unavailable() -> APIError:
    return APIError(503, "account_service_unavailable", "The account service cannot be reached")


def login_code_invalid() -> APIError:
    return APIError(401, "login_code_invalid", "Invalid or expired login code")


def confirmation_invalid() -> APIError:
    return APIError(403, "confirmation_invalid", "Invalid or expired confirmation")


class AccountService:
    def __init__(self, client: httpx.AsyncClient, url: httpx.URL, service_id: UUID, key: bytes):
        self.client = client
        self.url = str(url)
        self.service_id = str(service_id)
        self.key = key
        self.redeem_slots = asyncio.Semaphore(10)

    async def _send(self, method, path, *, body=None):
        async with asyncio.timeout(5):
            return await self.client.request(
                method, self.url + path, json=body,
                headers={"Authorization": b"Bearer " + self.key} if method == "POST" else {},
            )

    async def _redeem(self, body):
        try:
            await asyncio.wait_for(self.redeem_slots.acquire(), timeout=5)
        except TimeoutError:
            raise account_service_unavailable() from None
        try:
            for attempt in range(2):
                try:
                    return await self._send("POST", "/internal/v1/grants/redeem", body=body)
                except _retryable:
                    if attempt:
                        raise account_service_unavailable() from None
                except (httpx.HTTPError, httpx.InvalidURL):
                    raise account_service_unavailable() from None
        finally:
            self.redeem_slots.release()

    def _body(self, response, adapter):
        if response.status_code == 401:
            logger.error("Account service rejected its service key")
        if response.status_code != 200:
            raise account_service_unavailable()
        data = read_json(response)
        try:
            payload = adapter.validate_python(data, strict=True)
        except ValidationError:
            raise account_service_unavailable() from None
        if payload.service_id != self.service_id:
            logger.error("Account service ID did not match configuration")
            raise account_service_unavailable()
        return payload

    async def redeem_login(self, code, verifier):
        response = await self._redeem(
            {"kind": "login", "code": code, "verifier": verifier, "redemption_id": str(uuid4())},
        )
        payload = read_json(response)
        if response.status_code == 403 and isinstance(payload, dict) and payload.get("code") == "grant_invalid":
            raise login_code_invalid()
        return self._body(response, _login)

    async def redeem_confirmation(self, code, redemption_id, subject, space_id, member_id):
        response = await self._redeem({"kind": "confirmation", "code": code, "redemption_id": redemption_id})
        payload = read_json(response)
        if response.status_code == 403 and isinstance(payload, dict) and payload.get("code") == "grant_invalid":
            raise confirmation_invalid()
        if response.status_code != 200:
            return self._body(response, _confirmation)
        try:
            result = _confirmation.validate_python(payload, strict=True)
        except ValidationError:
            try:
                _login.validate_python(payload, strict=True)
            except ValidationError:
                raise account_service_unavailable() from None
            raise confirmation_invalid() from None
        if result.service_id != self.service_id:
            logger.error("Account service ID did not match configuration")
            raise confirmation_invalid()
        if (
            result.kind != "confirmation" or result.action != "space.remove_member"
            or (result.account_id, result.resource.space_id, result.resource.member_id) != (subject, space_id, member_id)
        ):
            raise confirmation_invalid()
        return result

    async def status(self, subjects):
        try:
            response = await self._send("POST", "/internal/v1/accounts/status", body={"account_ids": subjects})
        except (TimeoutError, httpx.HTTPError, httpx.InvalidURL):
            raise account_service_unavailable() from None
        batch = self._body(response, _status)
        result = {status.account_id: status for status in batch.accounts}
        if len(result) != len(batch.accounts) or result.keys() != set(subjects):
            raise account_service_unavailable()
        return result

    async def check_config(self):
        try:
            response = await self._send("GET", "/v1/config")
        except (TimeoutError, httpx.HTTPError, httpx.InvalidURL):
            raise account_service_unavailable() from None
        self._body(response, _config)
