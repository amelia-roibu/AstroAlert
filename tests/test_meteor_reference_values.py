"""Teste functionale pentru calculul ploilor de meteori, fata de valori de referinta IMO 2026."""
import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.core.years import FIRST_SUPPORTED_YEAR, LAST_SUPPORTED_YEAR
from app.services.meteor_dataset import load_meteor_showers
from app.services.meteor_showers import generate_occurrences, shower_occurrence, to_meteor_shower_event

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
CODES = sorted(REFERENCE_2026)


def load_reference(name):
    return json.loads((Path(__file__).parent / "reference" / name).read_text(encoding="utf-8"))


IMO = load_reference("imo_calendar_2026.json")
MDC = load_reference("iau_mdc_showers.json")
HORIZONS = load_reference("horizons_sun.json")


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


# ---------- tabelul 5 IMO, transcris separat din PDF ----------

@pytest.mark.parametrize("row", IMO["showers"], ids=lambda row: row["code"])
def test_dataset_matches_the_imo_table(showers, row):
    shower = showers[row["code"]].model_dump()
    assert {field: shower[field] for field in row} == row


@pytest.mark.parametrize("row", IMO["showers"], ids=lambda row: row["code"])
def test_generated_event_keeps_the_imo_values(showers, row):
    # valorile care ajung in baza de date si in API, nu doar cele din setul de date
    event = to_meteor_shower_event(shower_occurrence(showers[row["code"]], 2026), "2026")

    assert (event.shower_code, event.iau_number, event.zhr) == (row["code"], row["iau_number"], row["zhr"])
    assert (event.radiant_ra_deg, event.radiant_dec_deg) == (row["radiant_ra_deg"], row["radiant_dec_deg"])
    assert event.velocity_km_s == row["velocity_km_s"]
    assert event.peak_solar_longitude_deg == float(row["solar_longitude"])
    assert event.activity_start.strftime("%m-%d") == row["activity_start"]
    assert event.activity_end.strftime("%m-%d") == row["activity_end"]


def test_imo_reference_covers_every_shower():
    assert sorted(row["code"] for row in IMO["showers"]) == CODES


# ---------- IAU Meteor Data Center ----------

def angle_difference(first, second):
    return (first - second + 180) % 360 - 180


def mdc_solutions(shower):
    # radiantul se deplaseaza ~1 grad pe zi: o solutie departe de maxim descrie alt radiant
    limit = MDC["provenance"]["tolerance"]["max_longitude_offset_deg"]
    return [item for item in MDC["solutions"] if item["code"] == shower.code
            and abs(angle_difference(item["solar_longitude"], float(shower.solar_longitude))) <= limit]


def assert_in_range(value, published, tolerance):
    # intervalul solutiilor publicate, in jurul valorii noastre (merge si peste 0/360)
    differences = [angle_difference(item, value) for item in published]
    assert min(differences) - tolerance <= 0 <= max(differences) + tolerance, (value, published)


@pytest.mark.parametrize("code", CODES)
def test_iau_number_matches_the_mdc(showers, code):
    assert {item["iau_number"] for item in MDC["solutions"] if item["code"] == code} == {showers[code].iau_number}


def test_only_one_mdc_solution_is_too_far_from_the_maximum(showers):
    used = [item for shower in showers.values() for item in mdc_solutions(shower)]
    assert [(item["code"], item["solution"]) for item in MDC["solutions"] if item not in used] == [("ETA", 5)]


@pytest.mark.parametrize("code", CODES)
def test_radiant_and_longitude_are_within_the_mdc_solutions(showers, code):
    shower, tolerance = showers[code], MDC["provenance"]["tolerance"]
    solutions = mdc_solutions(shower)
    assert len(solutions) >= 6

    assert_in_range(shower.radiant_ra_deg, [item["ra"] for item in solutions], tolerance["ra_deg"])
    assert_in_range(shower.radiant_dec_deg, [item["dec"] for item in solutions], tolerance["dec_deg"])
    assert_in_range(float(shower.solar_longitude), [item["solar_longitude"] for item in solutions],
                    tolerance["solar_longitude_deg"])


@pytest.mark.parametrize("code", CODES)
def test_declination_sign_matches_every_mdc_solution(showers, code):
    signs = {math.copysign(1, item["dec"]) for item in mdc_solutions(showers[code])}
    assert signs == {math.copysign(1, showers[code].radiant_dec_deg)}


@pytest.mark.parametrize("code", CODES)
def test_speed_is_between_mdc_geocentric_and_pre_atmospheric_speed(showers, code):
    # MDC publica Vg, IMO viteza dinaintea atmosferei: V_inf^2 = Vg^2 + v_evadare^2
    tolerance = MDC["provenance"]["tolerance"]
    speeds = [item["vg"] for item in mdc_solutions(showers[code]) if item["vg"] is not None]
    fastest = math.hypot(max(speeds), tolerance["earth_escape_speed_km_s"])
    assert min(speeds) - tolerance["speed_km_s"] <= showers[code].velocity_km_s <= fastest + tolerance["speed_km_s"]


# ---------- pozitia Soarelui din JPL Horizons ----------

def horizons_longitudes(code, year):
    # perechi (moment UTC, longitudine J2000)
    offset = timedelta(seconds=HORIZONS["provenance"]["tolerance"]["tdb_minus_utc_seconds"])
    return [(datetime.fromisoformat(item["tdb"]) - offset,
             math.degrees(math.atan2(item["y_km"], item["x_km"])) % 360)
            for item in HORIZONS["samples"] if (item["code"], item["year"]) == (code, year)]


def horizons_longitude_at(code, moment):
    samples = horizons_longitudes(code, moment.year)
    for (start, first), (end, second) in zip(samples, samples[1:]):
        if start <= moment <= end:
            return (first + (moment - start) / (end - start) * angle_difference(second, first)) % 360
    pytest.fail(f"{code}: no Horizons samples around {moment}")


@pytest.mark.parametrize("year", [2011, 2026, 2050])
@pytest.mark.parametrize("code", CODES)
def test_peak_matches_the_horizons_sun(showers, code, year):
    peak = shower_occurrence(showers[code], year).peak_at
    # momentul in care Soarele atinge longitudinea, interpolat liniar intre esantioane
    samples = horizons_longitudes(code, year)
    target = float(showers[code].solar_longitude)
    for (start, first), (end, second) in zip(samples, samples[1:]):
        fraction = angle_difference(target, first) / angle_difference(second, first)
        if 0 <= fraction < 1:
            expected = start + fraction * (end - start)
            break
    else:
        pytest.fail(f"{code} {year}: longitude {target} is not reached in the Horizons samples")

    minutes = abs((peak - expected).total_seconds()) / 60
    assert minutes <= HORIZONS["provenance"]["tolerance"]["peak_minutes"]


@pytest.mark.parametrize("row", IMO["peak_times"], ids=lambda row: row["code"])
def test_longitude_matches_the_published_imo_peak_time(showers, row):
    # leaga longitudinea din setul de date de ora publicata, prin pozitia independenta a Soarelui
    tolerance = IMO["provenance"]["tolerance"]["peak_time_longitude_deg"]
    longitude = float(showers[row["code"]].solar_longitude)
    first, last = (horizons_longitude_at(row["code"], datetime.fromisoformat(row[key])) for key in ("from", "to"))
    assert angle_difference(longitude, first) >= -tolerance
    assert angle_difference(longitude, last) <= tolerance
