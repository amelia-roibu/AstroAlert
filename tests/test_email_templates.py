# textul complet al fiecarui email, valorile lipsa si precizarile astronomice
import re
from datetime import date, datetime, time
from pathlib import Path

import pytest

from app.mail import templates
from app.mail.sender import InvalidEmailError
from app.schemas.cme import CmeEvent
from app.schemas.eclipse import EclipseEvent
from app.schemas.meteor_shower import MeteorShowerEvent
from app.schemas.neo import NeoEvent
from app.schemas.solar_flare import SolarFlareEvent
from app.services import nasa_donki
from app.services.nasa_eclipses import parse_nasa_eclipses

TO = "ana@example.com"
# o adresa oarecare: linkul real, cu token semnat, este in #32
URL = "https://astroalert.example/placeholder?x=1&y=2"
FOOTER = f"""
You receive this email because it matches one of your AstroAlert subscriptions.
Unsubscribe: {URL}
"""

NEO = NeoEvent(id="1", external_id="1:1", name="(2026 XC1)", event_date=date(2026, 12, 5), source="NASA JPL CAD",
               close_approach_date=date(2026, 12, 5), is_potentially_hazardous=True, estimated_diameter_km=0.02345,
               miss_distance_km=1_234_567.8, relative_velocity_km_h=45_678.9, orbiting_body="Earth")
FLARE = SolarFlareEvent(id="f", name="X8.7 solar flare (AR 13664)", event_date=date(2024, 5, 14), source="NASA DONKI",
                        class_type="X8.7", class_letter="X", class_magnitude=8.7,
                        begin_time=datetime(2024, 5, 14, 16, 46), peak_time=datetime(2024, 5, 14, 16, 51),
                        end_time=datetime(2024, 5, 14, 17, 2), active_region=13664)
CME = CmeEvent(id="c", name="CME", event_date=date(2026, 12, 5), source="NASA DONKI",
               start_time=datetime(2026, 12, 5, 3, 24), speed_km_s=812.0, half_angle_deg=32.5, cme_type="C",
               earth_impact="impact", earth_arrival_time=datetime(2026, 12, 8, 1, 30))
SOLAR = EclipseEvent(id="s", name="Total Solar Eclipse", event_date=date(2026, 8, 12), source="NASA Eclipse Web Site",
                     eclipse_type="solar", eclipse_subtype="total", greatest_eclipse_td=time(17, 47, 5),
                     magnitude=1.039, saros_number=126, duration="02m18s",
                     visibility_regions="n N. America, w Africa, Europe")
LUNAR = EclipseEvent(id="l", name="Total Lunar Eclipse", event_date=date(2011, 6, 15), source="NASA Eclipse Web Site",
                     eclipse_type="lunar", eclipse_subtype="total", greatest_eclipse_td=time(20, 13, 43),
                     magnitude=1.7, saros_number=130, duration="03h39m 01h40m",
                     visibility_regions="S.America, Europe, Africa, Asia, Aus.")
SHOWER = MeteorShowerEvent(id="m", name="Geminids 2026", event_date=date(2026, 12, 14),
                           source="IMO Meteor Shower Calendar", shower_code="GEM", iau_number=4,
                           peak_at=datetime(2026, 12, 14, 14, 5), peak_solar_longitude_deg=262.2,
                           activity_start=date(2026, 12, 4), activity_end=date(2026, 12, 20), zhr=150,
                           radiant_ra_deg=112.0, radiant_dec_deg=33.0, velocity_km_s=35.0, dataset_edition="2026")

DONKI_NOTE = """NASA DONKI is a research database. Official space weather forecasts come from the
NOAA Space Weather Prediction Center: https://www.swpc.noaa.gov
"""
ECLIPSE_NOTE = """The time is in Terrestrial Dynamical Time (TD), not UTC. TD is currently a little more
than one minute ahead of UTC. The date is also the TD date.
"""

