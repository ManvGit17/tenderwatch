"""Build the graph, compute G01-G05 and ranked clusters, and rebuild the graph_* tables.

`python -m tenderwatch.graph.run` (make graph). Run `make resolve` first: nodes are entities.
One transaction; seeded community detection and null model, so a rerun yields identical rows.
"""

from __future__ import annotations

import argparse
import hashlib
import time
from typing import Any

from sqlalchemy import Engine, insert, text

from tenderwatch.db import get_engine
from tenderwatch.graph.build import load_graph
from tenderwatch.graph.indicators import (
    G03_MIN_SCORE,
    buyer_concentration,
    entity_stats,
    pair_stats,
    rank_clusters,
)
from tenderwatch.model.tables import (
    GraphBuyer,
    GraphCluster,
    GraphClusterMember,
    GraphEntity,
    GraphPair,
)

TABLES = {
    "graph_buyers": "buyer_id",
    "graph_pairs": "a_entity_id, b_entity_id",
    "graph_entities": "entity_id",
    "graph_clusters": "cluster_id",
    "graph_cluster_members": "cluster_id, entity_id",
}


def _insert(conn: Any, table: Any, rows: list[dict[str, Any]]) -> None:
    for i in range(0, len(rows), 5_000):
        conn.execute(insert(table), rows[i : i + 5_000])


def rebuild(engine: Engine) -> dict[str, int]:
    with engine.begin() as conn:
        g = load_graph(conn)
        buyers = buyer_concentration(g)
        pairs = pair_stats(g)
        ents = entity_stats(g)
        ranked = rank_clusters(g, pairs, ents)
        for t in ("graph_cluster_members", "graph_clusters", *TABLES):
            conn.execute(text(f"delete from {t}"))  # noqa: S608 - fixed names
        _insert(
            conn,
            GraphBuyer,
            [
                {
                    "buyer_id": b.buyer_id,
                    "n_awarded": b.n_awarded,
                    "hhi": b.hhi,
                    "top_entity_id": b.top_entity_id,
                    "top_share": b.top_share,
                }
                for b in buyers
            ],
        )
        _insert(
            conn,
            GraphPair,
            [
                {
                    "a_entity_id": s.a,
                    "b_entity_id": s.b,
                    "n_cobid": s.n_cobid,
                    "a_wins": s.a_wins,
                    "b_wins": s.b_wins,
                    "loser_entity_id": s.loser,
                    "loser_score": s.loser_score,
                    "loser_win_rate_elsewhere": s.loser_win_rate_elsewhere,
                }
                for _, s in sorted(pairs.items())
            ],
        )
        _insert(
            conn,
            GraphEntity,
            [
                {
                    "entity_id": e.entity_id,
                    "n_bids": e.n_bids,
                    "n_wins": e.n_wins,
                    "n_buyers_won": e.n_buyers_won,
                    "exclusive_buyer_id": e.exclusive_buyer_id,
                    "exclusive_share": e.exclusive_share,
                    "consortium_overlap": e.consortium_overlap,
                }
                for e in ents
            ],
        )
        _insert(
            conn,
            GraphCluster,
            [
                {
                    "cluster_id": c.cluster_id,
                    "n_members": len(c.members),
                    "n_shared_processes": c.rotation.n_shared,
                    "group_win_share": c.rotation.group_win_share,
                    "null_p_share": c.rotation.null_p_share,
                    "repeat_wins": c.rotation.repeat_wins,
                    "null_p_alternation": c.rotation.null_p_alternation,
                    "rotation_flag": c.rotation.flagged,
                    "n_loser_pairs": c.n_loser_pairs,
                    "n_consortium_overlaps": c.n_consortium_overlaps,
                    "awarded_pyg": c.awarded_pyg,
                    "rank": c.rank,
                }
                for c in ranked
            ],
        )
        _insert(
            conn,
            GraphClusterMember,
            [{"cluster_id": c.cluster_id, "entity_id": e} for c in ranked for e in c.members],
        )
    return {
        "processes": len(g.processes),
        "entities": g.cobid.number_of_nodes(),
        "cobid_edges": g.cobid.number_of_edges(),
        "buyers_with_hhi": sum(1 for b in buyers if b.hhi is not None),
        "pairs": len(pairs),
        "g03_pairs": sum(1 for s in pairs.values() if (s.loser_score or 0) >= G03_MIN_SCORE),
        "g04_entities": sum(1 for e in ents if e.exclusive_buyer_id),
        "g05_consortia": sum(1 for e in ents if e.consortium_overlap),
        "clusters": len(ranked),
        "g02_clusters": sum(1 for c in ranked if c.rotation.flagged),
    }


def fingerprint(engine: Engine) -> dict[str, str]:
    out = {}
    with engine.connect() as conn:
        for t, order in TABLES.items():
            digest = hashlib.sha256()
            for row in conn.execute(text(f"select * from {t} order by {order}")):  # noqa: S608
                digest.update(repr(tuple(row)).encode())
            out[t] = digest.hexdigest()[:16]
    return out


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    engine = get_engine()
    start = time.monotonic()
    counts = rebuild(engine)
    for k, v in counts.items():
        print(f"{k:18} {v:>8,}")
    for t, h in fingerprint(engine).items():
        print(f"fingerprint {t:22} {h}")
    print(f"took {time.monotonic() - start:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
