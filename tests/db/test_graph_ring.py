"""End to end: a planted bid-rotation ring goes through ingest -> resolve -> graph and is found.

Synthetic market, synthetic tax IDs: firms R1-R4 take turns winning 40 processes from one buyer,
cover firm C bids on every one and never wins, and two outsiders from a pool of 30 join each
process. A separate process has a consortium bidding against one of its own member firms.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

from tenderwatch.entities.resolve import rebuild as resolve
from tenderwatch.graph.run import fingerprint, rebuild
from tenderwatch.ingest.loader import load_releases
from tests.releases import party, release

RING = [f"8000010{i}-1" for i in range(1, 5)]
COVER = "80000105-1"
OUTSIDERS = [f"800002{i:02d}-1" for i in range(30)]
CONSORTIUM, MEMBER, OTHER_MEMBER = "80000909-1", "80000901-1", "80000902-1"
T0 = datetime(2024, 1, 2, 10, tzinfo=UTC)


def _process(i: int, buyer: str, bidders: list[str], winner: str) -> dict[str, Any]:
    published = (T0 + timedelta(days=i)).isoformat()
    tag = f"ocds-test-ring-{i:03d}"
    return release(
        tag,
        buyer={"id": buyer, "name": "Entidad Ficticia"},
        parties=[
            {"id": buyer, "name": "Entidad Ficticia", "roles": ["buyer"]},
            *(
                party(
                    ruc,
                    ["tenderer", "supplier"] if ruc == winner else ["tenderer"],
                    f"EMPRESA {ruc}",
                    "Consorcio" if ruc == CONSORTIUM else "S.A.",
                )
                for ruc in bidders
            ),
        ],
        tender={
            "id": f"T-{i}",
            "title": "Provision de insumos",
            "status": "complete",
            "procurementMethod": "open",
            "procurementMethodDetails": "Concurso de Ofertas",
            "mainProcurementCategory": "goods",
            "value": {"amount": 1_000_000, "currency": "PYG"},
            "datePublished": published,
            "numberOfTenderers": len(bidders),
            "tenderers": [{"id": f"PY-RUC-{ruc}"} for ruc in bidders],
        },
        bids={"details": []},
        awards=[
            {
                "id": "A1",
                "status": "active",
                "date": published,
                "value": {"amount": 900_000, "currency": "PYG"},
                "suppliers": [{"id": f"PY-RUC-{winner}"}],
            }
        ],
        contracts=[],
        complaints=[],
    )


def _market() -> list[dict[str, Any]]:
    rng = random.Random(11)
    out = []
    for i in range(40):
        bidders = [*RING, COVER, *rng.sample(OUTSIDERS, 2)]
        out.append(_process(i, "DNCP-SICP-CODE-RING", bidders, RING[i % 4]))
    out.append(_process(99, "DNCP-SICP-CODE-OTHER", [CONSORTIUM, MEMBER], CONSORTIUM))
    return out


def test_planted_ring_is_found_end_to_end(db: Engine) -> None:
    load_releases(db, _market(), source_key="test-graph-ring")
    resolve(db, {CONSORTIUM: frozenset({MEMBER, OTHER_MEMBER})})
    rebuild(db)
    first = fingerprint(db)
    rebuild(db)
    assert fingerprint(db) == first

    with db.connect() as conn:
        eid = {
            str(ident): int(e)
            for ident, e in conn.execute(
                text(
                    "select s.identifier, es.entity_id from suppliers s "
                    "join entity_suppliers es on es.supplier_id = s.id"
                )
            )
        }
        top = conn.execute(
            text("select cluster_id, rotation_flag from graph_clusters where rank = 1")
        ).one()
        members = set(
            conn.execute(
                text("select entity_id from graph_cluster_members where cluster_id = :c"),
                {"c": top.cluster_id},
            ).scalars()
        )
        losers = conn.execute(
            text(
                "select loser_entity_id, loser_score from graph_pairs "
                "where loser_score is not null order by loser_score desc limit 4"
            )
        ).all()
        exclusive = set(
            conn.execute(
                text("select entity_id from graph_entities where exclusive_buyer_id is not null")
            ).scalars()
        )
        overlap = (
            conn.execute(text("select entity_id from graph_entities where consortium_overlap > 0"))
            .scalars()
            .all()
        )

    ring = {eid[r] for r in RING}
    assert top.rotation_flag  # G02: ranked first and flagged
    assert ring | {eid[COVER]} <= members and len(members) <= 12
    assert all(e == eid[COVER] and s >= 2 for e, s in losers)  # G03: cover firm on top
    assert ring <= exclusive  # G04: every ring win comes from one buyer
    assert overlap == [eid[CONSORTIUM]]  # G05
