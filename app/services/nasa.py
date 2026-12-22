# aici avem external API integration si data transformation
# adica se ocupa de comunicarea cu NASA si transformarea raspunsului

from datetime import date

import httpx

from app.core.config import NASA_API_URL
from app.schemas.neo import NeoEvent
from app.services.nasa_errors import (NasaConfigurationError, NasaDataError, NasaResponseError, NasaUnavailableError,)

# perioada acoperita de datele de apropiere ale NASA (JPL); in afara ei
# NeoWs raspunde cu o lista goala
NEOWS_FIRST_DATE = date(1900, 1, 1)
NEOWS_LAST_DATE = date(2200, 12, 31)

def normalize_neo_feed(nasa_data: dict) -> list[NeoEvent]:
    normalized_events = []
    near_earth_objects = nasa_data.get("near_earth_objects", {})
    for approach_date, asteroids in near_earth_objects.items():
        for asteroid in asteroids:
            close_approaches = asteroid.get("close_approach_data", [])
            matching_approaches = [item for item in close_approaches if item.get("close_approach_date") == approach_date]

            diameter = asteroid["estimated_diameter"]["kilometers"]

            for approach in matching_approaches:
                miss_distance = approach["miss_distance"]
                velocity = approach["relative_velocity"]
                epoch = approach["epoch_date_close_approach"]

                event = NeoEvent(id=str(asteroid["id"]),
                                    external_id=f'{asteroid["id"]}:{epoch}',
                                    name=asteroid["name"],
                                    event_date=date.fromisoformat(approach_date),
                                    source="NASA NeoWs",
                                    close_approach_date=date.fromisoformat(approach_date),
                                    is_potentially_hazardous=asteroid["is_potentially_hazardous_asteroid"],
                                    estimated_diameter_km=float(diameter["estimated_diameter_max"]),
                                    miss_distance_km=float(miss_distance["kilometers"]),
                                    relative_velocity_km_h=float(velocity["kilometers_per_hour"]),
                                    orbiting_body=approach["orbiting_body"],)

                normalized_events.append(event)

    return normalized_events

def fetch_neo_feed(start_date: date, api_key: str | None) -> list[NeoEvent]:
    # descarca apropierile din start_date si din cele 7 zile urmatoare
    # (8 zile in total: NeoWs foloseste implicit end_date = start_date + 7)
    # si le transforma in evenimente NeoEvent
    # la eroare arunca NasaError (vezi nasa_errors.py), nu HTTPException
    if not api_key:
        raise NasaConfigurationError("NASA API key is not configured")

    params = {"start_date": start_date.isoformat(),
              "api_key": api_key}

    try:
        # httpx.Client deschide un client HTTP sincron, cu timeout de 15 secunde
        with httpx.Client(timeout=15.0) as client:
            # trimite cererea catre NASA si asteapta raspunsul
            response = client.get(NASA_API_URL, params=params)
            # fara raise_for_status(): exceptia lui contine URL-ul complet, deci si
            # cheia API, care ar ajunge in loguri prin traceback
            if not response.is_success:
                raise NasaResponseError(f"NASA API returned HTTP status {response.status_code}",
                                        status_code=response.status_code)
            nasa_data = response.json()

    # daca n-am reusit sa comunicam cu NASA, de ex din cauza unei probleme de retea
    except httpx.RequestError as error:
        raise NasaUnavailableError("NASA API is currently unavailable") from error

    except ValueError as error:
        raise NasaDataError("NASA API returned invalid JSON") from error

    try:
        return normalize_neo_feed(nasa_data)

    except (KeyError, TypeError, ValueError) as error:
        raise NasaDataError("NASA API returned an unexpected data format") from error
