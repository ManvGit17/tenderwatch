from __future__ import annotations

from sqlalchemy import Engine, text

from tenderwatch.ingest.loader import create_job, load_releases, mark_stale_jobs, run_job
from tenderwatch.ingest.reconcile import count_db, count_source
from tests.releases import party, release

TABLES = (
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


def snapshot(engine: Engine) -> dict[str, object]:
    with engine.connect() as conn:
        counts = {t: conn.execute(text(f"select count(*) from {t}")).scalar_one() for t in TABLES}
        counts["max_ingested_at"] = conn.execute(
            text("select max(ingested_at) from processes")
        ).scalar_one()
        counts["max_last_seen"] = conn.execute(
            text("select max(last_seen) from suppliers")
        ).scalar_one()
    return counts


def fixture_releases() -> list[dict[str, object]]:
    return [release("ocds-test-0001"), release("ocds-test-0002", awards=[])]


def test_load_counts_match_independent_recount(db: Engine) -> None:
    stats = load_releases(db, fixture_releases(), "test-src", batch_size=1)
    assert (stats.seen, stats.inserted, stats.failed) == (2, 2, 0)
    src, got = count_source(fixture_releases()), count_db(db, "test-src")
    for key in ("processes", "tenderers", "awards", "award_suppliers", "lots", "bids", "suppliers"):
        assert got[key] == src[key], key


def test_reingest_changes_nothing(db: Engine) -> None:
    load_releases(db, fixture_releases(), "test-src")
    before = snapshot(db)
    stats = load_releases(db, fixture_releases(), "test-src")
    assert (stats.unchanged, stats.inserted, stats.updated) == (2, 0, 0)
    assert snapshot(db) == before


def test_changed_release_replaces_its_children_only(db: Engine) -> None:
    load_releases(db, fixture_releases(), "test-src")
    changed = release(
        "ocds-test-0001",
        awards=[{"id": "A9", "status": "active", "suppliers": [{"id": "PY-RUC-80000009-9"}]}],
    )
    stats = load_releases(db, [changed, release("ocds-test-0002", awards=[])], "test-src")
    assert (stats.updated, stats.unchanged) == (1, 1)
    with db.connect() as conn:
        awards = conn.execute(text("select ocid, award_id from awards order by 1, 2")).all()
    assert [tuple(r) for r in awards] == [("ocds-test-0001", "A9")]


def test_supplier_is_one_row_across_processes_and_keeps_name_variants(db: Engine) -> None:
    renamed = release("ocds-test-0002")
    renamed["parties"][1] = party("80000001-1", ["tenderer", "supplier"], "EMPRESA UNO SA")
    load_releases(db, [release("ocds-test-0001"), renamed], "test-src")
    with db.connect() as conn:
        n = conn.execute(
            text("select count(*) from suppliers where identifier = '80000001-1'")
        ).scalar_one()
        names = conn.execute(
            text(
                "select count(*) from supplier_names n join suppliers s on s.id = n.supplier_id "
                "where s.identifier = '80000001-1'"
            )
        ).scalar_one()
        person = conn.execute(
            text("select is_natural_person from suppliers where identifier = '1234567-8'")
        ).scalar_one()
    assert (n, names, person) == (1, 2, True)


def test_bad_record_is_counted_not_fatal(db: Engine) -> None:
    stats = load_releases(db, [release("ocds-test-0001"), {"tender": {}}], "test-src")
    assert (stats.inserted, stats.failed) == (1, 1)
    assert "ocid" in stats.errors[0]


def test_job_lifecycle_and_stale_recovery(db: Engine) -> None:
    job = create_job(db, "test-src")
    run_job(db, job, "test-src", fixture_releases)
    stale = create_job(db, "test-src")
    with db.begin() as conn:
        conn.execute(
            text(
                "update ingest_jobs set status = 'running', "
                "created_at = now() - interval '1 hour' where id = :i"
            ),
            {"i": stale},
        )
    assert mark_stale_jobs(db) == 1
    with db.connect() as conn:
        rows: dict[int, str] = dict(conn.execute(text("select id, status from ingest_jobs")).all())
    assert rows == {job: "succeeded", stale: "failed"}
