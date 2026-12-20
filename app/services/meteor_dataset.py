"""Incarcarea si validarea setului de date cu ploi de meteoriti."""

import json
import re
from datetime import date
from importlib import resources

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

DATASET_PACKAGE = "app.data"
DATASET_FILE = "meteor_showers.json"

_LONGITUDE_PATTERN = re.compile(r"^\d{1,3}(\.\d{1,2})?$")
_MONTH_DAY_PATTERN = re.compile(r"^\d{2}-\d{2}$")
_CODE_PATTERN = re.compile(r"^[A-Z]{3}$")


class DatasetError(Exception):
    """The meteor shower dataset cannot be read or is invalid."""


def parse_month_day(value: str) -> tuple[int, int]:
    """Parse "MM-DD" into (month, day); 02-29 is not allowed."""
    if not _MONTH_DAY_PATTERN.match(value):
        raise ValueError(f"invalid month-day: {value!r}")
    month, day = int(value[:2]), int(value[3:])
    try:
        # an nebisect: 02-29 este respins
        date(2001, month, day)
    except ValueError as error:
        raise ValueError(f"invalid month-day: {value!r}") from error
    return month, day


def _ordinal(value: str) -> int:
    month, day = parse_month_day(value)
    return date(2001, month, day).toordinal()


class MeteorShower(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    iau_number: int = Field(gt=0)
    name: str = Field(min_length=1)
    activity_start: str
    activity_end: str
    reference_max: str
    solar_longitude: str
    radiant_ra_deg: float = Field(ge=0, lt=360)
    radiant_dec_deg: float = Field(ge=-90, le=90)
    velocity_km_s: float = Field(gt=0)
    zhr: int = Field(gt=0)

    @field_validator("code")
    @classmethod
    def _check_code(cls, value: str) -> str:
        if not _CODE_PATTERN.match(value):
            raise ValueError("code must be 3 uppercase letters")
        return value

    @field_validator("activity_start", "activity_end", "reference_max")
    @classmethod
    def _check_month_day(cls, value: str) -> str:
        parse_month_day(value)
        return value

    @field_validator("solar_longitude")
    @classmethod
    def _check_longitude(cls, value: str) -> str:
        if not _LONGITUDE_PATTERN.match(value) or float(value) >= 360:
            raise ValueError("solar_longitude must be a decimal string below 360")
        return value

    @model_validator(mode="after")
    def _check_activity(self) -> "MeteorShower":
        start = _ordinal(self.activity_start)
        end = _ordinal(self.activity_end)
        peak = _ordinal(self.reference_max)
        if start <= end:
            inside = start <= peak <= end
        else:
            # activitate peste sfarsitul anului
            inside = peak >= start or peak <= end
        if not inside:
            raise ValueError("reference_max is outside the activity period")
        return self


class MeteorDatasetSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str
    publication: str
    editor: str
    table: str
    doi: str
    url: str
    edition: str
    note: str


class MeteorDataset(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: MeteorDatasetSource
    showers: tuple[MeteorShower, ...]

    @model_validator(mode="after")
    def _check_unique(self) -> "MeteorDataset":
        codes = [s.code for s in self.showers]
        numbers = [s.iau_number for s in self.showers]
        if len(set(codes)) != len(codes):
            raise ValueError("duplicate shower code")
        if len(set(numbers)) != len(numbers):
            raise ValueError("duplicate iau_number")
        return self


def parse_meteor_dataset(text: str) -> MeteorDataset:
    """Validate dataset JSON text; any problem becomes DatasetError."""
    try:
        return MeteorDataset.model_validate(json.loads(text))
    except (ValueError, ValidationError) as error:
        # ValidationError este si ea ValueError, dar o numim explicit
        raise DatasetError(f"invalid meteor shower dataset: {error}") from error


def load_meteor_dataset() -> MeteorDataset:
    try:
        text = (resources.files(DATASET_PACKAGE) / DATASET_FILE).read_text(encoding="utf-8")
    except (OSError, ModuleNotFoundError) as error:
        raise DatasetError(f"cannot read meteor shower dataset: {error}") from error
    return parse_meteor_dataset(text)


def load_meteor_showers() -> tuple[MeteorShower, ...]:
    return load_meteor_dataset().showers
