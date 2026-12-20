"""Calculul maximului anual al ploilor de meteoriti din longitudinea solara."""

import math
from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict

from app.schemas.meteor_shower import MeteorShowerEvent
from app.core.years import FIRST_SUPPORTED_YEAR, LAST_SUPPORTED_YEAR
from app.services.meteor_dataset import DatasetError, MeteorShower, parse_month_day

METEOR_SHOWER_SOURCE = "IMO Meteor Shower Calendar"
_J2000 = datetime(2000, 1, 1, 12)
_SEARCH_DAYS = 5


class MeteorShowerOccurrence(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    iau_number: int
    name: str
    year: int
    peak_at: datetime
    activity_start: date
    activity_end: date
    solar_longitude: str
    zhr: int
    radiant_ra_deg: float
    radiant_dec_deg: float
    velocity_km_s: float


def solar_longitude_j2000(moment: datetime) -> float:
    """Sun's ecliptic longitude (degrees, J2000 frame), Meeus low precision."""
    days = (moment - _J2000).total_seconds() / 86400
    t = days / 36525
    l0 = 280.46646 + 36000.76983 * t + 0.0003032 * t**2
    m = math.radians(357.52911 + 35999.05029 * t - 0.0001537 * t**2)
    c = (
        (1.914602 - 0.004817 * t - 0.000014 * t**2) * math.sin(m)
        + (0.019993 - 0.000101 * t) * math.sin(2 * m)
        + 0.000289 * math.sin(3 * m)
    )
    # corectie de precesiune catre J2000: -0.01397 grade pe an de la 2000
    return (l0 + c - 0.01397 * (100 * t)) % 360


def _difference(moment: datetime, target: float) -> float:
    """Signed angular difference in [-180, 180), safe around 0/360."""
    return (solar_longitude_j2000(moment) - target + 180) % 360 - 180


def find_peak(longitude: str, year: int, reference: tuple[int, int]) -> datetime:
    """Naive UTC moment, rounded to the minute, when the Sun reaches `longitude`."""
    target = float(longitude)
    centre = datetime(year, reference[0], reference[1])
    low = centre - timedelta(days=_SEARCH_DAYS)
    high = centre + timedelta(days=_SEARCH_DAYS)
    if _difference(low, target) > 0 or _difference(high, target) < 0:
        raise ValueError("longitude not reached near the reference date")
    for _ in range(50):
        middle = low + (high - low) / 2
        if _difference(middle, target) < 0:
            low = middle
        else:
            high = middle
    moment = low + (high - low) / 2
    # rotunjire la minut (jumatatea in sus)
    return (moment + timedelta(seconds=30)).replace(second=0, microsecond=0)


def shower_occurrence(shower: MeteorShower, year: int) -> MeteorShowerOccurrence:
    try:
        peak_at = find_peak(shower.solar_longitude, year, parse_month_day(shower.reference_max))
    except ValueError as error:
        # longitudine incompatibila cu data de referinta = set de date gresit
        raise DatasetError(f"{shower.code}: longitude does not match reference date") from error
    peak_day = peak_at.date()
    start_month, start_day = parse_month_day(shower.activity_start)
    end_month, end_day = parse_month_day(shower.activity_end)
    # inceputul = cea mai recenta data <= maxim; sfarsitul = cea mai apropiata >= maxim
    start = date(peak_day.year, start_month, start_day)
    if start > peak_day:
        start = date(peak_day.year - 1, start_month, start_day)
    end = date(peak_day.year, end_month, end_day)
    if end < peak_day:
        end = date(peak_day.year + 1, end_month, end_day)
    return MeteorShowerOccurrence(
        code=shower.code,
        iau_number=shower.iau_number,
        name=shower.name,
        year=peak_day.year,
        peak_at=peak_at,
        activity_start=start,
        activity_end=end,
        solar_longitude=shower.solar_longitude,
        zhr=shower.zhr,
        radiant_ra_deg=shower.radiant_ra_deg,
        radiant_dec_deg=shower.radiant_dec_deg,
        velocity_km_s=shower.velocity_km_s,
    )


def generate_occurrences(
    showers: tuple[MeteorShower, ...] | list[MeteorShower],
    first_year: int = FIRST_SUPPORTED_YEAR,
    last_year: int = LAST_SUPPORTED_YEAR,
) -> list[MeteorShowerOccurrence]:
    occurrences = [
        shower_occurrence(shower, year)
        for shower in showers
        for year in range(first_year, last_year + 1)
    ]
    return sorted(occurrences, key=lambda o: o.peak_at)


def to_meteor_shower_event(occurrence: MeteorShowerOccurrence, edition: str) -> MeteorShowerEvent:
    return MeteorShowerEvent(
        id=f"IMO-{occurrence.code}-{occurrence.year}",
        name=f"{occurrence.name} {occurrence.year}",
        event_date=occurrence.peak_at.date(),
        source=METEOR_SHOWER_SOURCE,
        shower_code=occurrence.code,
        iau_number=occurrence.iau_number,
        peak_at=occurrence.peak_at,
        peak_solar_longitude_deg=float(occurrence.solar_longitude),
        activity_start=occurrence.activity_start,
        activity_end=occurrence.activity_end,
        zhr=occurrence.zhr,
        radiant_ra_deg=occurrence.radiant_ra_deg,
        radiant_dec_deg=occurrence.radiant_dec_deg,
        velocity_km_s=occurrence.velocity_km_s,
        dataset_edition=edition,
    )
