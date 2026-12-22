# client pentru NASA DONKI (CCMC): flare-uri solare; fara cheie API
import json
import logging
import re
from datetime import date, datetime, timezone

import httpx

from app.core import config
from app.schemas.cme import CmeEvent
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


# ---------------------------------------------------------------- CME

_ANALYSIS_ID_RE = re.compile(r"/CMEAnalysis/(\d+)/")
_SIMULATION_ID_RE = re.compile(r"/WSA-ENLIL/(\d+)/")
# eticheta interna AstroAlert pentru "fara impact sau impact mic"
EARTH_IMPACT_NONE = "none_or_little"


def _id_from_link(entry, pattern) -> int | None:
    if not isinstance(entry, dict):
        return None
    link = entry.get("link")
    if not isinstance(link, str):
        return None
    match = pattern.search(link)
    return int(match.group(1)) if match else None


def analysis_id(analysis) -> int | None:
    return _id_from_link(analysis, _ANALYSIS_ID_RE)


def simulation_id(simulation) -> int | None:
    return _id_from_link(simulation, _SIMULATION_ID_RE)


def _safe_time(value) -> datetime | None:
    # varianta care nu ridica: timp invalid = lipsa
    try:
        return _parse_time(value, "time")
    except NasaDataError:
        return None


def _canonical(entry) -> str:
    return json.dumps(entry, sort_keys=True, default=str)


def _dedup_by_id(activity_id: str, entries: list[tuple[int, dict]], label: str) -> list[tuple[int, dict]]:
    # continut identic -> o singura intrare; continut diferit -> toate intrarile acelui id sunt excluse
    groups: dict[int, list[dict]] = {}
    for entry_id, entry in entries:
        groups.setdefault(entry_id, []).append(entry)
    result = []
    for entry_id, group in groups.items():
        if len({_canonical(entry) for entry in group}) > 1:
            logger.warning("DONKI duplicate conflict: CME %s %s %s excluded", activity_id, label, entry_id)
            continue
        result.append((entry_id, group[0]))
    return result


def ranked_analyses(activity_id: str, analyses) -> list[dict]:
    # candidatii valizi, deduplicati, cel mai bun primul (D8)
    if not isinstance(analyses, list):
        return []
    candidates: list[tuple[int, dict]] = []
    for analysis in analyses:
        found_id = analysis_id(analysis)
        if found_id is None or _safe_time(analysis.get("submissionTime")) is None:
            logger.warning("DONKI invalid CMEAnalysis candidate for CME %s excluded", activity_id)
            continue
        candidates.append((found_id, analysis))

    def rank(item):
        found_id, analysis = item
        return (analysis.get("isMostAccurate") is True,
                analysis.get("featureCode") == "LE",
                _safe_time(analysis.get("submissionTime")),
                found_id)

    unique = _dedup_by_id(activity_id, candidates, "CMEAnalysis")
    unique.sort(key=rank, reverse=True)
    return [analysis for _, analysis in unique]


def select_representative_analysis(activity_id: str, analyses) -> dict | None:
    ranked = ranked_analyses(activity_id, analyses)
    return ranked[0] if ranked else None


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _simulation_is_complete(simulation: dict) -> bool:
    return (_safe_time(simulation.get("modelCompletionTime")) is not None
            and _is_number(simulation.get("au"))
            and isinstance(simulation.get("isEarthGB"), bool)
            and isinstance(simulation.get("isEarthMinorImpact"), bool)
            and "estimatedShockArrivalTime" in simulation
            and (simulation["estimatedShockArrivalTime"] is None
                 or _safe_time(simulation["estimatedShockArrivalTime"]) is not None))