EXPECTED = {
    "neo_alert": (NEO, "Asteroid close approach: (2026 XC1) on 2026-12-05", """\
A new asteroid close approach matches your subscription.

Asteroid: (2026 XC1)
Close approach date: 2026-12-05
Approaching: Earth
Miss distance: 1,234,568 km
Relative velocity: 45,679 km/h
Estimated diameter, upper limit: 0.0234 km
Potentially hazardous: Yes
Source: NASA JPL CAD

The diameter is the upper limit of NASA's estimated range, not a measured size.
"Potentially hazardous" is a NASA classification, not a prediction of an impact.
"""),
    "solar_flare_alert": (FLARE, "Solar flare: class X8.7 on 2024-05-14", """\
A new solar flare matches your subscription.

Class: X8.7
Start: 2024-05-14 16:46 UTC
Peak: 2024-05-14 16:51 UTC
End: 2024-05-14 17:02 UTC
Active region: AR 13664
Source: NASA DONKI

""" + DONKI_NOTE),
    "cme_alert": (CME, "Coronal mass ejection on 2026-12-05 03:24 UTC", """\
A new coronal mass ejection (CME) matches your subscription.

Start: 2026-12-05 03:24 UTC
Speed: 812 km/s
Half angle: 32.5 degrees
Type (SCORE): C
Effect at Earth: Impact predicted
Estimated arrival at Earth: 2026-12-08 01:30 UTC
Source: NASA DONKI

Any predicted effect or arrival time is a WSA-ENLIL model estimate, not an official forecast.
It can change when NASA revises its analysis.

""" + DONKI_NOTE),
    "solar_eclipse_reminder": (SOLAR, "Reminder: total solar eclipse on 2026-08-12", """\
An upcoming solar eclipse matches your subscription.

Type: total solar eclipse
Date: 2026-08-12
Greatest eclipse: 17:47:05 TD
Eclipse magnitude: 1.039
Central duration: 02m18s
Saros series: 126
Visible from: n N. America, w Africa, Europe
Source: NASA Eclipse Web Site

""" + ECLIPSE_NOTE),
    "lunar_eclipse_reminder": (LUNAR, "Reminder: total lunar eclipse on 2011-06-15", """\
An upcoming lunar eclipse matches your subscription.

Type: total lunar eclipse
Date: 2011-06-15
Greatest eclipse: 20:13:43 TD
Umbral magnitude: 1.7
Umbral phase duration: 03h39m
Totality duration: 01h40m
Saros series: 130
Visible from: S.America, Europe, Africa, Asia, Aus.
Source: NASA Eclipse Web Site

""" + ECLIPSE_NOTE),
    "meteor_shower_reminder": (SHOWER, "Reminder: Geminids 2026 meteor shower, maximum on 2026-12-14", """\
An upcoming meteor shower matches your subscription.

Meteor shower: Geminids 2026
Nominal predicted maximum: 2026-12-14 14:05 UTC
Active: 2026-12-04 to 2026-12-20
Typical zenithal hourly rate (ZHR): 150 meteors per hour
Radiant: right ascension 112 degrees, declination +33 degrees
Speed: 35 km/s
Source: IMO Meteor Shower Calendar

The nominal predicted maximum is calculated from the solar longitude published by the IMO.
The real maximum can be earlier or later.

The ZHR assumes a dark sky with the radiant overhead. The number you see is usually lower.
""")}


def render(name: str, event, url=URL):
    return getattr(templates, name)(TO, event, url)


def facts(name: str, event) -> dict[str, str]:
    # randurile "Nume: valoare" dinaintea notelor
    return dict(line.split(": ", 1) for line in render(name, event).text.split("\n\n")[1].splitlines())


@pytest.mark.parametrize("name", EXPECTED)
def test_complete_email(name):
    event, subject, text = EXPECTED[name]
    email = render(name, event)
    assert (email.recipient, email.subject) == (TO, subject)
    assert email.text == text + FOOTER


