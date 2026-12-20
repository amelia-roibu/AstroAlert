# sursele care pot fi importate: nume -> functia run(...) -> run_id
from typing import Callable

from app.jobs import eclipses, neo

JOBS: dict[str, Callable[..., int]] = {"neo": neo.run, "eclipses": eclipses.run}