def select_earth_simulation(activity_id: str, ranked) -> tuple[dict | None, str | None, bool]:
    # (simulare aleasa, featureCode al analizei care o contine, exista macar o simulare); D9, optiunea B
    ranked = ranked or []
    entries: list[tuple[int, dict]] = []
    any_simulation = False
    for analysis in ranked:
        enlil_list = analysis.get("enlilList")
        if not isinstance(enlil_list, list):
            continue
        for simulation in enlil_list:
            any_simulation = True
            found_id = simulation_id(simulation)
            if found_id is None:
                logger.warning("DONKI WSA-ENLIL simulation without numeric id for CME %s excluded", activity_id)
                continue
            entries.append((found_id, simulation))

    complete = []
    for found_id, simulation in _dedup_by_id(activity_id, entries, "WSA-ENLIL"):
        if _simulation_is_complete(simulation):
            complete.append((found_id, simulation))
        else:
            logger.warning("DONKI incomplete WSA-ENLIL %s for CME %s excluded", found_id, activity_id)
    if not complete:
        return None, None, any_simulation

    def key(item):
        found_id, simulation = item
        au = float(simulation["au"])
        return (au == 2.0, -au, _safe_time(simulation["modelCompletionTime"]), found_id)

    best_id, best = max(complete, key=key)
    feature_code = None
    for analysis in ranked:
        enlil_list = analysis.get("enlilList")
        if isinstance(enlil_list, list) and any(simulation_id(s) == best_id for s in enlil_list):
            feature_code = analysis.get("featureCode")
            break
    return best, feature_code, any_simulation


def classify_earth_impact(simulation, any_simulation) -> str:
    if simulation is None:
        return "incomplete" if any_simulation else "not_modeled"
    if simulation.get("isEarthGB") is True:
        return "glancing_blow"
    if simulation.get("isEarthMinorImpact") is True:
        return "minor_impact"
    if _safe_time(simulation.get("estimatedShockArrivalTime")) is not None:
        return "impact"
    return EARTH_IMPACT_NONE


def _optional_number(activity_id: str, value, field: str) -> float | None:
    if value is None:
        return None
    if not _is_number(value):
        logger.warning("DONKI invalid %s for CME %s ignored", field, activity_id)
        return None
    return float(value)


def _optional_code(activity_id: str, value, max_length: int, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > max_length:
        logger.warning("DONKI invalid %s for CME %s ignored", field, activity_id)
        return None
    return value


def _parse_cme(item) -> CmeEvent:
    if not isinstance(item, dict):
        raise NasaDataError("DONKI returned a CME entry in an unexpected format.")
    activity_id = item.get("activityID")
    if not isinstance(activity_id, str) or not activity_id.strip():
        raise NasaDataError("DONKI returned a CME without a valid activityID.")
    start_time = _parse_time(item.get("startTime"), "startTime")

    analyses = item.get("cmeAnalyses")
    if analyses is not None and not isinstance(analyses, list):
        logger.warning("DONKI invalid cmeAnalyses for CME %s ignored", activity_id)
    ranked = ranked_analyses(activity_id, analyses)
    analysis = ranked[0] if ranked else None
    simulation, simulation_feature_code, any_simulation = select_earth_simulation(activity_id, ranked)

    values = {}
    if analysis is not None:
        values.update(speed_km_s=_optional_number(activity_id, analysis.get("speed"), "speed"),
                      half_angle_deg=_optional_number(activity_id, analysis.get("halfAngle"), "halfAngle"),
                      cme_type=_optional_code(activity_id, analysis.get("type"), 2, "type"),
                      analysis_feature_code=_optional_code(activity_id, analysis.get("featureCode"), 4, "featureCode"),
                      analysis_submission_time=_safe_time(analysis.get("submissionTime")))
    if simulation is not None:
        values.update(earth_arrival_time=_safe_time(simulation.get("estimatedShockArrivalTime")),
                      earth_impact_model_completion_time=_safe_time(simulation.get("modelCompletionTime")),
                      earth_impact_simulation_id=simulation_id(simulation),
                      earth_impact_simulation_au=float(simulation["au"]),
                      earth_impact_feature_code=_optional_code(activity_id, simulation_feature_code, 4,
                                                               "featureCode"))
    return CmeEvent(id=activity_id,
                    name=start_time.strftime("CME %Y-%m-%d %H:%M UTC"),
                    event_date=start_time.date(),
                    source=DONKI_SOURCE,
                    start_time=start_time,
                    earth_impact=classify_earth_impact(simulation, any_simulation),
                    **values)


def fetch_cmes(start_date: date, end_date: date) -> list[CmeEvent]:
    if end_date < start_date or (end_date - start_date).days > MAX_RANGE_DAYS:
        raise ValueError(f"The date range must be between 0 and {MAX_RANGE_DAYS} days.")

    data = _get_json("CME", {"startDate": start_date.strftime("%Y-%m-%d"),
                             "endDate": end_date.strftime("%Y-%m-%d"),
                             "catalog": "ALL",
                             "version": "Latest"})
    if not isinstance(data, list):
        raise NasaDataError("DONKI returned a response that is not a list.")
    return [_parse_cme(item) for item in data]
