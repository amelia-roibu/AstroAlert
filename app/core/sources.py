# sursele care pot fi importate, cu aceleasi nume ca in app/jobs/registry.py
# separate de registry, pentru ca el incarca joburile si clientii NASA, iar API-ul nu are
# voie sa depinda de ele; un test verifica egalitatea celor doua liste

from enum import StrEnum


class IngestionSource(StrEnum):
    NEO = "neo"
    ECLIPSES = "eclipses"
    METEOR_SHOWERS = "meteor-showers"
    SOLAR_FLARES = "solar-flares"
    CMES = "cmes"