# campurile care pot lipsi si linia pe care o schimba fiecare
@pytest.mark.parametrize("name, field, line", [
    ("neo_alert", "is_potentially_hazardous", "Potentially hazardous"),
    ("neo_alert", "estimated_diameter_km", "Estimated diameter, upper limit"),
    ("neo_alert", "miss_distance_km", "Miss distance"),
    ("neo_alert", "relative_velocity_km_h", "Relative velocity"),
    ("solar_flare_alert", "end_time", "End"),
    ("solar_flare_alert", "active_region", "Active region"),
    ("cme_alert", "speed_km_s", "Speed"),
    ("cme_alert", "half_angle_deg", "Half angle"),
    ("cme_alert", "cme_type", "Type (SCORE)"),
    ("cme_alert", "earth_arrival_time", "Estimated arrival at Earth"),
    ("solar_eclipse_reminder", "greatest_eclipse_td", "Greatest eclipse"),
    ("solar_eclipse_reminder", "magnitude", "Eclipse magnitude"),
    ("solar_eclipse_reminder", "saros_number", "Saros series"),
    ("solar_eclipse_reminder", "visibility_regions", "Visible from"),
    ("lunar_eclipse_reminder", "greatest_eclipse_td", "Greatest eclipse"),
    ("lunar_eclipse_reminder", "magnitude", "Umbral magnitude"),
    ("lunar_eclipse_reminder", "saros_number", "Saros series"),
    ("lunar_eclipse_reminder", "visibility_regions", "Visible from"),
])
def test_missing_value_is_unknown(name, field, line):
    event = EXPECTED[name][0]
    missing = facts(name, event.model_copy(update={field: None}))
    # doar linia lui se schimba, fara unitate langa Unknown
    assert missing == {**facts(name, event), line: "Unknown"}


@pytest.mark.parametrize("name", EXPECTED)
def test_none_is_never_shown(name):
    event = EXPECTED[name][0]
    optional = {field: None for field, info in type(event).model_fields.items() if not info.is_required()}
    email = render(name, event.model_copy(update=optional))
    assert not re.search(r"\bNone\b", email.subject + email.text)


def test_zero_is_a_value_not_a_missing_one():
    assert facts("cme_alert", CME.model_copy(update={"speed_km_s": 0.0}))["Speed"] == "0 km/s"
    assert facts("lunar_eclipse_reminder", LUNAR.model_copy(update={"magnitude": 0.0}))["Umbral magnitude"] == "0.0"
    assert facts("neo_alert", NEO.model_copy(update={"is_potentially_hazardous": False}))[
        "Potentially hazardous"] == "No"


# --- impactul CME ---

@pytest.mark.parametrize("state, effect, arrival_shown", [
    ("not_modeled", "Not modeled. This does not mean that an impact is ruled out.", True),
    ("incomplete", "No complete model result. This does not mean that an impact is ruled out.", True),
    ("none_or_little", "Little or no impact predicted", False),
    ("minor_impact", "Minor impact predicted", True),
    ("glancing_blow", "Glancing blow predicted", True),
    ("impact", "Impact predicted", True),
    ("something_new", "Unknown", True)])
def test_cme_effect_at_earth(state, effect, arrival_shown):
    shown = facts("cme_alert", CME.model_copy(update={"earth_impact": state, "earth_arrival_time": None}))
    assert shown["Effect at Earth"] == effect
    # fara impact prezis, "Unknown" ar sugera ca se asteapta o sosire
    assert shown.get("Estimated arrival at Earth") == ("Unknown" if arrival_shown else None)


def test_every_state_of_the_import_has_a_text():
    # starile sunt cele documentate in README, sectiunea 2
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    table = readme.split("| `earth_impact` | Când |")[1].split("\n\n")[0]
    documented = set(re.findall(r"^\s*\| `(\w+)` \|", table, re.M))
    assert documented == set(templates._EARTH_IMPACT)
    assert nasa_donki.EARTH_IMPACT_NONE in documented


# --- eclipsele, cu randuri reale din cataloagele NASA salvate ---

def catalog(kind: str, page: str) -> list[EclipseEvent]:
    html = (Path(__file__).parent / "fixtures" / "eclipses" / page).read_text(encoding="utf-8")
    return [EclipseEvent(**item) for item in parse_nasa_eclipses(html, kind)]


