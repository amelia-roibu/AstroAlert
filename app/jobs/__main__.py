# python -m app.jobs ingest <sursa>   (cod de iesire 0 = ok, 1 = import esuat)

import argparse
import logging
import sys

from app.jobs.registry import JOBS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.jobs")
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("ingest", help="import data from a source")
    ingest.add_argument("source", choices=sorted(JOBS))
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO)
    # httpx scrie la INFO url-ul complet, inclusiv cheia API
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        run_id = JOBS[args.source]()
    except Exception as error:
        # traceback-ul e deja logat de job; aici doar rezumatul
        print(f"Import '{args.source}' failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(f"Import '{args.source}' finished (run {run_id})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
