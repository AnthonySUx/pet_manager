"""Read the current household data needed for imports and direct invitations."""

from asyncio import gather
from typing import Annotated, Literal

from fastapi import Request
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from pet_manager.api.auth import AccountIdentity, AccountService, account_service_unavailable
from pet_manager.api.errors import APIError
from pet_manager.api.space_services import MAX_ID
from pet_manager.api.spaces import Color, MemberName, SpaceName

PositiveID = Annotated[int, Field(strict=True, ge=1, le=MAX_ID)]


class StockSpace(BaseModel):
    id: PositiveID
    kind: Literal["personal", "shared"]
    name: SpaceName
    member_id: PositiveID
    member_count: Annotated[int, Field(strict=True, ge=1)]
    can_remove: Annotated[bool, Field(strict=True)]


class StockMember(BaseModel):
    account_id: PositiveID
    name: MemberName
    color: Color


_space_list = TypeAdapter(list[StockSpace])
_member_list = TypeAdapter(list[StockMember])


class StockHouseholds:
    def __init__(self, request: Request, account: AccountIdentity):
        self._service: AccountService = request.app.state.account_service
        self._token = request.headers["Authorization"].partition(" ")[2]
        self._account_id = account.id

    async def spaces(self) -> dict[int, StockSpace]:
        payload = await self._service.household_data(self._token)
        rows = _validated_rows(_space_list, payload, "id")
        return {space.id: space for space in rows if space.kind == "shared"}

    async def members(self, source_id: int) -> dict[int, StockMember] | None:
        payload = await self._service.household_data(self._token, source_id)
        if payload is None:
            return None
        rows = _validated_rows(_member_list, payload, "account_id")
        result = {member.account_id: member for member in rows}
        if self._account_id not in result:
            raise account_service_unavailable()
        return result

    async def import_sources(self, ids: list[int]) -> dict[int, tuple[StockSpace, StockMember]]:
        spaces = await self.spaces()
        candidates = [spaces[space_id] for space_id in ids if space_id in spaces]
        # Collect all results so a failed request cannot leave upstream tasks running.
        member_lists = await gather(*(self.members(space.id) for space in candidates), return_exceptions=True)
        for result in member_lists:
            if isinstance(result, APIError) and result.code == "session_invalid":
                raise result
        imported = {}
        for space, result in zip(candidates, member_lists, strict=True):
            if isinstance(result, BaseException):
                raise result
            if result is not None:
                imported[space.id] = (space, result[self._account_id])
        return imported


def _validated_rows(adapter: TypeAdapter, payload: object, key: str) -> list:
    try:
        rows = adapter.validate_python(payload, strict=True)
    except ValidationError:
        raise account_service_unavailable() from None
    if len({getattr(row, key) for row in rows}) != len(rows):
        raise account_service_unavailable()
    return rows
