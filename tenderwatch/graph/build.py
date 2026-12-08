"""Build the bidding graph over resolved entities (ADR 0005, ADR 0007).

Nodes are entities, not supplier keys, so a merged consortium is one node. A process's bidders are
its `tenderers` plus any active-award winner (a winner bid even when the bidder list is missing).
Award value in PYG is split equally between a process's co-winners on each award.
Complaints and cancellations are not read: they are evaluation labels (ADR 0003).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from itertools import combinations

import networkx as nx
from sqlalchemy import Connection, text


@dataclass(frozen=True)
class Proc:
    ocid: str
    buyer_id: str | None
    date: datetime | None
    bidders: frozenset[int]
    winners: frozenset[int]


@dataclass(frozen=True)
class EntityInfo:
    kind: str
    identifier: str  # of the entity's lowest supplier id (its canonical key)
    is_natural_person: bool


@dataclass
class BidGraph:
    processes: dict[str, Proc]
    entities: dict[int, EntityInfo]
    awarded_pyg: dict[tuple[str, int], Decimal]  # (ocid, entity) -> PYG won
    consortium_members: dict[int, frozenset[int]]  # consortium entity -> member entities
    cobid: nx.Graph[int] = field(default_factory=nx.Graph)  # weight = shared processes


def cobid_graph(processes: dict[str, Proc]) -> nx.Graph[int]:
    """Entity co-bid projection, built in sorted order so community detection is reproducible."""
    weights: dict[tuple[int, int], int] = defaultdict(int)
    for p in processes.values():
        for a, b in combinations(sorted(p.bidders), 2):
            weights[(a, b)] += 1
    g: nx.Graph[int] = nx.Graph()
    g.add_nodes_from(sorted({e for p in processes.values() for e in p.bidders}))
    g.add_weighted_edges_from((a, b, w) for (a, b), w in sorted(weights.items()))
    return g


def assemble(
    processes: dict[str, Proc],
    entities: dict[int, EntityInfo],
    awarded_pyg: dict[tuple[str, int], Decimal] | None = None,
    consortium_members: dict[int, frozenset[int]] | None = None,
) -> BidGraph:
    return BidGraph(
        processes=processes,
        entities=entities,
        awarded_pyg=awarded_pyg or {},
        consortium_members=consortium_members or {},
        cobid=cobid_graph(processes),
    )


def load_graph(conn: Connection) -> BidGraph:
    entity_of: dict[int, int] = {
        int(s): int(e)
        for s, e in conn.execute(text("select supplier_id, entity_id from entity_suppliers"))
    }
    entities = {
        int(eid): EntityInfo(str(kind), str(ident), bool(person))
        for eid, kind, ident, person in conn.execute(
            text(
                "select e.id, e.kind, s.identifier, s.is_natural_person "
                "from entities e join suppliers s on s.id = e.id"
            )
        )
    }
    bidders: dict[str, set[int]] = defaultdict(set)
    for ocid, sid in conn.execute(text("select ocid, supplier_id from tenderers")):
        bidders[ocid].add(int(entity_of[sid]))
    winners: dict[str, set[int]] = defaultdict(set)
    award_winners: dict[tuple[str, str], set[int]] = defaultdict(set)
    for ocid, award_id, sid in conn.execute(
        text(
            "select s.ocid, s.award_id, s.supplier_id from award_suppliers s "
            "join awards a using (ocid, award_id) where a.status = 'active'"
        )
    ):
        e = int(entity_of[sid])
        winners[ocid].add(e)
        award_winners[(ocid, award_id)].add(e)
    awarded: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
    for ocid, award_id, value in conn.execute(
        text(
            "select ocid, award_id, value_amount from awards "
            "where status = 'active' and currency = 'PYG' and value_amount > 0"
        )
    ):
        ws = award_winners.get((ocid, award_id))
        if ws:
            for e in ws:
                awarded[(ocid, e)] += Decimal(value) / len(ws)
    processes = {}
    for ocid, buyer_id, published in conn.execute(
        text("select ocid, buyer_id, date_published from tenders order by ocid")
    ):
        bs = bidders.get(ocid, set()) | winners.get(ocid, set())
        if bs:
            processes[ocid] = Proc(
                ocid, buyer_id, published, frozenset(bs), frozenset(winners.get(ocid, set()))
            )
    members: dict[int, set[int]] = defaultdict(set)
    for cons, member in conn.execute(
        text(
            "select consortium_supplier_id, member_supplier_id from consortium_members "
            "where member_supplier_id is not null"
        )
    ):
        c, m = int(entity_of[cons]), int(entity_of[member])
        if c != m:
            members[c].add(m)
    return assemble(
        processes, entities, dict(awarded), {c: frozenset(ms) for c, ms in members.items()}
    )
