"""TenderWatch API: health, table stats, ingest jobs (the endpoint n8n calls) and the console.

The base endpoints return counts and job metadata only. The read-only console API is `/v1`
(`console.py`); no supplier name leaves the database through any endpoint. When the console has
been built (`console/dist`), the API also serves it at `/`, so there is one origin and no CORS.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import Engine, func, select, table, text

from tenderwatch.adapters.ocds_file import adapter_for
from tenderwatch.api.console import router_for
from tenderwatch.api.metrics import install as install_metrics
from tenderwatch.db import get_engine
from tenderwatch.ingest.loader import create_job, mark_stale_jobs, run_job
from tenderwatch.model.tables import IngestJob
from tenderwatch.settings import get_settings

log = logging.getLogger(__name__)

CONSOLE_DIST = Path(__file__).resolve().parents[2] / "console" / "dist"
API_PREFIXES = (
    "v1/",
    "v1",
    "live/",
    "ingest",
    "health",
    "metrics",
    "stats",
    "docs",
    "redoc",
    "openapi.json",
)

STATS_TABLES = (
    "processes",
    "buyers",
    "suppliers",
    "supplier_names",
    "tenders",
    "lots",
    "tenderers",
    "bids",
    "bid_tenderers",
    "awards",
    "award_suppliers",
    "contracts",
    "complaints",
)


class IngestRequest(BaseModel):
    source_key: str = "dncp-ocds-2024"


class JobOut(BaseModel):
    id: int
    source_key: str
    status: str
    seen: int
    inserted: int
    updated: int
    unchanged: int
    failed: int
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    heartbeat_at: datetime | None


def _job_out(job: Any) -> JobOut:
    return JobOut.model_validate(job, from_attributes=True)


def create_app(
    engine: Engine | None = None, console_dist: Path | None = None, env: str | None = None
) -> FastAPI:
    """`env` (default TW_ENV) "live" serves the live database and mounts the review routes."""
    app = FastAPI(
        title="TenderWatch",
        description="Procurement corruption-risk indicators for analyst review — "
        "not findings of wrongdoing. Data: © DNCP Paraguay, CC BY 4.0.",
        version="0.1.0",
    )
    env = env or get_settings().tw_env
    if env == "live":
        from tenderwatch.api.live import live_router
        from tenderwatch.live.pipeline import live_engine

        db = engine or live_engine()
        app.include_router(router_for(db, env="live"))
        app.include_router(live_router(db))
    else:
        db = engine or get_engine()
        app.include_router(router_for(db))
    install_metrics(app, db, env)
    running: dict[str, threading.Thread] = {}
    lock = threading.Lock()

    @app.get("/health")
    def health() -> dict[str, str]:
        with db.connect() as conn:
            conn.execute(text("select 1"))
        return {"status": "ok"}

    @app.get("/stats")
    def stats() -> dict[str, int]:
        with db.connect() as conn:
            return {
                name: int(conn.execute(select(func.count()).select_from(table(name))).scalar_one())
                for name in STATS_TABLES
            }

    @app.post("/ingest/jobs", status_code=status.HTTP_202_ACCEPTED)
    def start_job(request: IngestRequest) -> JobOut:
        settings = get_settings()
        try:
            adapter = adapter_for(request.source_key, settings.data_root)
            adapter.verify()
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
        except RuntimeError as exc:  # manifest hash mismatch
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        with lock:
            mark_stale_jobs(db)
            current = running.get(request.source_key)
            if current is not None and current.is_alive():
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"an ingest of {request.source_key} is already running",
                )
            job_id = create_job(db, request.source_key)

            def work() -> None:
                try:
                    run_job(
                        db, job_id, request.source_key, adapter.iter_releases, settings.batch_size
                    )
                except Exception:
                    log.exception("ingest job %s failed", job_id)

            thread = threading.Thread(target=work, name=f"ingest-{job_id}", daemon=True)
            running[request.source_key] = thread
            thread.start()
        return get_job(job_id)

    @app.get("/ingest/jobs/{job_id}")
    def get_job(job_id: int) -> JobOut:
        with db.connect() as conn:
            job = conn.execute(select(IngestJob.__table__).where(IngestJob.id == job_id)).first()
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"job {job_id} not found")
        return _job_out(job)

    @app.get("/ingest/jobs")
    def list_jobs(limit: int = 20) -> list[JobOut]:
        with db.connect() as conn:
            rows = conn.execute(
                select(IngestJob.__table__).order_by(IngestJob.id.desc()).limit(min(limit, 100))
            ).all()
        return [_job_out(r) for r in rows]

    if console_dist is None:
        console_dist = CONSOLE_DIST
    if (console_dist / "index.html").is_file():
        mount_console(app, console_dist)
    return app


def mount_console(app: FastAPI, dist: Path) -> None:
    """Serve the built console: hashed assets, then index.html for any other non-API path."""
    index = dist / "index.html"
    root = dist.resolve()
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith(API_PREFIXES):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
