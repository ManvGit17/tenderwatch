"""CLI: `python -m tenderwatch.ingest --source dncp-ocds-2024` (what `make ingest` runs)."""

from __future__ import annotations

import argparse
import logging
import sys
import time

from tenderwatch.adapters.ocds_file import adapter_for
from tenderwatch.db import get_engine
from tenderwatch.ingest.loader import create_job, run_job
from tenderwatch.settings import get_settings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="dncp-ocds-2024", help="manifest key of the source")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = get_settings()
    adapter = adapter_for(args.source, settings.data_root)
    adapter.verify()
    engine = get_engine()
    job_id = create_job(engine, args.source)
    started = time.monotonic()
    stats = run_job(engine, job_id, args.source, adapter.iter_releases, settings.batch_size)
    print(
        f"job {job_id} {args.source}: seen={stats.seen} inserted={stats.inserted} "
        f"updated={stats.updated} unchanged={stats.unchanged} failed={stats.failed} "
        f"({time.monotonic() - started:.0f}s)"
    )
    for error in stats.errors:
        print("  error:", error, file=sys.stderr)
    return 1 if stats.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
