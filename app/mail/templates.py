# textul emailurilor, in engleza: cate o functie pura pentru fiecare tip de eveniment
# doar text simplu; valorile lipsa apar ca "Unknown"

from datetime import date, datetime
from urllib.parse import urlsplit

from app.mail.sender import InvalidEmailError, OutgoingEmail
from app.schemas.cme import CmeEvent
from app.schemas.eclipse import EclipseEvent
from app.schemas.meteor_shower import MeteorShowerEvent
from app.schemas.neo import NeoEvent
from app.schemas.solar_flare import SolarFlareEvent

UNKNOWN = "Unknown"

# starile din classify_earth_impact (app/services/nasa_donki.py)
_EARTH_IMPACT = {"not_modeled": "Not modeled. This does not mean that an impact is ruled out.",
                 "incomplete": "No complete model result. This does not mean that an impact is ruled out.",
                 "none_or_little": "Little or no impact predicted",
                 "minor_impact": "Minor impact predicted",
                 "glancing_blow": "Glancing blow predicted",
                 "impact": "Impact predicted"}

_DONKI_NOTE = ("NASA DONKI is a research database. Official space weather forecasts come from the\n"
               "NOAA Space Weather Prediction Center: https://www.swpc.noaa.gov")


def _value(value: object, unit: str = "") -> str:
    return UNKNOWN if value is None or value == "" else f"{value}{unit}"


def _number(value: float | None, unit: str, digits: str = ",.0f") -> str:
    return UNKNOWN if value is None else f"{value:{digits}}{unit}"


def _utc(moment: datetime | None) -> str:
    return UNKNOWN if moment is None else f"{moment:%Y-%m-%d %H:%M} UTC"


def _email(recipient: str, subject: str, intro: str, facts: list[tuple[str, str]], notes: list[str],
           source: str, unsubscribe_url: str) -> OutgoingEmail:
    check_unsubscribe_url(unsubscribe_url)
    lines = [f"{name}: {value}" for name, value in [*facts, ("Source", source)]]
    footer = ("You receive this email because it matches one of your AstroAlert subscriptions.\n"
              f"Unsubscribe: {unsubscribe_url}")
    text = "\n\n".join([intro, "\n".join(lines), *notes, footer]) + "\n"
    return OutgoingEmail(recipient=recipient, subject=subject, text=text)


def check_unsubscribe_url(url: str) -> None:
    # mesajul nu contine linkul: tokenul din el permite dezabonarea
    try:
        parts = urlsplit(url) if isinstance(url, str) and url.isprintable() and " " not in url else None
        # port ridica ValueError pentru o valoare imposibila
        valid = (parts is not None and parts.scheme in ("http", "https") and bool(parts.hostname)
                 and parts.port != 0)
    except ValueError:
        valid = False
    if not valid:
        raise InvalidEmailError("unsubscribe_url must be an absolute http(s) URL")


def neo_alert(recipient: str, event: NeoEvent, unsubscribe_url: str) -> OutgoingEmail:
    hazardous = {True: "Yes", False: "No"}.get(event.is_potentially_hazardous, UNKNOWN)
    return _email(recipient,
                  f"Asteroid close approach: {event.name} on {event.event_date.isoformat()}",
                  "A new asteroid close approach matches your subscription.",
                  [("Asteroid", event.name),
                   ("Close approach date", event.close_approach_date.isoformat()),
                   ("Approaching", _value(event.orbiting_body)),
                   ("Miss distance", _number(event.miss_distance_km, " km")),
                   ("Relative velocity", _number(event.relative_velocity_km_h, " km/h")),
                   ("Estimated diameter, upper limit", _number(event.estimated_diameter_km, " km", ".3g")),
                   ("Potentially hazardous", hazardous)],
                  ["The diameter is the upper limit of NASA's estimated range, not a measured size.\n"
                   "\"Potentially hazardous\" is a NASA classification, not a prediction of an impact."],
                  event.source, unsubscribe_url)


def solar_flare_alert(recipient: str, event: SolarFlareEvent, unsubscribe_url: str) -> OutgoingEmail:
    return _email(recipient,
                  f"Solar flare: class {event.class_type} on {event.event_date.isoformat()}",
                  "A new solar flare matches your subscription.",
                  [("Class", event.class_type),
                   ("Start", _utc(event.begin_time)),
                   ("Peak", _utc(event.peak_time)),
                   ("End", _utc(event.end_time)),
                   ("Active region", UNKNOWN if event.active_region is None else f"AR {event.active_region}")],
                  [_DONKI_NOTE], event.source, unsubscribe_url)


