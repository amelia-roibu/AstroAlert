"""Date utilitare comune: ziua curenta UTC si limitele ferestrei NEO."""

from datetime import UTC, date, datetime

# perioada acoperita de datele de apropiere NASA (JPL); API-ul accepta aceleasi limite
NEO_FIRST_DATE = date(1900, 1, 1)
NEO_LAST_DATE = date(2200, 12, 31)

# fereastra implicita: start_date + 7 zile, inclusiv (8 zile, ca importul)
NEO_DEFAULT_WINDOW_DAYS = 7


def utc_today() -> date:
    # datele NASA sunt pe zile UTC; date.today() ar folosi fusul orar al serverului
    return datetime.now(UTC).date()
