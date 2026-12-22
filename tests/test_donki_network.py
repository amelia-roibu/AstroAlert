# test real catre DONKI; sarit implicit (marcat network)

from datetime import date

import pytest

from app.services.nasa_donki import fetch_cmes, fetch_solar_flares

EARTH_IMPACT_STATES = {"not_modeled", "incomplete", "none_or_little", "minor_impact", "impact",
                       "glancing_blow"}


@pytest.mark.network
def test_real_donki_returns_the_x8_7_flare_of_2024_05_14():
    events = fetch_solar_flares(date(2024, 5, 14), date(2024, 5, 14))

    assert any(event.class_type == "X8.7" for event in events)


@pytest.mark.network
def test_real_donki_returns_the_cme_of_2024_05_08():
    events = fetch_cmes(date(2024, 5, 8), date(2024, 5, 8))

    cme = next(event for event in events if event.id == "2024-05-08T12:24:00-CME-001")
    assert cme.earth_impact in EARTH_IMPACT_STATES
