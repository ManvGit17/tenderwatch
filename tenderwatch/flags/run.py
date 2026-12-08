"""Evaluate every per-tender flag over the loaded data and rebuild `tender_flags`.

`python -m tenderwatch.flags.run` (make flags). One transaction; the result depends only on the
loaded processes and entity resolution, so a rerun yields identical rows. Run `make resolve`
first: T09 counts wins per resolved entity.
"""

from __future__ import annotations

import argparse
import hashlib
from collections import Counter

from sqlalchemy import Engine, insert, text

from tenderwatch.db import get_engine
from tenderwatch.flags.facts import load_facts
from tenderwatch.flags.rules import RULES, evaluate
from tenderwatch.model.tables import TenderFlag

BATCH = 5_000


def rebuild(engine: Engine) -> Counter[tuple[str, str]]:
    """Recompute all flags; returns counts by (flag id, status)."""
    with engine.begin() as conn:
        facts = load_facts(conn)
        results = evaluate(facts)
        conn.execute(text("delete from tender_flags"))
        rows = [
            {
                "ocid": ocid,
                "flag_id": fid,
                "status": r.status,
                "value": r.value,
                "threshold": r.threshold,
                "evidence": r.evidence,
            }
            for ocid in sorted(results)
            for fid, r in results[ocid].items()
        ]
        for i in range(0, len(rows), BATCH):
            conn.execute(insert(TenderFlag), rows[i : i + BATCH])
    return Counter((str(row["flag_id"]), str(row["status"])) for row in rows)


def fingerprint(engine: Engine) -> str:
    digest = hashlib.sha256()
    with engine.connect() as conn:
        for row in conn.execute(text("select * from tender_flags order by ocid, flag_id")):
            digest.update(repr(tuple(row)).encode())
    return digest.hexdigest()[:16]


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    engine = get_engine()
    counts = rebuild(engine)
    print(f"{'flag':5} {'fired':>7} {'clear':>7} {'na':>7}")
    for fid in RULES:
        print(
            f"{fid:5} {counts[(fid, 'fired')]:>7,} {counts[(fid, 'clear')]:>7,} "
            f"{counts[(fid, 'na')]:>7,}"
        )
    print(f"fingerprint tender_flags {fingerprint(engine)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
