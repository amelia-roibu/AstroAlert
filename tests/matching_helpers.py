# evenimente si abonamente pentru testele de potrivire
from datetime import date, datetime, time

from app.models import Subscription
from app.schemas.cme import CmeEvent
from app.schemas.eclipse import EclipseEvent
from app.schemas.meteor_shower import MeteorShowerEvent
from app.schemas.neo import NeoEvent
from app.schemas.solar_flare import SolarFlareEvent
from app.services.flare_classes import parse_flare_class

DAY = date(2026, 12, 5)


def neo(number: int = 1, **values) -> NeoEvent:
    return NeoEvent(**{"id": f"100{number}", "external_id": f"100{number}:1", "name": f"Asteroid {number}",
                       "event_date": DAY, "source": "NASA JPL CAD", "close_approach_date": DAY,
                       "is_potentially_hazardous": False, "estimated_diameter_km": 0.5,
                       "miss_distance_km": 1_000_000.0, "relative_velocity_km_h": 30_000.0,
                       "orbiting_body": "Earth", **values})


def eclipse(number: int = 1, eclipse_type: str = "solar", **values) -> EclipseEvent:
    day = date(2026, 1, number)
    return EclipseEvent(**{"id": f"NASA-{eclipse_type.upper()}-{day}", "name": f"{eclipse_type} eclipse {number}",
                           "event_date": day, "source": "NASA Eclipse Web Site", "eclipse_type": eclipse_type,
                           "eclipse_subtype": "total", "magnitude": 1.0,
                           "visibility_regions": "e Asia, Australia, n Europe", **values})


def shower(number: int = 1, **values) -> MeteorShowerEvent:
    peak = datetime(2026, 12, number, 14)
    return MeteorShowerEvent(**{"id": f"IMO-S{number}-2026", "name": f"Shower {number} 2026",
                                "event_date": peak.date(), "source": "IMO Meteor Shower Calendar",
                                "shower_code": f"S{number:02}", "iau_number": number, "peak_at": peak,
                                "peak_solar_longitude_deg": 262.2, "activity_start": date(2026, 12, 1),
                                "activity_end": date(2026, 12, 31), "zhr": 100, "radiant_ra_deg": 112.0,
                                "radiant_dec_deg": 33.0, "velocity_km_s": 35.0, "dataset_edition": "2026", **values})


def flare(number: int = 1, class_type: str = "M1.5") -> SolarFlareEvent:
    letter, magnitude = parse_flare_class(class_type)
    begin = datetime(2026, 12, 5, number)
    return SolarFlareEvent(id=f"{begin.isoformat()}-FLR-001", name=f"{class_type} solar flare", event_date=begin.date(),
                           source="NASA DONKI", class_type=class_type, class_letter=letter,
                           class_magnitude=float(magnitude), begin_time=begin, peak_time=begin)


def cme(number: int = 1, speed_km_s: float | None = 800.0) -> CmeEvent:
    start = datetime(2026, 12, 5, number)
    return CmeEvent(id=f"{start.isoformat()}-CME-001", name=f"CME {number}", event_date=start.date(),
                    source="NASA DONKI", start_time=start, speed_km_s=speed_km_s, earth_impact="not_modeled")


# un eveniment pentru fiecare event_type din astronomical_events si abonamentul care il acopera
# toate campurile optionale au valori: un camp pierdut la citire trebuie sa se vada
ECLIPSE_FIELDS = {"greatest_eclipse_td": time(17, 47, 5), "saros_number": 126, "duration": "02m18s"}
FULL_FLARE = flare().model_copy(update={"end_time": datetime(2026, 12, 5, 2), "active_region": 13664})
FULL_CME = cme().model_copy(update={
    "half_angle_deg": 30.0, "cme_type": "C", "analysis_feature_code": "LE",
    "analysis_submission_time": datetime(2026, 12, 5, 6), "earth_impact": "impact",
    "earth_arrival_time": datetime(2026, 12, 8, 3), "earth_impact_model_completion_time": datetime(2026, 12, 5, 7),
    "earth_impact_simulation_id": 4242, "earth_impact_simulation_au": 2.0, "earth_impact_feature_code": "SH"})
EVENTS = {"NEO": (neo(), "NEO"),
          "SOLAR_ECLIPSE": (eclipse(**ECLIPSE_FIELDS), "ECLIPSE"),
          "LUNAR_ECLIPSE": (eclipse(eclipse_type="lunar", **ECLIPSE_FIELDS), "ECLIPSE"),
          "METEOR_SHOWER": (shower(), "METEOR_SHOWER"),
          "SOLAR_FLARE": (FULL_FLARE, "SOLAR_FLARE"),
          "CME": (FULL_CME, "CME")}


def subscription(event_type: str, **criteria) -> Subscription:
    # nesalvat; criteriile lipsa raman None, ca in tabela
    return Subscription(event_type=event_type, is_active=True, **criteria)