@pytest.mark.parametrize("kind, page, subtype, durations", [
    ("solar", "SEdecade2021.html", "total", {"Central duration"}),
    ("solar", "SEdecade2021.html", "annular", {"Central duration"}),
    ("solar", "SEdecade2021.html", "hybrid", {"Central duration"}),
    # fara faza centrala sau umbrala nu exista durata, deci nici "Unknown"
    ("solar", "SEdecade2021.html", "partial", set()),
    ("lunar", "LEdecade2011.html", "total", {"Umbral phase duration", "Totality duration"}),
    ("lunar", "LEdecade2011.html", "partial", {"Umbral phase duration"}),
    ("lunar", "LEdecade2011.html", "penumbral", set())])
def test_catalog_eclipse_durations(kind, page, subtype, durations):
    events = [event for event in catalog(kind, page) if event.eclipse_subtype == subtype]
    assert events
    for event in events:
        shown = facts(f"{kind}_eclipse_reminder", event)
        assert {line for line in shown if "duration" in line} == durations
        assert all(re.fullmatch(r"\d\d[hm]\d\d[ms]", shown[line]) for line in durations), shown
        assert "Unknown" not in shown.values()


def test_solar_eclipse_without_a_central_line_explains_the_missing_duration():
    # singurele eclipse totale sau inelare fara durata din paginile salvate: NASA are "-" la toate trei
    events = [event for page in ("SEdecade2011.html", "SEdecade2021.html", "SEdecade2031.html", "SEdecade2041.html")
              for event in catalog("solar", page) if event.duration is None and event.eclipse_subtype != "partial"]
    assert [event.event_date.isoformat() for event in events] == ["2014-04-29", "2043-04-09", "2043-10-03"]
    for event in events:
        shown = facts("solar_eclipse_reminder", event)
        assert shown.pop("Central duration") == "Unknown (NASA lists no central duration)"
        assert "Unknown" not in shown.values()


def test_missing_lunar_durations_are_unknown():
    shown = facts("lunar_eclipse_reminder", LUNAR.model_copy(update={"duration": None}))
    assert shown["Umbral phase duration"] == shown["Totality duration"] == "Unknown"
    shown = facts("lunar_eclipse_reminder", LUNAR.model_copy(update={"duration": "03h39m"}))
    assert (shown["Umbral phase duration"], shown["Totality duration"]) == ("03h39m", "Unknown")


def test_eclipse_template_refuses_the_other_type():
    with pytest.raises(ValueError, match="not a solar"):
        render("solar_eclipse_reminder", LUNAR)
    with pytest.raises(ValueError, match="not a lunar"):
        render("lunar_eclipse_reminder", SOLAR)


# --- linkul de dezabonare ---

@pytest.mark.parametrize("name", EXPECTED)
def test_unsubscribe_url_is_required(name):
    with pytest.raises(TypeError, match="unsubscribe_url"):
        getattr(templates, name)(TO, EXPECTED[name][0])


@pytest.mark.parametrize("name", EXPECTED)
@pytest.mark.parametrize("url", [None, "", "/unsubscribe", "ftp://example.com/x", "javascript:alert(1)", "https://",
                                 "https://example.com/a b", "https://example.com/a\nBcc: x", "http://[broken"])
def test_unusable_unsubscribe_url_is_refused(name, url):
    with pytest.raises(InvalidEmailError) as error:
        render(name, EXPECTED[name][0], url)
    assert not url or url not in str(error.value)


@pytest.mark.parametrize("name, field", [("neo_alert", "name"), ("solar_flare_alert", "class_type"),
                                         ("solar_eclipse_reminder", "eclipse_subtype"),
                                         ("meteor_shower_reminder", "name")])
def test_line_break_from_a_source_cannot_reach_the_subject(name, field):
    event = EXPECTED[name][0].model_copy(update={field: "x\r\nBcc: victim@example.com"})
    with pytest.raises(InvalidEmailError):
        render(name, event)
