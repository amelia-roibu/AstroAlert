# sursele care pot fi importate: nume -> functia run(...) -> run_id
from typing import Callable

from app.jobs import cmes, eclipses, meteor_showers, neo, solar_flares

JOBS: dict[str, Callable[..., int]] = {"neo": neo.run,
                                      "eclipses": eclipses.run,
                                      "meteor-showers": meteor_showers.run,
                                      "solar-flares": solar_flares.run,
                                      "cmes": cmes.run}
