# erorile care pot aparea la comunicarea cu sursele NASA
# nu depind de FastAPI, ca serviciile sa poata fi refolosite si de functiile
# de import din Azure; categoriile corespund celor din README (Observabilitate)
# mesajele sunt sigure pentru a fi afisate clientilor (nu contin URL-uri sau raspunsuri)


class NasaError(Exception):
    """Eroare de baza pentru sursele NASA."""


class NasaConfigurationError(NasaError):
    """O configurare lipseste sau nu este valida."""


class NasaUnavailableError(NasaError):
    """NASA nu a putut fi contactat (problema de retea, timeout)."""


class NasaResponseError(NasaError):
    """NASA a raspuns cu un cod HTTP de eroare."""

    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


class NasaDataError(NasaError):
    """Raspunsul NASA nu are formatul asteptat."""
