from datetime import date, time, datetime, timedelta
import logging
import re

import httpx
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.schemas.eclipse import EclipseEvent
from app.services.nasa_errors import NasaDataError, NasaResponseError, NasaUnavailableError
from app.services.persistence import (persist_eclipse_events, is_eclipse_catalog_synced, mark_eclipse_catalog_synced,)

logger = logging.getLogger(__name__)

# numele oficial al site-ului eclipse.gsfc.nasa.gov; face parte din cheia unica
# (source, external_id), deci schimbarea lui cere o migrare de date
ECLIPSE_SOURCE = "NASA Eclipse Web Site"

# cataloagele decenale NASA; cheia 2020 este pagina 2011-2020
NASA_CATALOGS = {
    "solar": {
        2020: "https://eclipse.gsfc.nasa.gov/SEdecade/SEdecade2011.html",
        2021: "https://eclipse.gsfc.nasa.gov/SEdecade/SEdecade2021.html",
        2031: "https://eclipse.gsfc.nasa.gov/SEdecade/SEdecade2031.html",
        2041: "https://eclipse.gsfc.nasa.gov/SEdecade/SEdecade2041.html",
    },
    "lunar": {
        2020: "https://eclipse.gsfc.nasa.gov/LEdecade/LEdecade2011.html",
        2021: "https://eclipse.gsfc.nasa.gov/LEdecade/LEdecade2021.html",
        2031: "https://eclipse.gsfc.nasa.gov/LEdecade/LEdecade2031.html",
        2041: "https://eclipse.gsfc.nasa.gov/LEdecade/LEdecade2041.html",
    }
}

MONTHS = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "May": 5,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Oct": 10,
    "Nov": 11,
    "Dec": 12
}

def parse_nasa_eclipses(html: str, eclipse_type: str) -> list[dict]:
    if eclipse_type not in ("solar", "lunar"):
        raise ValueError("Eclipse type must be solar or lunar")

    soup = BeautifulSoup(html, "html.parser")
    tables = soup.find_all("table")

    if not tables:
        raise ValueError("NASA catalog contains no tables")

    rows = tables[0].find_all("tr")

    normalized = []

    for row in rows:
        cells = row.find_all("td")
        if len(cells) != 7:
            continue

        values = [cell.get_text(" ", strip=True) for cell in cells]
        date_text, time_text, subtype, saros, magnitude, duration, visibility = values

        if not re.fullmatch(r"\d{4} [A-Z][a-z]{2} \d{2}", date_text):
            continue

        date_parts = date_text.split()

        if len(date_parts) != 3:
            raise ValueError(f"Invalid NASA date: {date_text}")

        year = int(date_parts[0])
        month = MONTHS[date_parts[1]]
        day = int(date_parts[2])

        event_date = date(year, month, day)

        hour, minute, second = map(int, time_text.split(":"))
        if second == 60:
            greatest_eclipse_td = (datetime.combine(event_date, time(hour, minute)) + timedelta(minutes=1)).time()
        else:
            greatest_eclipse_td = time(hour, minute, second)

        normalized.append({"id": f"NASA-{eclipse_type.upper()}-{event_date.isoformat()}",
                            "name": f"{subtype} {eclipse_type.capitalize()} Eclipse of {date_text}",
                            "event_date": event_date,
                            "source": ECLIPSE_SOURCE,
                            "eclipse_type": eclipse_type,
                            "eclipse_subtype": subtype.lower(),
                            "greatest_eclipse_td": greatest_eclipse_td,
                            "magnitude": float(magnitude),
                            "saros_number": int(saros),
                            "duration": duration if duration != "-" else None,
                            "visibility_regions": visibility})

    return normalized


def get_catalog_decade(year: int) -> int:
    if year == 2020:
        return 2020
    else:
        return ((year - 1) // 10) * 10 + 1


def get_catalog_url(eclipse_type: str, year: int) -> str:
    decade_start = get_catalog_decade(year)
    return NASA_CATALOGS[eclipse_type][decade_start]


def fetch_eclipse_catalog(eclipse_type: str, year: int) -> list[EclipseEvent]:
    # descarca si parseaza catalogul decenal care contine anul cerut
    # la eroare arunca NasaError (vezi nasa_errors.py), nu HTTPException
    url = get_catalog_url(eclipse_type, year)

    try:
        with httpx.Client(timeout=20.0) as client:
            response = client.get(url)
            response.raise_for_status()

    except httpx.HTTPStatusError as error:
        raise NasaResponseError("NASA catalog returned an error",
                                status_code=error.response.status_code) from error

    except httpx.RequestError as error:
        raise NasaUnavailableError("NASA catalog is currently unavailable") from error

    try:
        return [EclipseEvent(**event) for event in parse_nasa_eclipses(response.text, eclipse_type)]

    except (KeyError, TypeError, ValueError) as error:
        logger.exception("Could not normalize NASA eclipse catalog")
        raise NasaDataError("NASA catalog returned invalid eclipse data") from error


def synchronize_eclipse_catalog(db: Session, eclipse_type: str, year: int) -> None:
    # descarca si salveaza catalogul decenal al anului cerut,
    # doar daca nu a fost deja sincronizat
    decade = get_catalog_decade(year)

    if is_eclipse_catalog_synced(db, eclipse_type, decade):
        return

    events = fetch_eclipse_catalog(eclipse_type, year)

    persist_eclipse_events(db, events)

    mark_eclipse_catalog_synced(db, eclipse_type, decade)
