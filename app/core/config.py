# singurul loc care citeste .env si variabilele de mediu; il folosesc API-ul,
# joburile si Alembic (prin app/database/connection.py)

import os
from pathlib import Path

from dotenv import load_dotenv

# radacina proiectului: app/core/config.py -> AstroAlert/
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# variabilele deja setate in mediu au prioritate fata de .env
load_dotenv(PROJECT_ROOT / ".env")


def default_database_url() -> str:
    # calea se calculeaza fata de proiect, nu fata de folderul din care
    # pornim aplicatia, ca sa folosim mereu aceeasi baza de date
    return f"sqlite:///{(PROJECT_ROOT / 'astroalert.db').as_posix()}"


# o valoare goala inseamna baza implicita
DATABASE_URL = os.getenv("DATABASE_URL") or default_database_url()

# validarea token-urilor JWT; valorile nu sunt secrete (API-ul foloseste doar chei publice)
# daca lipseste una, endpoint-urile protejate raspund 503, iar cele publice functioneaza normal
AUTH_ISSUER = os.getenv("AUTH_ISSUER") or None
AUTH_AUDIENCE = os.getenv("AUTH_AUDIENCE") or None
AUTH_JWKS_URL = os.getenv("AUTH_JWKS_URL") or None

# adresa interfetei web (web/), singura careia browserul ii permite sa citeasca raspunsurile API-ului
# este verificata la pornirea API-ului (app/core/cors.py); goala = CORS dezactivat
WEB_ORIGIN = os.getenv("WEB_ORIGIN") or None

# furnizorul local de identitate exista doar pentru valoarea exacta "development";
# orice altceva (lipsa, gol, alta scriere) il lasa neincarcat
APP_ENV = os.getenv("APP_ENV")
DEV_IDENTITY_PASSWORD = os.getenv("DEV_IDENTITY_PASSWORD") or None
DEV_IDENTITY_KEY_FILE = PROJECT_ROOT / ".dev-identity" / "signing-key.pem"

# emailurile; valorile sunt verificate la crearea sender-ului (app/mail/sender.py), nu aici
# "local" scrie fisiere .eml; o cale relativa se calculeaza fata de proiect
EMAIL_SENDER = os.getenv("EMAIL_SENDER") or "local"
EMAIL_OUTPUT_DIR = PROJECT_ROOT / (os.getenv("EMAIL_OUTPUT_DIR") or ".emails")
EMAIL_FROM = os.getenv("EMAIL_FROM") or "alerts@astroalert.example"
# adresa paginii de dezabonare; linkul din email are in plus "#token=..." (app/services/unsubscribe.py)
UNSUBSCRIBE_URL = os.getenv("UNSUBSCRIBE_URL") or "http://127.0.0.1:8000/unsubscribe"
# cheia cu care se semneaza linkul; secreta, fara valoare implicita, aceeasi pentru worker si API
UNSUBSCRIBE_SECRET = os.getenv("UNSUBSCRIBE_SECRET") or None

# DONKI (NASA CCMC) nu cere cheie API
DONKI_BASE_URL = os.getenv("DONKI_BASE_URL", "https://ccmc.gsfc.nasa.gov/DONKI-API/get")

# cate zile in urma importa jobul de flare-uri (valid 1-60); daca valoarea din mediu
# nu e un numar intreg ramane textul brut, iar jobul ridica NasaConfigurationError
_donki_lookback_raw = os.getenv("DONKI_LOOKBACK_DAYS", "30")
try:
    DONKI_LOOKBACK_DAYS: int | str = int(_donki_lookback_raw)
except ValueError:
    DONKI_LOOKBACK_DAYS = _donki_lookback_raw
