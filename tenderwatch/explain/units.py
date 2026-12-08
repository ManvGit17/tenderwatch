"""Explanation units and their evidence packets, read from the score, flag and graph tables.

Used by the batch run (all high-tier units) and by the console API (one unit at a time, through
`explain.store`). Only reads; imports nothing that talks to a model.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

from tenderwatch.explain.evidence import (
    FiredFlag,
    GraphFacts,
    Packet,
    Reason,
    supplier_packet,
    tender_packet,
)
from tenderwatch.explain.template import TEMPLATE_VERSION
from tenderwatch.explain.validate import VALIDATOR_VERSION
from tenderwatch.graph.indicators import G03_MIN_SCORE

TEMPLATE_MODEL = "template"


@dataclass(frozen=True)
class Unit:
    kind: str  # tender | supplier
    unit_id: str
    packet: Packet


def template_hash() -> str:
    return hashlib.sha256(f"template{TEMPLATE_VERSION}/{VALIDATOR_VERSION}".encode()).hexdigest()[
        :16
    ]


def _weights(conn: Connection) -> dict[str, float]:
    return {
        str(f): float(w) for f, w in conn.execute(text("select flag_id, weight from score_weights"))
    }


def tender_units(conn: Connection, limit: int = 0, ocid: str | None = None) -> list[Unit]:
    """High-tier tenders by rule score then ocid; only `ocid` when given."""
    weights = _weights(conn)
    params: dict[str, Any] = {"ocid": ocid}
    rows = conn.execute(
        text(
            "select ocid, rule_score, coverage, tier from tender_scores where tier = 'high' "
            "and (cast(:ocid as text) is null or ocid = :ocid) order by rule_score desc, ocid"
        ),
        params,
    ).all()
    if limit:
        rows = rows[:limit]
    fired: dict[str, list[FiredFlag]] = defaultdict(list)
    for o, fid, evidence in conn.execute(
        text(
            "select f.ocid, f.flag_id, f.evidence from ("
            " select ocid, flag_id, status, evidence from tender_flags"
            " union all select ocid, flag_id, status, evidence from tender_graph_flags) f "
            "join tender_scores s using (ocid) where s.tier = 'high' and f.status = 'fired' "
            "and (cast(:ocid as text) is null or s.ocid = :ocid)"
        ),
        params,
    ):
        fired[str(o)].append(FiredFlag(str(fid), evidence))
    return [
        Unit(
            "tender",
            str(o),
            tender_packet(float(score), float(cov), str(tier), fired[str(o)], weights),
        )
        for o, score, cov, tier in rows
    ]


def supplier_units(conn: Connection, limit: int = 0, entity_id: int | None = None) -> list[Unit]:
    """High-tier suppliers (basis = wins) by rule score, entity id; only `entity_id` if given."""
    weights = _weights(conn)
    p: dict[str, Any] = {"e": entity_id, "m": G03_MIN_SCORE}
    rows = conn.execute(
        text(
            "select entity_id, rule_score, n_tenders, share_fired, tier, reasons_rule "
            "from entity_scores where tier = 'high' and basis = 'wins' "
            "and (cast(:e as bigint) is null or entity_id = :e) "
            "order by rule_score desc, entity_id"
        ),
        p,
    ).all()
    if limit:
        rows = rows[:limit]
    excl = {
        int(e): (int(n), s)
        for e, n, s in conn.execute(
            text(
                "select entity_id, n_wins, exclusive_share from graph_entities "
                "where exclusive_buyer_id is not null "
                "and (cast(:e as bigint) is null or entity_id = :e)"
            ),
            p,
        )
    }
    overlap = {
        int(e): int(n)
        for e, n in conn.execute(
            text(
                "select entity_id, consortium_overlap from graph_entities "
                "where consortium_overlap > 0 and (cast(:e as bigint) is null or entity_id = :e)"
            ),
            p,
        )
    }
    losers = {
        int(e): (int(n), float(m))
        for e, n, m in conn.execute(
            text(
                "select loser_entity_id, count(*), max(loser_score) from graph_pairs "
                "where loser_score >= :m "
                "and (cast(:e as bigint) is null or loser_entity_id = :e) group by 1"
            ),
            p,
        )
    }
    rotation = {
        int(e): int(n)
        for e, n in conn.execute(
            text(
                "select m.entity_id, count(*) from graph_cluster_members m "
                "join graph_clusters c using (cluster_id) where c.rotation_flag "
                "and (cast(:e as bigint) is null or m.entity_id = :e) group by 1"
            ),
            p,
        )
    }
    out = []
    for e, score, n, share, tier, reasons_json in rows:
        e = int(e)
        reasons = [
            Reason(str(r["flag"]), int(r["n_fired"]), int(r["n_tenders"]))
            for r in json.loads(reasons_json or "[]")
        ]
        ex = excl.get(e)
        lo = losers.get(e)
        graph = GraphFacts(
            exclusive_wins=ex[0] if ex else None,
            exclusive_share=ex[1] if ex else None,
            consortium_overlap=overlap.get(e, 0),
            loser_pairs=lo[0] if lo else 0,
            loser_best=lo[1] if lo else None,
            rotation_groups=rotation.get(e, 0),
        )
        packet = supplier_packet(
            float(score), int(n), float(share or 0.0), str(tier), reasons, graph, weights
        )
        out.append(Unit("supplier", str(e), packet))
    return out


def unit_for(conn: Connection, kind: str, unit_id: str) -> Unit | None:
    """The one high-tier unit `unit_id` of `kind`, or None if it is not high tier."""
    if kind == "tender":
        found = tender_units(conn, ocid=unit_id)
    else:
        try:
            found = supplier_units(conn, entity_id=int(unit_id))
        except ValueError:
            return None
    return found[0] if found else None
