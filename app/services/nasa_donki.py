# client pentru NASA DONKI (CCMC): flare-uri solare; fara cheie API
import logging
from datetime import date, datetime, timezone

import httpx

from app.core import config
from app.schemas.solar_flare import SolarFlareEvent
from app.services.flare_classes import parse_flare_class
from app.services.nasa_errors import NasaDataError, NasaResponseError, NasaUnavailableError

logger = logging.getLogger(__name__)

DONKI_SOURCE = "NASA DONKI"
M2M_CATALOG = "M2M_CATALOG"
# DONKI refuza ferestrele mai mari de 60 de zile
MAX_RANGE_DAYS = 60


def _get_json(path: str, params: dict):
    try:
        with httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0),
                          headers={"User-Agent": "AstroAlert"}) as client:
            response = client.get(f"{config.DONKI_BASE_URL}/{path}", params=params)
    except httpx.RequestError as error:
        logger.warning("DONKI request failed: %s", type(error).__name__)
        raise NasaUnavailableError("The DONKI service could not be reached.") from error

    if response.status_code != 200:
        raise NasaResponseError(f"DONKI responded with HTTP status {response.status_code}.",
                                status_code=response.status_code)
    try:
        return response.json()
    except ValueError as error:
        raise NasaDataError("DONKI returned a response that is not valid JSON.") from error


def _parse_time(value, field: str) -> datetime:
    # "YYYY-MM-DDTHH:MMZ" -> datetime UTC naiv (naiv, ca sa nu apara modificari false la upsert)
    if not isinstance(value, str):
        raise NasaDataError(f"DONKI returned an invalid {field}.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise NasaDataError(f"DONKI returned an invalid {field}.") from error
    if parsed.tzinfo is None:
        raise NasaDataError(f"DONKI returned an invalid {field}.")
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def _parse_flare(item) -> SolarFlareEvent:
    if not isinstance(item, dict):
        raise NasaDataError("DONKI returned a flare entry in an unexpected format.")

    flare_id = item.get("flrID")
    if not isinstance(flare_id, str) or not flare_id.strip():
        raise NasaDataError("DONKI returned a flare without a valid flrID.")

    class_type = item.get("classType")
    try:
        letter, magnitude = parse_flare_class(class_type)
    except ValueError as error:
        raise NasaDataError("DONKI returned a flare with an invalid classType.") from error

    begin_time = _parse_time(item.get("beginTime"), "beginTime")
    peak_time = _parse_time(item.get("peakTime"), "peakTime")
    end_raw = item.get("endTime")
    end_time = None if end_raw is None else _parse_time(end_raw, "endTime")

    active_region = item.get("activeRegionNum")
    if active_region is not None and (isinstance(active_region, bool)
                                      or not isinstance(active_region, int)):
        raise NasaDataError("DONKI returned a flare with an invalid activeRegionNum.")

    name = (f"{class_type} solar flare (AR {active_region})" if active_region is not None
            else f"{class_type} solar flare")
    return SolarFlareEvent(id=flare_id,
                           name=name,
                           event_date=begin_time.date(),
                           source=DONKI_SOURCE,
                           class_type=class_type,
                           class_letter=letter,
                           class_magnitude=float(magnitude),
                           begin_time=begin_time,
                           peak_time=peak_time,
                           end_time=end_time,
                           active_region=active_region)


def fetch_solar_flares(start_date: date, end_date: date) -> list[SolarFlareEvent]:
    if end_date < start_date or (end_date - start_date).days > MAX_RANGE_DAYS:
        raise ValueError(f"The date range must be between 0 and {MAX_RANGE_DAYS} days.")

    data = _get_json("FLR", {"startDate": start_date.strftime("%Y-%m-%d"),
                             "endDate": end_date.strftime("%Y-%m-%d"),
                             "catalog": M2M_CATALOG,
                             "version": "Latest"})
    if not isinstance(data, list):
        raise NasaDataError("DONKI returned a response that is not a list.")
    return [_parse_flare(item) for item in data]
