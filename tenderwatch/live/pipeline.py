"""The live pipeline job: check → ingest → resolve → flags → graph → score → cards (ADR 0012).

`python -m tenderwatch.live.pipeline {init|run|mark-seen|status}`

A job is one row in `pipeline_jobs`; each step records its counts and seconds there and refreshes
the heartbeat, so n8n can poll `GET /live/jobs/{id}`. Only one job runs at a time. Scoring uses the
frozen scoring model (`frozen_model.json`), so a "high" tier means the same in 2025 as it did in
2024. Explanations are not written here: the API builds the template on read and serves a stored
model explanation only if it still validates (explain/store.py).

Cards: every tender that is high-tier after the score step and has no card yet gets a `pending`
card. At seeding time `mark_seen` gives every high-tier tender a `baseline` card, which is never
sent, so only tenders that newly reach the high tier produce cards.
"""

from __future__ import annotations

import argparse
import json
import time
import traceback
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, func, insert, select, text, update

from tenderwatch.adapters.ocds_file import OcdsFileAdapter, OcdsPathAdapter
from tenderwatch.datasets import PoliteClient
from tenderwatch.entities import resolve as er
from tenderwatch.flags import run as flags_run
from tenderwatch.graph import run as graph_run
from tenderwatch.ingest.loader import LoadStats, load_releases
from tenderwatch.live import frozen as fz
from tenderwatch.live import sources as src
from tenderwatch.live.guard import require_live
from tenderwatch.live.watch import fetch_debarments
from tenderwatch.model.tables import PipelineJob
from tenderwatch.score import run as score_run
from tenderwatch.settings import ROOT, get_settings

KINDS = ("check", "backfill", "seed", "watch")
STALE_AFTER = timedelta(minutes=15)
SEED_KEY = "dncp-ocds-2024"


class JobRunning(RuntimeError):
    pass


def create_job(engine: Engine, kind: str, params: Mapping[str, Any] | None = None) -> int:
    """Queue a job; refuses while another job is queued or running."""
    if kind not in KINDS:
        raise ValueError(f"unknown job kind {kind!r}")
    mark_stale(engine)
    with engine.begin() as conn:
        conn.execute(text("lock table pipeline_jobs in exclusive mode"))
        busy = conn.execute(
            select(PipelineJob.id).where(PipelineJob.status.in_(("queued", "running")))
        ).first()
        if busy:
            raise JobRunning(f"job {busy[0]} is still running")
        job_id = conn.execute(
            insert(PipelineJob)
            .values(kind=kind, status="queued", params=json.dumps(dict(params or {})))
            .returning(PipelineJob.id)
        ).scalar_one()
    return int(job_id)


def mark_stale(engine: Engine, stale_after: timedelta = STALE_AFTER) -> int:
    """Fail jobs whose heartbeat stopped (the process died mid-run)."""
    cutoff = datetime.now(UTC) - stale_after
    with engine.begin() as conn:
        res = conn.execute(
            update(PipelineJob)
            .where(
                PipelineJob.status.in_(("queued", "running")),
                func.coalesce(PipelineJob.heartbeat_at, PipelineJob.created_at) < cutoff,
            )
            .values(status="failed", error="stale: no heartbeat", finished_at=func.now())
        )
    return int(res.rowcount or 0)


def job(engine: Engine, job_id: int) -> dict[str, Any] | None:
    with engine.connect() as conn:
        row = conn.execute(select(PipelineJob.__table__).where(PipelineJob.id == job_id)).first()
    if row is None:
        return None
    j = row
    return {
        "id": j.id,
        "kind": j.kind,
        "status": j.status,
        "step": j.step,
        "params": json.loads(j.params or "{}"),
        "counts": json.loads(j.counts or "{}"),
        "error": j.error,
        "created_at": j.created_at,
        "started_at": j.started_at,
        "finished_at": j.finished_at,
    }


