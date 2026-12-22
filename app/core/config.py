import os
from dotenv import load_dotenv

load_dotenv() # citeste fisierul .env

NASA_API_KEY = os.getenv("NASA_API_KEY")
NASA_API_URL = "https://api.nasa.gov/neo/rest/v1/feed"

# DONKI (NASA CCMC) nu cere cheie API
DONKI_BASE_URL = os.getenv("DONKI_BASE_URL", "https://ccmc.gsfc.nasa.gov/DONKI-API/get")

# cate zile in urma importa jobul de flare-uri (valid 1-60); daca valoarea din mediu
# nu e un numar intreg ramane textul brut, iar jobul ridica NasaConfigurationError
_donki_lookback_raw = os.getenv("DONKI_LOOKBACK_DAYS", "30")
try:
    DONKI_LOOKBACK_DAYS: int | str = int(_donki_lookback_raw)
except ValueError:
    DONKI_LOOKBACK_DAYS = _donki_lookback_raw
