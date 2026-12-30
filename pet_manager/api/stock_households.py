"""Read Stock Manager households using service credentials and UUID subjects."""

import asyncio
import logging
from typing import Annotated

import httpx
from fastapi import Request
from pydantic import BaseModel, Field, StringConstraints, TypeAdapter, ValidationError

from pet_manager.api.account_client import Name, PositiveID, Subject, read_json
from pet_manager.api.auth import AccountIdentity
from pet_manager.api.errors import APIError

logger = logging.getLogger(__name__)


class StockMember(BaseModel):
    account_id: Subject
    name: Name
    color: Annotated[str, StringConstraints(pattern="^#[0-9A-Fa-f]{6}$")]


class StockSpace(BaseModel):
    id: PositiveID
    name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    members: Annotated[list[StockMember], Field(min_length=1)]

    @property
    def member_count(self):
        return len(self.members)


class StockResponse(BaseModel):
    households: list[StockSpace]


_response = TypeAdapter(StockResponse)


def stock_manager_unavailable() -> APIError:
    return APIError(503, "stock_manager_unavailable", "Stock Manager could not provide households")


class HouseholdClient:
    def __init__(self, client, url, key):
        self.client = client
        self.url = url
        self.key = key
        self.slots = asyncio.Semaphore(5)

    async def list_for(self, subject):
        if self.url is None:
            return {}
        try:
            async with asyncio.timeout(5), self.slots:
                response = await self.client.post(
                    str(self.url) + "/api/internal/households/list",
                    headers={"Authorization": b"Bearer " + self.key},
                    json={"account_id": subject},
                )
        except (TimeoutError, httpx.HTTPError, httpx.InvalidURL):
            logger.warning("Stock Manager household request failed")
            raise stock_manager_unavailable() from None
        if response.status_code != 200:
            logger.warning("Stock Manager household request returned HTTP %d", response.status_code)
            raise stock_manager_unavailable()
        try:
            payload = _response.validate_python(read_json(response), strict=True)
        except ValidationError:
            raise stock_manager_unavailable() from None
        households = {}
        for space in payload.households:
            members = {member.account_id for member in space.members}
            if space.id in households or len(members) != len(space.members) or subject not in members:
                raise stock_manager_unavailable()
            households[space.id] = space
        return households


class StockHouseholds:
    def __init__(self, request: Request, account: AccountIdentity):
        self.service = request.app.state.stock_households
        self.subject = account.subject

    async def spaces(self):
        return await self.service.list_for(self.subject)

    async def members(self, source_id):
        space = (await self.spaces()).get(source_id)
        return {member.account_id: member for member in space.members} if space else None

    async def import_sources(self, ids):
        spaces = await self.spaces()
        return {
            space.id: (space, next(member for member in space.members if member.account_id == self.subject))
            for space_id in ids if (space := spaces.get(space_id)) is not None
        }
