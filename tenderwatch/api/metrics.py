"""Prometheus metrics for the API (`/metrics`, local callers only; ADR 0013).

Label policy: requests are labelled by the matched **route template** (`/v1/review/{token}`,
`/v1/tenders/{ocid}`), never by the raw path, so no review token, ocid or tax ID becomes a label.
Database gauges are aggregate counts read at scrape time; none carries an identifier.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable, Iterator

from fastapi import Depends, FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.exposition import generate_latest
from prometheus_client.registry import Collector
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from tenderwatch.api.access import local_only

UNMATCHED = "unmatched"
CONSOLE = "console"  # the single-page app's catch-all route


def route_label(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path_format", None) or getattr(route, "path", None)
    if not isinstance(path, str):
        return UNMATCHED
    if path in ("/{path:path}", "/{path}") or path.startswith("/assets"):
        return CONSOLE
    return path


class DbCollector(Collector):
    """Aggregate state read from the database at scrape time (never per-row, never ids)."""

    def __init__(self, db: Engine, env: str) -> None:
        self.db = db
        self.env = env

    def collect(self) -> Iterator[Metric]:
        up = GaugeMetricFamily("tw_db_up", "1 if the database answered the last scrape")
        try:
            with self.db.connect() as conn:
                yield from self._tiers(conn)
                if self.env == "live":
                    yield from self._live(conn)
            up.add_metric([], 1)
        except SQLAlchemyError:
            up.add_metric([], 0)
        yield up

    @staticmethod
    def _tiers(conn: object) -> Iterator[Metric]:
        g = GaugeMetricFamily("tw_tenders_by_tier", "Scored tenders per risk tier", labels=["tier"])
        rows = conn.execute(  # type: ignore[attr-defined]
            text("select tier, count(*) from tender_scores group by tier order by tier")
        ).all()
        for tier, n in rows:
            g.add_metric([str(tier)], float(n))
        yield g

    @staticmethod
    def _live(conn: object) -> Iterator[Metric]:
        run = conn.execute  # type: ignore[attr-defined]
        cards = GaugeMetricFamily("tw_live_cards", "Review cards per status", labels=["status"])
        for st, n in run(text("select status, count(*) from review_cards group by status")).all():
            cards.add_metric([str(st)], float(n))
        yield cards

        reviews = GaugeMetricFamily(
            "tw_live_reviews", "Recorded analyst decisions", labels=["decision"]
        )
        for d, n in run(text("select decision, count(*) from reviews group by decision")).all():
            reviews.add_metric([str(d)], float(n))
        yield reviews

        status = GaugeMetricFamily(
            "tw_live_last_job_status",
            "1 for the latest job's status, per kind",
            labels=["kind", "status"],
        )
        finished = GaugeMetricFamily(
            "tw_live_last_job_finished_timestamp_seconds",
            "Unix time the latest job of each kind finished",
            labels=["kind"],
        )
        steps = GaugeMetricFamily(
            "tw_live_last_job_step_seconds",
            "Seconds per step of the latest job of each kind",
            labels=["kind", "step"],
        )
        latest = run(
            text(
                "select distinct on (kind) kind, status, counts, "
                "extract(epoch from finished_at) from pipeline_jobs order by kind, id desc"
            )
        ).all()
        for kind, st, counts, fin in latest:
            status.add_metric([kind, st], 1)
            if fin is not None:
                finished.add_metric([kind], float(fin))
            for step, secs in step_seconds(counts).items():
                steps.add_metric([kind, step], secs)
        yield status
        yield finished
        yield steps


def step_seconds(counts: str | None) -> dict[str, float]:
    """`{"ingest:dncp-ocds-2025": {"seconds": 64.1, ...}}` -> `{"ingest": 64.1}` (source keys
    are summed into their step, so labels stay a small fixed set)."""
    try:
        data = json.loads(counts or "{}")
    except ValueError:
        return {}
    out: dict[str, float] = {}
    if not isinstance(data, dict):
        return out
    for key, val in data.items():
        if isinstance(val, dict) and isinstance(val.get("seconds"), int | float):
            step = str(key).split(":", 1)[0]
            out[step] = out.get(step, 0.0) + float(val["seconds"])
    return out


def install(app: FastAPI, db: Engine, env: str) -> CollectorRegistry:
    """Request metrics middleware, database collector and the `/metrics` route."""
    registry = CollectorRegistry()
    requests = Counter(
        "tw_http_requests",
        "HTTP requests by route template",
        ["method", "route", "status"],
        registry=registry,
    )
    latency = Histogram(
        "tw_http_request_seconds",
        "Request latency by route template",
        ["method", "route"],
        registry=registry,
        buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
    )
    registry.register(DbCollector(db, env))

    @app.middleware("http")
    async def measure(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        t0 = time.perf_counter()
        response = await call_next(request)
        route = route_label(request)
        if route != "/metrics":
            requests.labels(request.method, route, str(response.status_code)).inc()
            latency.labels(request.method, route).observe(time.perf_counter() - t0)
        return response

    @app.get("/metrics", include_in_schema=False, dependencies=[Depends(local_only)])
    def metrics() -> Response:
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    return registry