class _Progress:
    def __init__(self, engine: Engine, job_id: int) -> None:
        self.engine = engine
        self.job_id = job_id
        self.counts: dict[str, Any] = {}

    def set(self, **values: Any) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(PipelineJob)
                .where(PipelineJob.id == self.job_id)
                .values(heartbeat_at=func.now(), counts=json.dumps(self.counts), **values)
            )

    def step(self, name: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        self.set(step=name)
        t0 = time.monotonic()
        out = fn()
        self.counts[name] = {**out, "seconds": round(time.monotonic() - t0, 1)}
        self.set()
        return out


def _ingest(engine: Engine, adapter: Any, prog: _Progress) -> dict[str, Any]:
    adapter.verify()

    def beat(stats: LoadStats) -> None:
        prog.set()

    s = load_releases(
        engine,
        adapter.iter_releases(),
        source_key=adapter.key,
        batch_size=get_settings().batch_size,
        on_progress=beat,
    )
    return {
        "seen": s.seen,
        "inserted": s.inserted,
        "updated": s.updated,
        "unchanged": s.unchanged,
        "failed": s.failed,
    }


def enqueue_cards(engine: Engine, job_id: int | None, status: str = "pending") -> int:
    """Give every high-tier tender without a card a card of `status`; returns how many."""
    with engine.begin() as conn:
        res = conn.execute(
            text(
                "insert into review_cards (ocid, status, rule_score, tier, reasons, job_id) "
                "select s.ocid, :status, s.rule_score, s.tier, s.reasons_rule, :job "
                "from tender_scores s where s.tier = 'high' "
                "and not exists (select 1 from review_cards c where c.ocid = s.ocid)"
            ),
            {"status": status, "job": job_id},
        )
    return int(res.rowcount or 0)


def mark_seen(engine: Engine) -> int:
    """Baseline: every current high-tier tender is already seen and will never be carded."""
    return enqueue_cards(engine, None, status="baseline")


def run_job(
    engine: Engine,
    job_id: int,
    *,
    client_factory: Callable[[], Any] = PoliteClient,
    sources: Mapping[str, str] = src.WATCHED,
    data_dir: Path | None = None,
    manifest: Path = src.LIVE_MANIFEST,
    frozen: score_run.Frozen | None = None,
    members: Mapping[str, frozenset[str]] | None = None,
) -> None:
    """Run a queued job to the end. Never raises: failures are recorded on the job row.

    Unguarded so tests can run it on the test database: callers pass an engine from
    `live_engine()` (CLI) or the live API, both of which call `require_live`.
    """
    prog = _Progress(engine, job_id)
    try:
        info = job(engine, job_id)
        if info is None or info["status"] != "queued":
            raise RuntimeError(f"job {job_id} is not queued")
        prog.set(status="running", started_at=func.now())
        kind, params = info["kind"], info["params"]
        model = frozen or fz.load()
        data_dir = data_dir or get_settings().live_data_dir

        if kind == "watch":

            def watch_step() -> dict[str, Any]:
                with client_factory() as client:
                    return fetch_debarments(engine, client)

            prog.step("watch", watch_step)
            prog.set(status="done", step=None, finished_at=func.now())
            return

        adapters: list[Any] = []
        if kind == "seed":
            adapters = [OcdsFileAdapter(SEED_KEY, ROOT)]
        else:
            force = frozenset({src.key_for_year(int(params["year"]))}) if "year" in params else None

            def check() -> dict[str, Any]:
                with client_factory() as client:
                    got = src.check(
                        engine,
                        client,
                        data_dir,
                        sources=sources,
                        force=force or frozenset(),
                        manifest=manifest,
                    )
                adapters.extend(OcdsPathAdapter(f.key, f.path, f.sha256) for f in got)
                return {"watched": len(sources), "new_files": [f.key for f in got]}

            prog.step("check", check)

        if not adapters and kind != "seed":
            prog.set(status="done", step=None, finished_at=func.now())
            return
        for a in adapters:
            prog.step(f"ingest:{a.key}", partial(_ingest, engine, a, prog))
            if isinstance(a, OcdsPathAdapter):
                src.mark_ingested(engine, a.key)

        prog.step("resolve", lambda: _resolve(engine, members))
        prog.step("flags", lambda: {"rows": sum(flags_run.rebuild(engine).values())})
        prog.step("graph", lambda: dict(graph_run.rebuild(engine)))
        prog.step("score", lambda: _score(engine, model))
        if kind == "seed":
            prog.step("cards", lambda: {"baseline": mark_seen(engine)})
        else:
            prog.step("cards", lambda: {"new": enqueue_cards(engine, job_id)})
        prog.set(status="done", step=None, finished_at=func.now())
    except Exception as exc:
        tb = traceback.format_exception_only(type(exc), exc)[-1].strip()
        prog.set(status="failed", error=tb[:2000], finished_at=func.now())


def _resolve(engine: Engine, members: Mapping[str, frozenset[str]] | None) -> dict[str, Any]:
    res = er.rebuild(engine, members)
    return {"suppliers": len(res.assignments), "entities": len(res.entity_kinds)}


def _score(engine: Engine, model: score_run.Frozen) -> dict[str, Any]:
    score_run.rebuild(engine, score_run.LIVE, model)
    with engine.connect() as conn:
        rows = conn.execute(
            text("select tier, count(*) from tender_scores group by tier order by tier")
        ).all()
    return {"tenders_by_tier": {str(t): int(n) for t, n in rows}}


def live_engine() -> Engine:
    from tenderwatch.db import get_engine

    url = get_settings().live_database_url
    if not url:
        raise SystemExit("LIVE_DATABASE_URL is not set (see .env.example)")
    eng = get_engine(url)
    require_live(eng)
    return eng


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed", help="ingest the verified 2024 snapshot, score, mark all high as seen")
    r = sub.add_parser("run", help="check the registry now and process any new file")
    r.add_argument("--year", type=int, default=None, help="force a backfill of one watched year")
    sub.add_parser("status", help="sources, recent jobs and card counts")
    args = ap.parse_args()
    engine = live_engine()
    if args.cmd == "status":
        print(json.dumps(status(engine), indent=2, default=str))
        return 0
    if args.cmd == "seed":
        jid = create_job(engine, "seed")
    else:
        params = {"year": args.year} if args.year else {}
        jid = create_job(engine, "backfill" if args.year else "check", params)
    run_job(engine, jid)
    info = job(engine, jid) or {}
    print(json.dumps(info, indent=2, default=str))
    return 0 if info.get("status") == "done" else 1


def status(engine: Engine) -> dict[str, Any]:
    with engine.connect() as conn:
        srcs = [
            dict(r._mapping)
            for r in conn.execute(
                text(
                    "select key, etag, last_modified, sha256, bytes, checked_at, ingested_at "
                    "from live_sources order by key"
                )
            )
        ]
        jobs = [
            dict(r._mapping)
            for r in conn.execute(
                text(
                    "select id, kind, status, step, error, created_at, finished_at "
                    "from pipeline_jobs order by id desc limit 5"
                )
            )
        ]
        cards = {
            str(s): int(n)
            for s, n in conn.execute(
                text("select status, count(*) from review_cards group by status")
            )
        }
        reviews = conn.execute(text("select count(*) from reviews")).scalar_one()
        tenders = conn.execute(text("select count(*) from processes")).scalar_one()
    return {
        "processes": tenders,
        "sources": srcs,
        "jobs": jobs,
        "cards": cards,
        "reviews": reviews,
    }


if __name__ == "__main__":
    raise SystemExit(main())
