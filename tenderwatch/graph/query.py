"""'This supplier's co-bidders': who bid on the same processes as an entity, and who won.

`python -m tenderwatch.graph.query <entity_id>` (make cobidders ENTITY=<id>). Natural persons are
printed masked (docs/ethics.md); companies and consortia by tax ID, never by name.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from tenderwatch.db import get_engine
from tenderwatch.graph.build import BidGraph, load_graph
from tenderwatch.privacy import display_identifier


@dataclass(frozen=True)
class CoBidder:
    entity_id: int
    shared: int  # processes both bid on
    their_wins: int  # of those, processes the co-bidder won
    my_wins: int  # of those, processes the queried entity won


def co_bidders(g: BidGraph, entity_id: int) -> list[CoBidder]:
    """Co-bidders of `entity_id`, most shared processes first."""
    if entity_id not in g.cobid:
        return []
    mine = [p for p in g.processes.values() if entity_id in p.bidders]
    out = []
    for other in g.cobid.neighbors(entity_id):
        shared = [p for p in mine if other in p.bidders]
        out.append(
            CoBidder(
                other,
                len(shared),
                sum(other in p.winners for p in shared),
                sum(entity_id in p.winners for p in shared),
            )
        )
    assert all(c.shared == g.cobid[entity_id][c.entity_id]["weight"] for c in out)
    return sorted(out, key=lambda c: (-c.shared, c.entity_id))


def label(g: BidGraph, entity_id: int) -> str:
    info = g.entities[entity_id]
    shown = display_identifier(info.identifier, is_natural_person=info.is_natural_person)
    return f"{info.kind}:{shown}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entity_id", type=int)
    parser.add_argument("--top", type=int, default=20)
    args = parser.parse_args()
    with get_engine().connect() as conn:
        g = load_graph(conn)
    rows = co_bidders(g, args.entity_id)
    print(f"{label(g, args.entity_id)}: {len(rows)} co-bidders")
    print(f"{'co-bidder':28} {'shared':>6} {'they won':>8} {'it won':>6}")
    for c in rows[: args.top]:
        print(f"{label(g, c.entity_id):28} {c.shared:>6} {c.their_wins:>8} {c.my_wins:>6}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
