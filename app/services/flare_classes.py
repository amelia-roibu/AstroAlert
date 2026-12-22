# clasele flare-urilor solare (A, B, C, M, X); functii pure, fara retea
import re
from decimal import Decimal

_CLASS_PATTERN = re.compile(r"^([ABCMX])(\d+(?:\.\d+)?)?$", re.IGNORECASE)

# fluxul de baza pentru fiecare litera, in W/m^2
_BASE_FLUX = {"A": Decimal("1e-8"),
              "B": Decimal("1e-7"),
              "C": Decimal("1e-6"),
              "M": Decimal("1e-5"),
              "X": Decimal("1e-4")}


def parse_flare_class(text: str) -> tuple[str, Decimal]:
    # "X8.7" -> ("X", Decimal("8.7")); litera singura inseamna magnitudine 1.0
    match = _CLASS_PATTERN.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        raise ValueError(f"Invalid solar flare class: {text!r}")

    letter = match.group(1).upper()
    magnitude = Decimal(match.group(2)) if match.group(2) is not None else Decimal("1.0")
    if magnitude <= 0:
        raise ValueError(f"Invalid solar flare class: {text!r}")
    return letter, magnitude


def flare_flux(text: str) -> Decimal:
    # fluxul complet, ca sa se poata compara clase cu litere diferite
    letter, magnitude = parse_flare_class(text)
    return _BASE_FLUX[letter] * magnitude
