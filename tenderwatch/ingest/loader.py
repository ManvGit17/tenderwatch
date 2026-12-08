"""Idempotent, incremental loading of normalised processes into Postgres.

Per process:
1. If its canonical-JSON hash equals the stored `processes.content_sha256`, nothing is written
   (`unchanged`). Re-ingesting the same file therefore changes no rows at all.
2. Otherwise buyers and suppliers are upserted, the process row is upserted, all its child rows
   (tender, lots, tenderers, bids, awards, contracts, complaints) are deleted and re-inserted.
   Replacing the children as a unit keeps a re-delivered process exact without row-level diffs.

Work is committed in batches. If a batch fails, it is retried one process at a time so a single
bad record is counted as `failed` instead of sinking the batch.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import islice
from typing import Any

from sqlalchemy import Connection, Engine, Table, delete, func, select, union, update
from sqlalchemy.dialects.postgresql import insert

from tenderwatch.model.tables import (
    PROCESS_CHILD_TABLES,
    AwardSupplier,
    BidTenderer,
    Buyer,
    IngestJob,
    Process,
    Supplier,
    SupplierName,
    Tenderer,
)
from tenderwatch.normalise.dncp import ProcessBundle, SupplierKey, normalise

log = logging.getLogger(__name__)
MAX_ERRORS_KEPT = 20


@dataclass
class LoadStats:
    seen: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)

    def add_error(self, message: str) -> None:
        self.failed += 1
        if len(self.errors) < MAX_ERRORS_KEPT:
            self.errors.append(message)


def _batched(items: Iterable[Any], size: int) -> Iterator[list[Any]]:
    it = iter(items)
    while chunk := list(islice(it, size)):
        yield chunk


def _upsert_buyers(conn: Connection, bundles: list[ProcessBundle]) -> None:
    rows = {b.buyer_id: b.buyer_name for b in bundles if b.buyer_id}
    if not rows:
        return
    stmt = insert(Buyer).values([{"id": k, "name": v} for k, v in sorted(rows.items())])
    stmt = stmt.on_conflict_do_update(
        index_elements=[Buyer.id], set_={"name": func.coalesce(stmt.excluded.name, Buyer.name)}
    )
    conn.execute(stmt)


def _upsert_suppliers(conn: Connection, bundles: list[ProcessBundle]) -> dict[SupplierKey, int]:
    merged: dict[SupplierKey, dict[str, Any]] = {}
    names: set[tuple[SupplierKey, str, str]] = set()
    for b in bundles:
        for key, s in b.suppliers.items():
            row = merged.setdefault(
                key,
                {
                    "scheme": key.scheme,
                    "identifier": key.identifier,
                    "latest_name": None,
                    "legal_entity_type": None,
                    "is_natural_person": False,
                    "is_consortium": False,
                },
            )
            row["latest_name"] = s.name or row["latest_name"]
            row["legal_entity_type"] = s.legal_entity_type or row["legal_entity_type"]
            row["is_natural_person"] = row["is_natural_person"] or s.is_natural_person
            row["is_consortium"] = row["is_consortium"] or s.is_consortium
            if s.name:
                names.add((key, s.name, b.ocid))
    if not merged:
        return {}
    base = insert(Supplier).values([merged[k] for k in sorted(merged)])
    ex = base.excluded
    upsert = base.on_conflict_do_update(
        constraint="uq_suppliers_key",
        set_={
            "latest_name": func.coalesce(ex.latest_name, Supplier.latest_name),
            "legal_entity_type": func.coalesce(ex.legal_entity_type, Supplier.legal_entity_type),
            "is_natural_person": Supplier.is_natural_person | ex.is_natural_person,
            "is_consortium": Supplier.is_consortium | ex.is_consortium,
            "last_seen": func.now(),
        },
    ).returning(Supplier.id, Supplier.scheme, Supplier.identifier)
    ids = {SupplierKey(r.scheme, r.identifier): r.id for r in conn.execute(upsert)}
    first_by_name: dict[tuple[SupplierKey, str], str] = {}
    for key, name, ocid in sorted(names):
        first_by_name.setdefault((key, name), ocid)
    if first_by_name:
        conn.execute(
            insert(SupplierName)
            .values(
                [
                    {"supplier_id": ids[key], "name": name, "ocid_first_seen": ocid}
                    for (key, name), ocid in first_by_name.items()
                ]
            )
            .on_conflict_do_nothing()
        )
    return ids


_T = {t.name: t for t in PROCESS_CHILD_TABLES}


def _child_rows(b: ProcessBundle, ids: dict[SupplierKey, int]) -> dict[Table, list[dict[str, Any]]]:
    rows: dict[Table, list[dict[str, Any]]] = {t: [] for t in PROCESS_CHILD_TABLES}
    if b.tender is not None:
        rows[_T["tenders"]].append({"ocid": b.ocid, **b.tender.model_dump()})
    rows[_T["lots"]] = [{"ocid": b.ocid, **lot.model_dump()} for lot in b.lots]
    rows[_T["tenderers"]] = [{"ocid": b.ocid, "supplier_id": ids[k]} for k in b.tenderers]
    for bid in b.bids:
        rows[_T["bids"]].append({"ocid": b.ocid, **bid.model_dump(exclude={"tenderers"})})
        rows[_T["bid_tenderers"]] += [
            {"ocid": b.ocid, "bid_id": bid.bid_id, "supplier_id": ids[k]} for k in bid.tenderers
        ]
    for award in b.awards:
        rows[_T["awards"]].append({"ocid": b.ocid, **award.model_dump(exclude={"suppliers"})})
        rows[_T["award_suppliers"]] += [
            {"ocid": b.ocid, "award_id": award.award_id, "supplier_id": ids[k]}
            for k in award.suppliers
        ]
    rows[_T["contracts"]] = [{"ocid": b.ocid, **c.model_dump()} for c in b.contracts]
    rows[_T["complaints"]] = [{"ocid": b.ocid, **c.model_dump()} for c in b.complaints]
    return rows


# Insert order: parents before children (reverse of the delete order).
_INSERT_ORDER = tuple(reversed(PROCESS_CHILD_TABLES))


def _write(conn: Connection, bundles: list[ProcessBundle], source_key: str) -> None:
    """Write changed bundles in the current transaction."""
    if not bundles:
        return
    _upsert_buyers(conn, bundles)
    ids = _upsert_suppliers(conn, bundles)
    now = datetime.now(UTC)
    proc = insert(Process).values(
        [
            {
                "ocid": b.ocid,
                "release_id": b.release_id,
                "release_date": b.release_date,
                "content_sha256": b.content_sha256,
                "source_key": source_key,
                "ingested_at": now,
            }
            for b in bundles
        ]
    )
    conn.execute(
        proc.on_conflict_do_update(
            index_elements=[Process.ocid],
            set_={
                "release_id": proc.excluded.release_id,
                "release_date": proc.excluded.release_date,
                "content_sha256": proc.excluded.content_sha256,
                "source_key": proc.excluded.source_key,
                "ingested_at": proc.excluded.ingested_at,
            },
        )
    )
    ocids = [b.ocid for b in bundles]
    for table in PROCESS_CHILD_TABLES:
        conn.execute(delete(table).where(table.c.ocid.in_(ocids)))
    per_table: dict[Table, list[dict[str, Any]]] = {t: [] for t in PROCESS_CHILD_TABLES}
    for b in bundles:
        for table, rows in _child_rows(b, ids).items():
            per_table[table] += rows
    for table in _INSERT_ORDER:
        if per_table[table]:
            conn.execute(insert(table), per_table[table])


def _existing_hashes(conn: Connection, ocids: list[str]) -> dict[str, str]:
    result = conn.execute(
        select(Process.ocid, Process.content_sha256).where(Process.ocid.in_(ocids))
    )
    return {r.ocid: r.content_sha256 for r in result}


def _normalised(releases: Iterable[dict[str, Any]], stats: LoadStats) -> Iterator[ProcessBundle]:
    """Normalise releases one at a time as they stream in.

    Raw releases can be large (up to ~17 MB of JSON in DNCP 2024), so only the compact bundles
    are ever held per batch — never a batch of raw releases.
    """
    for release in releases:
        stats.seen += 1
        try:
            yield normalise(release)
        except Exception as exc:  # a malformed record must not stop the load
            stats.add_error(f"normalise {release.get('ocid', '?')}: {exc}")


def _load_batch(
    engine: Engine, bundles: list[ProcessBundle], source_key: str, stats: LoadStats
) -> None:
    with engine.begin() as conn:
        existing = _existing_hashes(conn, [b.ocid for b in bundles])
    latest = {b.ocid: b for b in bundles}  # a repeated ocid in one batch: last one wins
    changed = [b for b in latest.values() if existing.get(b.ocid) != b.content_sha256]
    stats.unchanged += len(bundles) - len(changed)
    try:
        with engine.begin() as conn:
            _write(conn, changed, source_key)
        ok = changed
    except Exception:
        log.exception("batch failed; retrying records one at a time")
        ok = []
        for bundle in changed:
            try:
                with engine.begin() as conn:
                    _write(conn, [bundle], source_key)
                ok.append(bundle)
            except Exception as exc:
                stats.add_error(f"write {bundle.ocid}: {type(exc).__name__}: {exc}"[:500])
    for bundle in ok:
        if bundle.ocid in existing:
            stats.updated += 1
        else:
            stats.inserted += 1


def load_releases(
    engine: Engine,
    releases: Iterable[dict[str, Any]],
    source_key: str,
    batch_size: int = 500,
    on_progress: Callable[[LoadStats], None] | None = None,
) -> LoadStats:
    stats = LoadStats()
    for bundles in _batched(_normalised(releases, stats), batch_size):
        _load_batch(engine, bundles, source_key, stats)
        if on_progress:
            on_progress(stats)
    return stats


def prune_orphan_suppliers(engine: Engine) -> int:
    """Delete nameless suppliers that no process references any more.

    These are left behind when a normaliser fix changes how a reference resolves (e.g. a raw
    party id that now resolves to its tax ID). Named suppliers are kept even without edges:
    they are real parties of a process (role tenderer/supplier) and entity resolution needs them.
    """
    referenced = union(
        select(Tenderer.supplier_id),
        select(AwardSupplier.supplier_id),
        select(BidTenderer.supplier_id),
    )
    with engine.begin() as conn:
        result = conn.execute(
            delete(Supplier).where(Supplier.id.not_in(referenced), Supplier.latest_name.is_(None))
        )
    return result.rowcount


# ---- ingest jobs -------------------------------------------------------------------------


def create_job(engine: Engine, source_key: str) -> int:
    with engine.begin() as conn:
        job_id: int = conn.execute(
            insert(IngestJob).values(source_key=source_key, status="queued").returning(IngestJob.id)
        ).scalar_one()
    return job_id


def _update_job(engine: Engine, job_id: int, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(update(IngestJob).where(IngestJob.id == job_id).values(**values))


STALE_AFTER = timedelta(minutes=5)


def mark_stale_jobs(engine: Engine, stale_after: timedelta = STALE_AFTER) -> int:
    """Fail jobs left queued/running by a process that died (no heartbeat for `stale_after`)."""
    cutoff = datetime.now(UTC) - stale_after
    with engine.begin() as conn:
        result = conn.execute(
            update(IngestJob)
            .where(
                IngestJob.status.in_(("queued", "running")),
                func.coalesce(IngestJob.heartbeat_at, IngestJob.created_at) < cutoff,
            )
            .values(
                status="failed",
                error="interrupted: no heartbeat (process stopped)",
                finished_at=func.now(),
            )
        )
    return result.rowcount


def _stats_values(stats: LoadStats) -> dict[str, Any]:
    return {
        "heartbeat_at": datetime.now(UTC),
        "seen": stats.seen,
        "inserted": stats.inserted,
        "updated": stats.updated,
        "unchanged": stats.unchanged,
        "failed": stats.failed,
    }


def run_job(
    engine: Engine,
    job_id: int,
    source_key: str,
    releases_factory: Callable[[], Iterable[dict[str, Any]]],
    batch_size: int = 500,
) -> LoadStats:
    """Run one ingest job to completion, recording progress and outcome on its row."""
    now = datetime.now(UTC)
    _update_job(engine, job_id, status="running", started_at=now, heartbeat_at=now)
    try:
        stats = load_releases(
            engine,
            releases_factory(),
            source_key,
            batch_size=batch_size,
            on_progress=lambda s: _update_job(engine, job_id, **_stats_values(s)),
        )
        if stats.inserted or stats.updated:
            pruned = prune_orphan_suppliers(engine)
            if pruned:
                log.info("pruned %d unreferenced suppliers", pruned)
    except Exception as exc:
        _update_job(
            engine,
            job_id,
            status="failed",
            error=f"{type(exc).__name__}: {exc}"[:2000],
            finished_at=datetime.now(UTC),
        )
        raise
    _update_job(
        engine,
        job_id,
        status="succeeded",
        error="\n".join(stats.errors) or None,
        finished_at=datetime.now(UTC),
        **_stats_values(stats),
    )
    return stats
