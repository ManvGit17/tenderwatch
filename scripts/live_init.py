"""Create, migrate and seed the live database (make live-init; ADR 0012).

1. Creates `tenderwatch_live` (the name in LIVE_DATABASE_URL) next to the eval database, if missing.
2. Runs the Alembic migrations on it.
3. Creates `data/live/` and an empty `eval/data/live-manifest.json` if missing.
4. Runs a `seed` job: ingest the verified 2024 snapshot, resolve, flags, graph, score with the
   frozen model, and mark every high-tier tender as already seen (no cards for the baseline).

Prints the job's per-step counts and seconds, the total time and this process's peak memory.
Refuses if the database is not a `_live` one or is the eval database (live/guard.py). Never
touches the eval database.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tenderwatch.live import pipeline as pl
from tenderwatch.live.guard import check_url
from tenderwatch.live.sources import LIVE_MANIFEST
from tenderwatch.settings import get_settings

ROOT = Path(__file__).resolve().parent.parent


def peak_rss_mb() -> float | None:
    """Peak resident memory of this process in MiB (Windows working set, or ru_maxrss)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        c = Counters()
        c.cb = ctypes.sizeof(c)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        info = k32.K32GetProcessMemoryInfo
        info.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        info.restype = wintypes.BOOL
        if info(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return float(c.PeakWorkingSetSize) / 2**20
        return None
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def main() -> int:
    s = get_settings()
    url = s.live_database_url
    if not url:
        raise SystemExit("LIVE_DATABASE_URL is not set (see .env.example)")
    check_url(url, s.database_url)
    name = make_url(url).database
    admin = create_engine(
        make_url(s.database_url).set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    with admin.connect() as conn:
        exists = conn.execute(text("select 1 from pg_database where datname = :n"), {"n": name})
        if exists.first() is None:
            conn.execute(text(f'create database "{name}"'))
            print(f"created database {name}")
    admin.dispose()

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(cfg, "head")

    s.live_data_dir.mkdir(parents=True, exist_ok=True)
    if not LIVE_MANIFEST.exists():
        LIVE_MANIFEST.write_text('{\n  "entries": []\n}\n', encoding="utf-8", newline="\n")

    engine = pl.live_engine()
    with engine.connect() as conn:
        seeded = conn.execute(text("select count(*) from processes")).scalar_one()
    if seeded:
        print(f"{name} already holds {seeded:,} processes; not seeding again (make live-status)")
        return 0
    t0 = time.monotonic()
    jid = pl.create_job(engine, "seed")
    pl.run_job(engine, jid)
    info = pl.job(engine, jid) or {}
    print(json.dumps(info.get("counts"), indent=1))
    print(
        f"seed job {jid}: {info.get('status')} in {time.monotonic() - t0:,.0f} s; "
        f"peak memory {peak_rss_mb() or 0:,.0f} MiB"
    )
    if info.get("status") != "done":
        print(f"error: {info.get('error')}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
