# clasele de flare solare (A/B/C/M/X) si compararea lor dupa flux, fara retea

from decimal import Decimal

import pytest

from app.services.flare_classes import flare_flux, parse_flare_class


def test_parse_returns_uppercase_letter_and_decimal_magnitude():
    letter, magnitude = parse_flare_class("m2.3")

    assert letter == "M"
    assert magnitude == Decimal("2.3")
    assert isinstance(magnitude, Decimal)


def test_parse_x_class():
    assert parse_flare_class("X8.7") == ("X", Decimal("8.7"))


def test_letter_alone_means_magnitude_one():
    assert parse_flare_class("M") == ("M", Decimal("1.0"))


def test_equivalent_spellings_have_equal_flux():
    assert flare_flux("M") == flare_flux("M1") == flare_flux("M1.0")
    assert flare_flux("M5") == flare_flux("M5.0")
    assert flare_flux("m2.3") == flare_flux("M2.3")


def test_flux_is_decimal():
    assert isinstance(flare_flux("C5.3"), Decimal)


def test_m10_equals_x1_exactly():
    # comparatie inclusiva: M10.0 si X1.0 au exact acelasi flux
    assert flare_flux("M10.0") == flare_flux("X1.0")


def test_m10_is_above_m9_9():
    assert flare_flux("M10.0") > flare_flux("M9.9")


def test_x1_1_is_above_m10():
    assert flare_flux("X1.1") > flare_flux("M10.0")


def test_x1_is_above_m9_9():
    assert flare_flux("X1.0") > flare_flux("M9.9")


def test_letters_are_ordered():
    fluxes = [flare_flux(text) for text in ("A1.0", "B1.0", "C1.0", "M1.0", "X1.0")]

    assert fluxes == sorted(fluxes)
    assert len(set(fluxes)) == 5


@pytest.mark.parametrize("text", ["Q1", "M0", "M-1", "", "M2.3.4", "MX", "1.5"])
def test_invalid_class_raises_value_error(text):
    with pytest.raises(ValueError):
        parse_flare_class(text)


@pytest.mark.parametrize("text", ["Q1", "M0", ""])
def test_flux_of_invalid_class_raises_value_error(text):
    with pytest.raises(ValueError):
        flare_flux(text)
