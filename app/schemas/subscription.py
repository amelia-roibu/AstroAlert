# regulile abonamentelor: cate un model pentru fiecare tip de eveniment, cu criteriile lui
# crearea si modificarea (dupa combinarea cu valorile salvate) trec prin aceleasi modele

from datetime import datetime
from typing import Annotated, Literal, get_args

from pydantic import (AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StrictBool,
                      TypeAdapter, ValidationInfo, field_validator)
from pydantic_core import PydanticCustomError

from app.models.subscription import SubscriptionEventType, SubscriptionTrigger
from app.schemas.eclipse import LunarEclipseSubtype, SolarEclipseSubtype
from app.services.flare_classes import parse_flare_class

# valoarea maxima a unei coloane INT in SQL Server; peste limita SQLite ar da eroare
MAX_INT = 2_147_483_647

SUBTYPES = {"solar": get_args(SolarEclipseSubtype), "lunar": get_args(LunarEclipseSubtype)}


def _lowercase(value):
    return value.lower() if isinstance(value, str) else value


def _region(value: str) -> str:
    if value != value.strip():
        raise PydanticCustomError("outer_whitespace", "Must not start or end with whitespace")
    if not value.isprintable():
        raise PydanticCustomError("not_printable", "Must not contain control or invisible characters")
    return value


def _flare_class(value: str) -> str:
    try:
        # parse_flare_class accepta si cifre din alte alfabete
        if not value.isascii():
            raise ValueError
        parse_flare_class(value)
    except ValueError:
        raise PydanticCustomError("flare_class", "Must be a flare class such as M, M1.5 or X2") from None
    return value.upper()


# strict: "5", true sau 7.0 pentru un numar intreg sunt refuzate, nu convertite
PositiveKm = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
Speed = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
Magnitude = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Zhr = Annotated[int, Field(strict=True, ge=0, le=MAX_INT)]
ReminderDays = Annotated[int, Field(strict=True, ge=1, le=60, description="Days before the event")]
EclipseType = Literal["solar", "lunar"]
EclipseSubtype = Annotated[Literal[SolarEclipseSubtype, LunarEclipseSubtype], BeforeValidator(_lowercase)]
Region = Annotated[str, Field(strict=True, min_length=1, max_length=100), AfterValidator(_region)]
FlareClass = Annotated[str, Field(strict=True, max_length=10), AfterValidator(_flare_class)]


class _StrictModel(BaseModel):
    # un camp necunoscut sau un criteriu al altui tip este refuzat, nu ignorat
    model_config = ConfigDict(extra="forbid")


class _OnAppearance(_StrictModel):
    trigger: Literal[SubscriptionTrigger.ON_APPEARANCE] = SubscriptionTrigger.ON_APPEARANCE


class _Reminder(_StrictModel):
    trigger: Literal[SubscriptionTrigger.REMINDER] = SubscriptionTrigger.REMINDER
    remind_days_before: ReminderDays = 7


class NeoSubscription(_OnAppearance):
    event_type: Literal[SubscriptionEventType.NEO]
    hazardous_only: StrictBool | None = None
    max_distance_km: PositiveKm | None = None
    min_diameter_km: PositiveKm | None = None


class SolarFlareSubscription(_OnAppearance):
    event_type: Literal[SubscriptionEventType.SOLAR_FLARE]
    min_flare_class: FlareClass | None = None


class CmeSubscription(_OnAppearance):
    event_type: Literal[SubscriptionEventType.CME]
    min_cme_speed_km_s: Speed | None = None


class EclipseSubscription(_Reminder):
    event_type: Literal[SubscriptionEventType.ECLIPSE]
    # inaintea subtipului, ca validarea lui sa il poata citi
    eclipse_type: EclipseType | None = Field(default=None, description="null means both")
    eclipse_subtype: EclipseSubtype | None = None
    visibility_region: Region | None = None
    min_magnitude: Magnitude | None = None

    @field_validator("eclipse_subtype")
    @classmethod
    def _subtype_exists_for_the_type(cls, value: str | None, info: ValidationInfo) -> str | None:
        eclipse_type = info.data.get("eclipse_type")
        if value is not None and eclipse_type is not None and value not in SUBTYPES[eclipse_type]:
            raise PydanticCustomError("eclipse_subtype", "A {eclipse_type} eclipse cannot be {subtype}",
                                      {"eclipse_type": eclipse_type, "subtype": value})
        return value


class MeteorShowerSubscription(_Reminder):
    event_type: Literal[SubscriptionEventType.METEOR_SHOWER]
    min_zhr: Zhr | None = None


SubscriptionCreate = Annotated[NeoSubscription | EclipseSubscription | MeteorShowerSubscription
                               | SolarFlareSubscription | CmeSubscription,
                               Field(discriminator="event_type")]

subscription_rules = TypeAdapter(SubscriptionCreate)


def _without_default(schema: dict) -> None:
    # None inseamna aici "netrimis"; null trimis explicit este refuzat
    schema.pop("default", None)


class SubscriptionUpdate(_StrictModel):
    # doar campurile trimise conteaza (exclude_unset); ce criterii sunt permise pentru tipul
    # abonamentului decide subscription_rules, dupa combinarea cu valorile salvate
    is_active: StrictBool = Field(default=None, json_schema_extra=_without_default)
    remind_days_before: ReminderDays = Field(default=None, json_schema_extra=_without_default)
    hazardous_only: StrictBool | None = None
    max_distance_km: PositiveKm | None = None
    min_diameter_km: PositiveKm | None = None
    eclipse_type: EclipseType | None = None
    eclipse_subtype: EclipseSubtype | None = None
    visibility_region: Region | None = None
    min_magnitude: Magnitude | None = None
    min_zhr: Zhr | None = None
    min_flare_class: FlareClass | None = None
    min_cme_speed_km_s: Speed | None = None


class SubscriptionResponse(BaseModel):
    """Criteria that are not set, or do not apply to the event type, are null."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_type: SubscriptionEventType
    trigger: SubscriptionTrigger
    remind_days_before: int | None = Field(description="Only for reminders")
    is_active: bool
    created_at: datetime = Field(description="UTC")
    updated_at: datetime = Field(description="UTC")
    hazardous_only: bool | None
    max_distance_km: float | None
    min_diameter_km: float | None
    eclipse_type: EclipseType | None
    eclipse_subtype: str | None
    visibility_region: str | None
    min_magnitude: float | None
    min_zhr: int | None
    min_flare_class: str | None
    min_cme_speed_km_s: float | None


class AdminSubscriptionResponse(SubscriptionResponse):
    user_id: int


class _Page(BaseModel):
    total_subscriptions: int = Field(description="Subscriptions matching the filters, before paging")
    limit: int
    offset: int


class SubscriptionListResponse(_Page):
    subscriptions: list[SubscriptionResponse] = Field(description="Newest first")


class AdminSubscriptionListResponse(_Page):
    subscriptions: list[AdminSubscriptionResponse] = Field(description="Newest first")
