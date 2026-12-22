"""Date utilitare comune: ziua curenta UTC si limitele ferestrei NEO."""

from datetime import UTC, date, datetime, timedelta

# perioada acoperita de datele de apropiere NASA (JPL); API-ul accepta aceleasi limite
NEO_FIRST_DATE = date(1900, 1, 1)
NEO_LAST_DATE = date(2200, 12, 31)

# fereastra implicita: start_date + 7 zile, inclusiv (8 zile, ca importul)
NEO_DEFAULT_WINDOW_DAYS = 7


def utc_today() -> date:
    # datele NASA sunt pe zile UTC; date.today() ar folosi fusul orar al serverului
    return datetime.now(UTC).date()


# DONKI (flare-uri solare): limitele API-ului si fereastra implicita (ultimele 30 de zile)
DONKI_FIRST_DATE = date(2010, 1, 1)
DONKI_LAST_DATE = date(2100, 12, 31)
DONKI_DEFAULT_WINDOW_DAYS = 30


def resolve_date_range(start_date: date | None,
                       end_date: date | None,
                       default_days: int) -> tuple[date, date]:
    # completeaza intervalul lipsa (ambele capete inclusive); nu limiteaza lungimea
    if start_date is None and end_date is None:
        end_date = utc_today()
        start_date = end_date - timedelta(days=default_days - 1)
    elif start_date is None:
        start_date = max(end_date - timedelta(days=default_days - 1), DONKI_FIRST_DATE)
    elif end_date is None:
        end_date = min(start_date + timedelta(days=default_days - 1), DONKI_LAST_DATE)

    if end_date < start_date:
        raise ValueError("end_date must not be before start_date")

    return start_date, end_date
