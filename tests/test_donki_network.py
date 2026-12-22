# test real catre DONKI; sarit implicit (marcat network)

from datetime import date

import pytest

from app.services.nasa_donki import fetch_solar_flares


@pytest.mark.network
def test_real_donki_returns_the_x8_7_flare_of_2024_05_14():
    events = fetch_solar_flares(date(2024, 5, 14), date(2024, 5, 14))

    assert any(event.class_type == "X8.7" for event in events)
