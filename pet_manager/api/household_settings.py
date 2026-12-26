"""Read household settings and merge changes under the space lock."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, model_validator
from pydantic.fields import FieldInfo
from sqlalchemy import select

from pet_manager.api.idempotency import WriteRoute, retryable
from pet_manager.api.models import (
    DEFAULT_DAY_START_HOUR,
    DEFAULT_TOPPERS_COUNT_AS_TREATS,
    DEFAULT_USE_BOWL_TARE,
    HouseholdSettings,
    Member,
)
from pet_manager.api.space_scope import use_space
from pet_manager.api.space_services import lock_space, record, require_member, space_not_found, validate_timezone
from pet_manager.api.spaces import Account, DB, SpaceHeader, _authorize_header_space, _space_id

router = APIRouter(route_class=WriteRoute)

_DESIGN_DEFAULTS = {
    "freezer_limit_days": 3,
    "thawed_limit_hours": 24,
    "leftover_reminder_minutes": 15,
    "unrecorded_meal_reminder_minutes": 60,
    "medicine_low_stock_days": 7,
    "due_date_reminder_days": [7, 1],
    "follow_up_reminder_days": 1,
    "vomit_link_hours": 3,
}


def _unique_days(days: list[int]) -> list[int]:
    if len(set(days)) != len(days):
        raise ValueError("Reminder days must be unique")
    return days


DayStart = Annotated[int, Field(strict=True, ge=0, le=23)]
FreezerDays = Annotated[int, Field(strict=True, ge=1, le=90)]
ThawedHours = Annotated[int, Field(strict=True, ge=1, le=72)]
LeftoverMinutes = Annotated[int, Field(strict=True, ge=5, le=240)]
UnrecordedMealMinutes = Annotated[int, Field(strict=True, ge=15, le=360)]
MedicineDays = Annotated[int, Field(strict=True, ge=1, le=60)]
DueDateDays = Annotated[
    list[Annotated[int, Field(strict=True, ge=0, le=60)]],
    Field(min_length=1, max_length=5, json_schema_extra={"uniqueItems": True}),
    AfterValidator(_unique_days),
]
FollowUpDays = Annotated[int, Field(strict=True, ge=0, le=14)]
VomitLinkHours = Annotated[int, Field(strict=True, ge=1, le=24)]


def _response_default(value) -> FieldInfo:
    return Field(json_schema_extra={"default": value})


class DesignParameters(BaseModel):
    freezer_limit_days: FreezerDays = _response_default(_DESIGN_DEFAULTS["freezer_limit_days"])
    thawed_limit_hours: ThawedHours = _response_default(_DESIGN_DEFAULTS["thawed_limit_hours"])
    leftover_reminder_minutes: LeftoverMinutes = _response_default(_DESIGN_DEFAULTS["leftover_reminder_minutes"])
    unrecorded_meal_reminder_minutes: UnrecordedMealMinutes = _response_default(
        _DESIGN_DEFAULTS["unrecorded_meal_reminder_minutes"],
    )
    medicine_low_stock_days: MedicineDays = _response_default(_DESIGN_DEFAULTS["medicine_low_stock_days"])
    due_date_reminder_days: DueDateDays = _response_default(_DESIGN_DEFAULTS["due_date_reminder_days"])
    follow_up_reminder_days: FollowUpDays = _response_default(_DESIGN_DEFAULTS["follow_up_reminder_days"])
    vomit_link_hours: VomitLinkHours = _response_default(_DESIGN_DEFAULTS["vomit_link_hours"])


class HouseholdSettingsResponse(BaseModel):
    timezone: str | None
    day_start_hour: DayStart = _response_default(DEFAULT_DAY_START_HOUR)
    toppers_count_as_treats: bool = _response_default(DEFAULT_TOPPERS_COUNT_AS_TREATS)
    use_bowl_tare: bool = _response_default(DEFAULT_USE_BOWL_TARE)
    design_parameters: DesignParameters


def _omitted() -> None:
    return None


class _NonemptyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"minProperties": 1})

    @model_validator(mode="after")
    def _not_empty(self):
        if not self.model_fields_set:
            raise ValueError("Supply at least one field")
        return self


class DesignParametersPatch(_NonemptyPatch):
    freezer_limit_days: FreezerDays = Field(default_factory=_omitted)
    thawed_limit_hours: ThawedHours = Field(default_factory=_omitted)
    leftover_reminder_minutes: LeftoverMinutes = Field(default_factory=_omitted)
    unrecorded_meal_reminder_minutes: UnrecordedMealMinutes = Field(default_factory=_omitted)
    medicine_low_stock_days: MedicineDays = Field(default_factory=_omitted)
    due_date_reminder_days: DueDateDays = Field(default_factory=_omitted)
    follow_up_reminder_days: FollowUpDays = Field(default_factory=_omitted)
    vomit_link_hours: VomitLinkHours = Field(default_factory=_omitted)


class HouseholdSettingsPatch(_NonemptyPatch):
    timezone: str = Field(default_factory=_omitted, strict=True)
    day_start_hour: DayStart = Field(default_factory=_omitted)
    toppers_count_as_treats: StrictBool = Field(default_factory=_omitted)
    use_bowl_tare: StrictBool = Field(default_factory=_omitted)
    design_parameters: DesignParametersPatch = Field(default_factory=_omitted)


def _response(settings: HouseholdSettings) -> HouseholdSettingsResponse:
    return HouseholdSettingsResponse(
        timezone=settings.timezone,
        day_start_hour=settings.day_start_hour,
        toppers_count_as_treats=settings.toppers_count_as_treats,
        use_bowl_tare=settings.use_bowl_tare,
        design_parameters=DesignParameters(**(_DESIGN_DEFAULTS | (settings.design_parameters or {}))),
    )


@router.get("/household-settings", operation_id="getHouseholdSettings", response_model=HouseholdSettingsResponse)
def get_household_settings(account: Account, db: DB, space_header: SpaceHeader = None):
    with use_space(db, _space_id(space_header)):
        settings = db.scalar(
            select(HouseholdSettings).join(Member, Member.space_id == HouseholdSettings.space_id)
            .where(Member.account_id == account.id, Member.archived_at.is_(None)),
        )
        if settings is None:
            raise space_not_found()
        return _response(settings)


def _update_design_parameters(settings: HouseholdSettings, updates: dict) -> dict:
    overrides = dict(settings.design_parameters or {})
    changes = {}
    for name, value in updates.items():
        default = _DESIGN_DEFAULTS[name]
        previous = overrides.get(name, default)
        if previous != value:
            changes[name] = [previous, value]
            if value == default:
                overrides.pop(name, None)
            else:
                overrides[name] = value
    if changes:
        settings.design_parameters = overrides or None
    return changes


@router.patch(
    "/household-settings",
    operation_id="updateHouseholdSettings",
    response_model=HouseholdSettingsResponse,
    dependencies=[Depends(_authorize_header_space)],
)
@retryable
def update_household_settings(body: HouseholdSettingsPatch, account: Account, db: DB, space_header: SpaceHeader = None):
    space = lock_space(db, _space_id(space_header))
    with use_space(db, space.id):
        actor = require_member(db, account.id)
        settings = db.get_one(HouseholdSettings, space.id)
        updates = body.model_dump(exclude_unset=True)
        validate_timezone(updates.get("timezone"))
        design_changes = _update_design_parameters(settings, updates.pop("design_parameters", {}))
        changes = {"design_parameters": design_changes} if design_changes else {}
        for name, value in updates.items():
            previous = getattr(settings, name)
            if value != previous:
                changes[name] = [previous, value]
                setattr(settings, name, value)
        if changes:
            record(db, actor, "settings.update", changes=changes)
        response = _response(settings)
        db.commit()
        return response