def cme_alert(recipient: str, event: CmeEvent, unsubscribe_url: str) -> OutgoingEmail:
    facts = [("Start", _utc(event.start_time)),
             ("Speed", _number(event.speed_km_s, " km/s")),
             ("Half angle", _number(event.half_angle_deg, " degrees", "g")),
             ("Type (SCORE)", _value(event.cme_type)),
             ("Effect at Earth", _EARTH_IMPACT.get(event.earth_impact, UNKNOWN))]
    # fara impact prezis nu exista o ora de sosire care sa fie necunoscuta
    if event.earth_impact != "none_or_little":
        facts.append(("Estimated arrival at Earth", _utc(event.earth_arrival_time)))
    return _email(recipient,
                  f"Coronal mass ejection on {_utc(event.start_time)}",
                  "A new coronal mass ejection (CME) matches your subscription.",
                  facts,
                  ["Any predicted effect or arrival time is a WSA-ENLIL model estimate, not an official forecast.\n"
                   "It can change when NASA revises its analysis.",
                   _DONKI_NOTE], event.source, unsubscribe_url)


def _solar_duration(event: EclipseEvent) -> list[tuple[str, str]]:
    # o eclipsa partiala de Soare nu are faza centrala, deci nici durata; nu este o valoare lipsa
    if event.duration is None and event.eclipse_subtype == "partial":
        return []
    # cateva eclipse totale sau inelare nu sunt centrale, iar catalogul are "-" (de ex. 2043-04-09)
    return [("Central duration", event.duration or f"{UNKNOWN} (NASA lists no central duration)")]


def _lunar_duration(event: EclipseEvent) -> list[tuple[str, str]]:
    # catalogul da durata fazei umbrale, iar la eclipsele totale si durata totalitatii: "03h39m 01h40m"
    if event.duration is None and event.eclipse_subtype == "penumbral":
        return []
    umbral, _, totality = (event.duration or "").partition(" ")
    facts = [("Umbral phase duration", _value(umbral))]
    if event.eclipse_subtype == "total":
        facts.append(("Totality duration", _value(totality)))
    return facts


def _eclipse_reminder(recipient: str, event: EclipseEvent, unsubscribe_url: str, kind: str,
                      magnitude_name: str, duration: list[tuple[str, str]]) -> OutgoingEmail:
    if event.eclipse_type != kind:
        raise ValueError(f"The event is not a {kind} eclipse")
    time = UNKNOWN if event.greatest_eclipse_td is None else f"{event.greatest_eclipse_td:%H:%M:%S} TD"
    return _email(recipient,
                  f"Reminder: {event.eclipse_subtype} {kind} eclipse on {event.event_date.isoformat()}",
                  f"An upcoming {kind} eclipse matches your subscription.",
                  [("Type", f"{event.eclipse_subtype} {kind} eclipse"),
                   ("Date", event.event_date.isoformat()),
                   ("Greatest eclipse", time),
                   (magnitude_name, _value(event.magnitude)),
                   *duration,
                   ("Saros series", _value(event.saros_number)),
                   ("Visible from", _value(event.visibility_regions))],
                  ["The time is in Terrestrial Dynamical Time (TD), not UTC. TD is currently a little more\n"
                   "than one minute ahead of UTC. The date is also the TD date."],
                  event.source, unsubscribe_url)


def solar_eclipse_reminder(recipient: str, event: EclipseEvent, unsubscribe_url: str) -> OutgoingEmail:
    return _eclipse_reminder(recipient, event, unsubscribe_url, "solar", "Eclipse magnitude",
                             _solar_duration(event))


def lunar_eclipse_reminder(recipient: str, event: EclipseEvent, unsubscribe_url: str) -> OutgoingEmail:
    # magnitudinea umbrala este negativa la eclipsele penumbrale
    return _eclipse_reminder(recipient, event, unsubscribe_url, "lunar", "Umbral magnitude",
                             _lunar_duration(event))


def _period(start: date | None, end: date | None) -> str:
    return " to ".join(UNKNOWN if day is None else day.isoformat() for day in (start, end))


def meteor_shower_reminder(recipient: str, event: MeteorShowerEvent, unsubscribe_url: str) -> OutgoingEmail:
    return _email(recipient,
                  f"Reminder: {event.name} meteor shower, maximum on {event.event_date.isoformat()}",
                  "An upcoming meteor shower matches your subscription.",
                  [("Meteor shower", event.name),
                   ("Nominal predicted maximum", _utc(event.peak_at)),
                   ("Active", _period(event.activity_start, event.activity_end)),
                   ("Typical zenithal hourly rate (ZHR)", _number(event.zhr, " meteors per hour")),
                   ("Radiant", f"right ascension {_number(event.radiant_ra_deg, ' degrees', 'g')}, "
                               f"declination {_number(event.radiant_dec_deg, ' degrees', '+g')}"),
                   ("Speed", _number(event.velocity_km_s, " km/s", "g"))],
                  ["The nominal predicted maximum is calculated from the solar longitude published by the IMO.\n"
                   "The real maximum can be earlier or later.",
                   "The ZHR assumes a dark sky with the radiant overhead. The number you see is usually lower."],
                  event.source, unsubscribe_url)
