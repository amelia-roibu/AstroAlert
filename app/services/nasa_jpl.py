# client pentru NASA JPL: apropierile de Pamant (CAD) si clasificarea asteroizilor (SBDB)
# nu cere cheie API; JPL cere sa nu primeasca cereri simultane, deci ele se fac pe rand
import logging
import math
import re
from datetime import date, datetime

import httpx

from app.schemas.neo import NeoEvent
from app.services.nasa_errors import NasaDataError, NasaResponseError, NasaUnavailableError

logger = logging.getLogger(__name__)

JPL_NEO_SOURCE = "NASA JPL CAD"
CAD_URL = "https://ssd-api.jpl.nasa.gov/cad.api"
SBDB_URL = "https://ssd-api.jpl.nasa.gov/sbdb_query.api"

# limita folosita si in definitia asteroizilor potential periculosi (7,5 milioane km)
MAX_DISTANCE_AU = "0.05"
KM_PER_AU = 149_597_870.7
# limita superioara a diametrului presupune o suprafata intunecata (albedo 0,05), ca NASA NeoWs
DARK_ALBEDO = 0.05


def _get_rows(url: str, params: dict) -> list[dict]:
    # ambele servicii raspund cu {"count", "fields", "data"}
    try:
        with httpx.Client(timeout=httpx.Timeout(60.0, connect=10.0),
                          headers={"User-Agent": "AstroAlert"}) as client:
            response = client.get(url, params=params)
    except httpx.RequestError as error:
        raise NasaUnavailableError("The NASA JPL service could not be reached.") from error

    if response.status_code != 200:
        raise NasaResponseError(f"NASA JPL responded with HTTP status {response.status_code}.",
                                status_code=response.status_code)
    try:
        body = response.json()
        count = int(body["count"])
        # fara rezultate, CAD trimite doar count = 0
        rows = [dict(zip(body["fields"], row, strict=True)) for row in body["data"]] if count else []
    except (KeyError, TypeError, ValueError) as error:
        raise NasaDataError("NASA JPL returned an unexpected data format.") from error

    if len(rows) != count:
        raise NasaDataError("NASA JPL returned an incomplete list.")
    return rows


def _positive(value) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("not a positive number")
    return number


def stable_designation(designation: str, full_name: str) -> str:
    # la numerotare, "2026 YP" devine "900001 (2026 YP)" si se schimba si id-ul JPL (spkid);
    # desemnarea din paranteza ramane aceeasi, deci ea identifica apropierea
    match = re.search(r"\(([^()]+)\)$", full_name)
    return match.group(1).strip() if match else designation


def max_diameter_km(absolute_magnitude: float) -> float:
    return 1329 / math.sqrt(DARK_ALBEDO) * 10 ** (-absolute_magnitude / 5)


def _to_event(row: dict, asteroid: dict) -> NeoEvent:
    name = row["fullname"].strip()
    # ora este TDB, cu aproximativ 69 s inaintea UTC; se salveaza doar data
    approach = datetime.strptime(row["cd"], "%Y-%b-%d %H:%M")
    magnitude = float(row["h"])
    if not name or not math.isfinite(magnitude):
        raise ValueError("invalid name or magnitude")

    return NeoEvent(id=str(asteroid["spkid"]),
                    external_id=f"{stable_designation(row['des'], name)}:{approach:%Y-%m-%dT%H:%M}",
                    name=name,
                    event_date=approach.date(),
                    source=JPL_NEO_SOURCE,
                    close_approach_date=approach.date(),
                    is_potentially_hazardous=asteroid["pha"] == "Y",
                    estimated_diameter_km=max_diameter_km(magnitude),
                    miss_distance_km=_positive(row["dist"]) * KM_PER_AU,
                    relative_velocity_km_h=_positive(row["v_rel"]) * 3600,
                    orbiting_body="Earth")


def fetch_close_approaches(start: date, end: date) -> list[NeoEvent]:
    # apropierile de Pamant sub 0,05 au din [start, end], ambele zile incluse
    approaches = _get_rows(CAD_URL, {"date-min": start.isoformat(),
                                     "date-max": f"{end.isoformat()}T23:59:59",
                                     "dist-max": MAX_DISTANCE_AU,
                                     "body": "Earth",
                                     "fullname": "true"})
    if not approaches:
        return []

    asteroids = _get_rows(SBDB_URL, {"fields": "spkid,pdes,pha", "sb-group": "neo"})
    try:
        by_designation = {asteroid["pdes"]: asteroid for asteroid in asteroids}
        events = []
        for row in approaches:
            asteroid = by_designation.get(row["des"])
            # nu inventam clasificarea sau marimea; urmatorul import incearca din nou
            if asteroid is None or asteroid["pha"] not in ("Y", "N") or row["h"] is None:
                logger.warning("JPL approach skipped, incomplete asteroid data: %s", row["des"])
                continue
            events.append(_to_event(row, asteroid))
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise NasaDataError("NASA JPL returned an unexpected data format.") from error

    if not events:
        raise NasaDataError("NASA JPL returned no approach with complete asteroid data.")
    return events
