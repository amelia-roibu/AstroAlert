"""Teste functionale pentru calculul ploilor de meteori, fata de valori de referinta IMO 2026."""
from datetime import date

import pytest

from app.core.years import FIRST_SUPPORTED_YEAR, LAST_SUPPORTED_YEAR
from app.services.meteor_dataset import load_meteor_showers
from app.services.meteor_showers import generate_occurrences, shower_occurrence

# IMO Meteor Shower Calendar 2026, Table 5 (datele maximului sunt valabile doar pentru 2026)
REFERENCE_2026 = {
    "QUA": date(2026, 1, 3),
    "LYR": date(2026, 4, 22),
    "ETA": date(2026, 5, 6),
    "SDA": date(2026, 7, 31),
    "PER": date(2026, 8, 13),
    "ORI": date(2026, 10, 21),
    "LEO": date(2026, 11, 17),
    "GEM": date(2026, 12, 14),
    "URS": date(2026, 12, 22),
}
YEARS = range(FIRST_SUPPORTED_YEAR, LAST_SUPPORTED_YEAR + 1)


@pytest.fixture(scope="module")
def showers():
    return {shower.code: shower for shower in load_meteor_showers()}


def test_dataset_has_exactly_the_nine_showers(showers):
    assert set(showers) == set(REFERENCE_2026)


@pytest.mark.parametrize("code", sorted(REFERENCE_2026))
def test_2026_peak_within_one_day_of_imo(showers, code):
    peak = shower_occurrence(showers[code], 2026).peak_at
    assert abs((peak.date() - REFERENCE_2026[code]).days) <= 1


@pytest.mark.parametrize("code", sorted(REFERENCE_2026))
def test_peak_inside_activity_and_year_matches_peak(showers, code):
    for year in YEARS:
        occ = shower_occurrence(showers[code], year)
        assert occ.activity_start <= occ.peak_at.date() <= occ.activity_end
        assert occ.year == occ.peak_at.year


def test_quadrantids_activity_spans_year_boundary(showers):
    occ = shower_occurrence(showers["QUA"], 2027)
    assert occ.activity_start == date(2026, 12, 28)
    assert occ.activity_end == date(2027, 1, 12)
    assert (occ.peak_at.year, occ.peak_at.month) == (2027, 1)


def test_ursids_stay_inside_december(showers):
    for year in YEARS:
        occ = shower_occurrence(showers["URS"], year)
        assert occ.activity_start.year == occ.activity_end.year == year
        assert occ.activity_start.month == occ.activity_end.month == occ.peak_at.month == 12


def test_generate_occurrences_over_supported_range():
    items = generate_occurrences(load_meteor_showers())
    assert len(items) == 9 * 40
    assert len({(i.code, i.year) for i in items}) == 9 * 40
    peaks = [i.peak_at for i in items]
    assert peaks == sorted(peaks)
    assert all(FIRST_SUPPORTED_YEAR <= i.year <= LAST_SUPPORTED_YEAR for i in items)


@pytest.mark.parametrize("code", sorted(REFERENCE_2026))
def test_consecutive_year_peaks_are_about_one_year_apart(showers, code):
    peaks = {y: shower_occurrence(showers[code], y).peak_at for y in YEARS}
    for year in list(YEARS)[:-1]:
        gap_days = (peaks[year + 1] - peaks[year]).total_seconds() / 86400
        assert abs(gap_days - 365.25) <= 1.5


def test_results_are_deterministic():
    showers = load_meteor_showers()
    assert generate_occurrences(showers) == generate_occurrences(showers)
