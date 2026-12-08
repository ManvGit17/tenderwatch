"""Scan the running console API for supplier names and person tax IDs (make console-privacy).

Requests every high-tier tender, every high-tier supplier and its graph, and the first page of each
list, then searches all response bodies (accents and case ignored, whole words) for every known
supplier name of at least 10 characters and for every natural-person RUC. Prints counts only; no
name, title or identifier is printed. Exit status 1 if anything is found.
"""

from __future__ import annotations

import os
import re
import sys
from urllib.parse import quote

import httpx
from sqlalchemy import text

from tenderwatch.api.display import fold
from tenderwatch.db import get_engine

MIN_NAME = 10


def main() -> int:
    with get_engine().connect() as conn:
        names = {
            fold(str(n)).strip()
            for (n,) in conn.execute(
                text(
                    "select name from supplier_names union "
                    "select latest_name from suppliers where latest_name is not null"
                )
            )
            if n and len(str(n).strip()) >= MIN_NAME
        }
        person_rucs = [
            str(r)
            for (r,) in conn.execute(
                text("select identifier from suppliers where is_natural_person")
            )
        ]
        ocids = [
            str(o)
            for (o,) in conn.execute(
                text("select ocid from tender_scores where tier = 'high' order by ocid")
            )
        ]
        entities = [
            int(e)
            for (e,) in conn.execute(
                text("select entity_id from entity_scores where tier = 'high' and basis = 'wins'")
            )
        ]
    base = f"http://127.0.0.1:{os.environ.get('API_PORT', '8000')}"
    paths = [f"/v1/tenders/{quote(o, safe='')}" for o in ocids]
    paths += [p for e in entities for p in (f"/v1/suppliers/{e}", f"/v1/suppliers/{e}/graph")]
    paths += [
        "/v1/meta",
        "/v1/buyers?limit=100",
        "/v1/tenders?limit=100",
        "/v1/suppliers?limit=100",
    ]
    bodies = []
    with httpx.Client(base_url=base, timeout=60) as client:
        for p in paths:
            r = client.get(p)
            if r.status_code != 200:
                print(f"HTTP {r.status_code} for one request", file=sys.stderr)
                return 1
            bodies.append(r.text)
    blob = fold("\n".join(bodies))
    alts = sorted((re.escape(n) for n in names), key=len, reverse=True)
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(alts) + r")(?!\w)")
    name_hits = {m.group(0) for m in pattern.finditer(blob)}
    ruc_hits = sum(1 for r in person_rucs if r in blob)
    print(
        f"responses {len(bodies):,} ({len(ocids):,} tenders, {len(entities):,} suppliers + graphs, "
        f"4 lists); supplier names checked {len(names):,}; natural-person RUCs checked "
        f"{len(person_rucs):,}; names found {len(name_hits)}; person RUCs found {ruc_hits}"
    )
    return 1 if name_hits or ruc_hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
