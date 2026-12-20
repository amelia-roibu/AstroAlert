from datetime import date, datetime, timedelta

import pytest

from app.services.meteor_dataset import DatasetError, MeteorShower
from app.services.meteor_showers import (
    find_peak,
    generate_occurrences,
    shower_occurrence,
    solar_longitude_j2000,
)


def make(**changes):
    values = {
        "code": "TST", "iau_number": 1, "name": "Test",
        "activity_start": "12-28", "activity_end": "01-12", "reference_max": "01-03",
        "solar_longitude": "283.15", "radiant_ra_deg": 230, "radiant_dec_deg": 49,
        "velocity_km_s": 41, "zhr": 80,
    }
    return MeteorShower(**{**values, **changes})


def test_solar_longitude_in_range_and_monotonic():
    start = datetime(2026, 3, 1)
    values = [solar_longitude_j2000(start + timedelta(days=d)) for d in range(0, 10)]
    assert all(0 <= v < 360 for v in values)
    assert values == sorted(values)
    assert 0.9 < values[1] - values[0] < 1.1


def test_equinox_longitude_near_zero():
    # ecuinoctiul din 2026 in cadrul J2000: ~0.36 grade sub 360 (precesiune)
    value = solar_longitude_j2000(datetime(2026, 3, 20, 14, 46))
    assert abs((360 - value) - 0.363) < 0.05


def test_find_peak_wraps_around_zero():
    # longitudinea 0 se atinge in jurul echinoctiului de martie
    peak = find_peak("0", 2026, (3, 20))
    assert datetime(2026, 3, 19) < peak < datetime(2026, 3, 21)
    assert min(solar_longitude_j2000(peak), 360 - solar_longitude_j2000(peak)) < 0.001
    just_before = find_peak("359.5", 2026, (3, 20))
    just_after = find_peak("0.5", 2026, (3, 20))
    assert just_before < peak < just_after


def test_find_peak_rounded_to_minute_and_deterministic():
    first = find_peak("140.0", 2026, (8, 13))
    assert first.second == 0 and first.microsecond == 0
    assert first.tzinfo is None
    assert first == find_peak("140.0", 2026, (8, 13))
    assert abs(solar_longitude_j2000(first) - 140.0) < 0.001


def test_cross_year_anchoring():
    occ = shower_occurrence(make(), 2026)
    assert occ.year == 2026
    assert occ.peak_at.date().month == 1
    assert occ.activity_start == date(2025, 12, 28)
    assert occ.activity_end == date(2026, 1, 12)


def test_same_year_anchoring_and_fields():
    shower = make(
        code="PER", iau_number=7, name="Perseids", activity_start="07-17",
        activity_end="08-24", reference_max="08-13", solar_longitude="140.0", zhr=100,
    )
    occ = shower_occurrence(shower, 2026)
    assert (occ.code, occ.iau_number, occ.name, occ.zhr) == ("PER", 7, "Perseids", 100)
    assert occ.solar_longitude == "140.0"
    assert occ.activity_start == date(2026, 7, 17)
    assert occ.activity_end == date(2026, 8, 24)
    assert occ.activity_start <= occ.peak_at.date() <= occ.activity_end


def test_peak_on_boundary_day_keeps_that_day():
    # maximul cade chiar in ziua de inceput a activitatii
    peak_day = find_peak("140.0", 2026, (8, 13)).date()
    shower = make(
        activity_start=f"{peak_day.month:02d}-{peak_day.day:02d}",
        activity_end="08-24", reference_max="08-13", solar_longitude="140.0",
    )
    assert shower_occurrence(shower, 2026).activity_start == peak_day


def test_generate_occurrences_sorted_and_counted():
    showers = [make(), make(code="PER", iau_number=7, activity_start="07-17",
                            activity_end="08-24", reference_max="08-13", solar_longitude="140.0")]
    occurrences = generate_occurrences(showers, 2024, 2026)
    assert len(occurrences) == 6
    peaks = [o.peak_at for o in occurrences]
    assert peaks == sorted(peaks)


def test_inconsistent_longitude_raises_dataset_error():
    # longitudinea 140 nu se atinge in ianuarie
    with pytest.raises(DatasetError, match="TST"):
        shower_occurrence(make(solar_longitude="140.0"), 2026)
