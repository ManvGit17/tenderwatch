"""One command from a fresh clone to a working demo database (make bootstrap, ADR 0013).

Steps, each idempotent and timed:
  database   create the target database if it is missing (DATABASE_URL)
  migrate    alembic upgrade head
  sample     DNCP 2024 snapshot: reuse data/raw if its sha256 matches eval/data/manifest.json,
             otherwise download it and refuse a file whose hash differs from the manifest
  ingest     load the snapshot
  consortia  consortium member RUCs: reuse the file if its hash matches, else fetch at 1 req/s
  resolve, flags, graph, score, explain-template
  fingerprints  the ten recorded fingerprints and the weights hash must all match

It refuses a database that already holds scores (unless --force) and any `_live` database, so it
cannot overwrite the evaluated database or the live one by accident. Needs no labels and no LLM.
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import time
from pathlib import Path

from sqlalchemy import create_engine, make_url, text
from sqlalchemy.exc import ProgrammingError

from tenderwatch.datasets import PoliteClient, load_manifest
from tenderwatch.settings import ROOT, get_settings

MANIFEST = ROOT / "eval" / "data" / "manifest.json"
SNAPSHOT_KEY = "dncp-ocds-2024"
CONSORTIA_KEY = "dncp-consortium-members"
DEMO_URL = "http://127.0.0.1:8000/"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class TreeMemory:
    """Peak memory of a child process *and its descendants* (Windows job object).

    On Windows a venv's python.exe is a launcher that starts the real interpreter as a child, so
    the launcher's own working set says nothing; the job sees the whole tree. Reports the largest
    private (committed) memory of any one process in the job, in MiB. Elsewhere: None.
    """

    def __init__(self) -> None:
        self.job: object = None
        if sys.platform != "win32":
            return
        import ctypes

        k32 = ctypes.windll.kernel32
        k32.CreateJobObjectW.restype = ctypes.c_void_p
        self.job = k32.CreateJobObjectW(None, None)

    def attach(self, proc: subprocess.Popen[bytes]) -> None:
        if sys.platform != "win32":
            return
        handle = getattr(proc, "_handle", None)
        if self.job and handle is not None:
            import ctypes

            k32 = ctypes.windll.kernel32
            k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            k32.AssignProcessToJobObject(self.job, int(handle))

    def peak_mb(self) -> float | None:
        if sys.platform != "win32":
            return None
        if not self.job:
            return None
        import ctypes
        from ctypes import wintypes

        class Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class Basic(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class Extended(ctypes.Structure):
            _fields_ = [
                ("Basic", Basic),
                ("Io", Io),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = Extended()
        k32 = ctypes.windll.kernel32
        k32.QueryInformationJobObject.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        ok = k32.QueryInformationJobObject(
            self.job, 9, ctypes.byref(info), ctypes.sizeof(info), None
        )
        return float(info.PeakProcessMemoryUsed) / 2**20 if ok else None


class Runner:
    def __init__(self) -> None:
        self.rows: list[tuple[str, float, str]] = []
        self.peak = 0.0

    def step(self, name: str, fn: object) -> None:
        print(f"== {name}", flush=True)
        t0 = time.monotonic()
        note = fn() if callable(fn) else ""
        self.rows.append((name, time.monotonic() - t0, str(note or "")))

    def module(self, *args: str) -> str:
        mem = TreeMemory()
        proc = subprocess.Popen([sys.executable, "-m", *args], cwd=ROOT)  # noqa: S603 - own modules
        mem.attach(proc)
        code = proc.wait()
        peak = mem.peak_mb()
        if peak:
            self.peak = max(self.peak, peak)
        if code:
            raise SystemExit(f"step failed: python -m {' '.join(args)} (exit {code})")
        return f"peak {peak:,.0f} MiB" if peak else ""


def ensure_database(url: str, force: bool) -> str:
    u = make_url(url)
    name = u.database or ""
    if name.endswith("_live"):
        raise SystemExit(f"refusing {name}: the live database is seeded by make live-init")
    admin = create_engine(u.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        found = conn.execute(text("select 1 from pg_database where datname = :n"), {"n": name})
        if found.first() is None:
            conn.execute(text(f'create database "{name}"'))
            admin.dispose()
            return "created"
    admin.dispose()
    eng = create_engine(u)
    try:
        with eng.connect() as conn:
            scored = conn.execute(text("select count(*) from tender_scores")).scalar_one()
    except ProgrammingError:
        scored = 0
    finally:
        eng.dispose()
    if scored and not force:
        raise SystemExit(
            f"{name} already holds {scored:,} tender scores; bootstrap builds a fresh database. "
            "Use --force to rebuild it, or point DATABASE_URL at a new database."
        )
    return f"exists ({scored:,} scores)" if scored else "exists, empty"


def ensure_snapshot() -> str:
    entry = load_manifest(MANIFEST)[SNAPSHOT_KEY]
    dest = ROOT / entry.local_path
    if dest.exists() and sha256_of(dest) == entry.sha256:
        return "present, sha256 matches the manifest"
    tmp = dest.with_name(dest.name + ".download")
    with PoliteClient(timeout=600.0) as client:
        sha, size = client.stream_to_file(entry.url, tmp)
    if sha != entry.sha256:
        tmp.unlink(missing_ok=True)
        raise SystemExit(
            f"the registry now serves a different {SNAPSHOT_KEY} (sha256 {sha[:16]}, manifest "
            f"{entry.sha256[:16]}); the recorded fingerprints apply only to the manifest's file"
        )
    tmp.replace(dest)
    return f"downloaded {size / 1e6:,.1f} MB, sha256 matches"


def consortia_present() -> bool:
    entry = load_manifest(MANIFEST).get(CONSORTIA_KEY)
    if entry is None:
        return False
    path = ROOT / entry.local_path
    return path.exists() and sha256_of(path) == entry.sha256


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--force", action="store_true", help="rebuild a database that has scores")
    args = ap.parse_args()

    url = get_settings().database_url
    print(f"target database: {make_url(url).database}")
    r = Runner()
    t0 = time.monotonic()
    r.step("database", lambda: ensure_database(url, args.force))
    r.step("migrate", lambda: r.module("alembic", "upgrade", "head"))
    r.step("sample", ensure_snapshot)
    r.step("ingest", lambda: r.module("tenderwatch.ingest", "--source", SNAPSHOT_KEY))
    if consortia_present():
        r.step("consortia", lambda: "present, sha256 matches the manifest")
    else:
        r.step("consortia", lambda: r.module("tenderwatch.entities.consortia"))
    r.step("resolve", lambda: r.module("tenderwatch.entities.resolve"))
    r.step("flags", lambda: r.module("tenderwatch.flags.run"))
    r.step("graph", lambda: r.module("tenderwatch.graph.run"))
    r.step("score", lambda: r.module("tenderwatch.score.run", "--mode", "all"))
    r.step("explain-template", lambda: r.module("tenderwatch.explain.run", "--template"))
    proc = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, str(ROOT / "scripts" / "fingerprints.py")], cwd=ROOT
    )
    total = time.monotonic() - t0

    print("\nstep               seconds  note")
    for name, secs, note in r.rows:
        print(f"{name:18} {secs:8.1f}  {note}")
    print(
        f"total {total:,.0f} s; largest step peak {r.peak:,.0f} MiB (private memory, one process)"
    )
    if proc.returncode:
        print("fingerprints differ from the recorded values (see above)", file=sys.stderr)
        return 1
    print(f"ready: make up, then open {DEMO_URL} (make demo prints the walkthrough)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
