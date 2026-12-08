"""Export analyst review decisions from the live database (make review-export; ADR 0012).

Writes `data/reports/review-labels.csv` (git-ignored, private): ocid, decision, decided_at, rule
score, tier and the fired indicator ids. No note text, no supplier identifier, no name. These
labels are kept apart from the eval labels and are **never used to tune weights** in this project
without a new pre-registered protocol (ADR). Prints counts only.
"""

from __future__ import annotations

import csv
import json
from collections import Counter

from sqlalchemy import text

from tenderwatch.live.pipeline import live_engine
from tenderwatch.settings import ROOT

OUT = ROOT / "data" / "reports" / "review-labels.csv"


def main() -> int:
    with live_engine().connect() as conn:
        rows = conn.execute(
            text(
                "select c.ocid, r.decision, r.decided_at, c.rule_score, c.tier, c.reasons "
                "from reviews r join review_cards c on c.id = r.card_id order by r.decided_at"
            )
        ).all()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ocid", "decision", "decided_at", "rule_score", "tier", "indicators"])
        for r in rows:
            flags = ";".join(str(x["flag"]) for x in json.loads(r.reasons or "[]"))
            w.writerow([r.ocid, r.decision, r.decided_at.isoformat(), r.rule_score, r.tier, flags])
    counts = Counter(str(r.decision) for r in rows)
    print(f"wrote {OUT.relative_to(ROOT).as_posix()}: {len(rows)} decisions {dict(counts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
