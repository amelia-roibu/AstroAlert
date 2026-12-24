# valori de referinta pentru flare-uri: un raspuns DONKI real fata de NOAA SWPC

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

import app.services.nasa_donki as donki
from app.services.flare_classes import flare_flux, parse_flare_class

REAL_CLIENT = httpx.Client
TESTS = Path(__file__).parent
DONKI = json.loads((TESTS / "fixtures" / "donki" / "flr_reference_2026.json").read_text(encoding="utf-8"))
SWPC = json.loads((TESTS / "reference" / "swpc_flares.json").read_text(encoding="utf-8"))
TOLERANCE = SWPC["provenance"]["tolerance"]


@pytest.fixture
def flares(monkeypatch):
    def client_factory(**kwargs):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=DONKI["events"]))
        return REAL_CLIENT(transport=transport, **kwargs)

    monkeypatch.setattr(donki.httpx, "Client", client_factory)
    return donki.fetch_solar_flares(date(2026, 11, 26), date(2026, 12, 12))


def swpc_rows(flare):
    # SWPC are cate un rand pentru fiecare satelit
    return [row for row in SWPC["events"]
            if abs((datetime.fromisoformat(row["peak"]) - flare.peak_time).total_seconds())
            <= TOLERANCE["peak_minutes"] * 60]


def test_every_donki_flare_has_the_swpc_peak_and_class(flares):
    assert len(flares) == 11
    for flare in flares:
        classes = [row["class"] for row in swpc_rows(flare)]
        assert flare.class_type in classes, flare.id
        for text in classes:
            letter, magnitude = parse_flare_class(text)
            assert letter == flare.class_letter, flare.id
            difference = abs(magnitude - Decimal(str(flare.class_magnitude)))
            assert difference <= Decimal(str(TOLERANCE["class_magnitude"])), flare.id


def test_active_regions_match_swpc(flares):
    # SWPC scrie regiunea fara prima cifra si o poate lasa goala
    compared = 0
    for flare in flares:
        for region in {row["region"] for row in swpc_rows(flare)} - {None}:
            assert flare.active_region == region + TOLERANCE["region_offset"], flare.id
            compared += 1
    assert compared == 8


def test_flux_of_a_class_matches_the_measured_flux():
    # clasa este fluxul masurat, trunchiat la o zecimala a literei
    assert len(SWPC["measured"]) >= 5
    for row in SWPC["measured"]:
        letter, _ = parse_flare_class(row["class"])
        step = flare_flux(letter) * Decimal(str(TOLERANCE["class_magnitude"]))
        measured = Decimal(str(row["flux_w_m2"]))
        assert flare_flux(row["class"]) <= measured < flare_flux(row["class"]) + step, row


def test_a10_equals_b1():
    # SWPC nu are flare-uri de clasa A in perioada salvata; scara e zecimala intre litere
    assert flare_flux("A10") == flare_flux("B1")


def test_flux_matches_the_swpc_event_list_for_b_c_and_m():
    assert {row["class"][0] for row in SWPC["events"]} == {"B", "C", "M"}
    for row in SWPC["events"]:
        assert flare_flux(row["class"]) == Decimal(str(row["flux_w_m2"])), row
