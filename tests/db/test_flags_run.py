from __future__ import annotations

from sqlalchemy import Engine, text

from tenderwatch.entities.resolve import rebuild as resolve
from tenderwatch.flags.run import fingerprint, rebuild
from tenderwatch.ingest.loader import load_releases
from tests.releases import release


def test_flags_rebuild_is_idempotent_and_complete(engine: Engine) -> None:
    load_releases(engine, [release("ocds-test-flags-1")], source_key="test-flags")
    resolve(engine, {})
    counts = rebuild(engine)
    first = fingerprint(engine)
    rebuild(engine)
    assert fingerprint(engine) == first
    with engine.connect() as conn:
        n_processes = conn.execute(text("select count(*) from processes")).scalar_one()
        n_rows = conn.execute(text("select count(*) from tender_flags")).scalar_one()
        statuses = set(conn.execute(text("select distinct status from tender_flags")).scalars())
    assert n_rows == 9 * n_processes == sum(counts.values())
    assert statuses <= {"fired", "clear", "na"}
