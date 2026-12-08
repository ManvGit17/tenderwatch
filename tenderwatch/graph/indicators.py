"""Cross-tender collusion indicators over the bidding graph (definitions: docs/redflags.md).

- G01 win concentration: HHI of each buyer's awarded PYG value across winning entities.
- G02 bid rotation: per co-bidding cluster, a null model asks whether members win more often than
  chance against outsiders (group win share) and take turns more than chance (fewer consecutive
  repeat wins). The null keeps every process's bidder set and number of winners and draws the
  winners at random, so busy firms and many-bidder tenders are accounted for.
- G03 consistent loser: for a pair that bid together, the chance the never-winning side would lose
  every shared process if winners were random among bidders.
- G04 exclusivity: an entity that won ≥ 3 processes, all from one buyer.
- G05 member vs own consortium: a consortium and one of its own member firms bid on one process.

All are risk indicators for analyst review. Small markets, specialised products and related firms
bidding openly produce the same patterns innocently.
"""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from itertools import combinations, pairwise

import networkx as nx

from tenderwatch.graph.build import BidGraph, Proc

G01_MIN_AWARDED = 10
PAIR_MIN_COBID = 3
G03_MIN_CONTESTED = 5
G03_MIN_SCORE = 2.0  # -log10 p: chance of losing every time below 1%
G04_MIN_WINS = 3
CLUSTER_EDGE_MIN = 3
CLUSTER_MIN_OVERLAP = 0.5
CLUSTER_MAX_SIZE = 12
CLUSTER_MIN_SHARED = 10
NULL_PERMUTATIONS = 1000
G02_P_SHARE = 0.01
G02_P_ALTERNATION = 0.05
SEED = 20261206

_EPOCH = datetime(1970, 1, 1)


# ---------------------------------------------------------------- G01


def hhi(values: Iterable[float]) -> float | None:
    """Herfindahl-Hirschman Index on a 0-10,000 scale; None if there is nothing to share."""
    vs = [v for v in values if v > 0]
    total = sum(vs)
    if not total:
        return None
    return sum((100 * v / total) ** 2 for v in vs)


@dataclass(frozen=True)
class BuyerConcentration:
    buyer_id: str
    n_awarded: int
    hhi: float | None
    top_entity_id: int | None
    top_share: float | None


def buyer_concentration(g: BidGraph) -> list[BuyerConcentration]:
    n_awarded: Counter[str] = Counter()
    value: dict[str, dict[int, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for p in g.processes.values():
        if p.buyer_id and p.winners:
            n_awarded[p.buyer_id] += 1
            for e in p.winners:
                value[p.buyer_id][e] += g.awarded_pyg.get((p.ocid, e), Decimal(0))
    out = []
    for buyer in sorted(n_awarded):
        shares = {e: float(v) for e, v in value[buyer].items() if v > 0}
        h = hhi(shares.values()) if n_awarded[buyer] >= G01_MIN_AWARDED else None
        top = min(shares, key=lambda e: (-shares[e], e)) if shares and h is not None else None
        total = sum(shares.values())
        out.append(
            BuyerConcentration(
                buyer,
                n_awarded[buyer],
                h,
                top,
                shares[top] / total if top is not None else None,
            )
        )
    return out


# ---------------------------------------------------------------- pairs and G03


@dataclass
class PairStats:
    a: int
    b: int
    n_cobid: int = 0
    contested: int = 0  # shared processes with at least one winner
    a_wins: int = 0
    b_wins: int = 0
    log10_p_a_loses: float = 0.0  # log10 P(a loses every contested process | random winners)
    log10_p_b_loses: float = 0.0
    loser: int | None = None
    loser_score: float | None = None
    loser_win_rate_elsewhere: float | None = None


def lose_probability_log10(processes: Iterable[Proc]) -> float:
    """log10 of the chance a given bidder loses every one of `processes` with random winners."""
    total = 0.0
    for p in processes:
        k, w = len(p.bidders), len(p.winners & p.bidders)
        if w and k > w:
            total += math.log10(1 - w / k)
    return total


def pair_stats(g: BidGraph) -> dict[tuple[int, int], PairStats]:
    stats: dict[tuple[int, int], PairStats] = {}
    for p in sorted(g.processes.values(), key=lambda p: p.ocid):
        if len(p.bidders) < 2:
            continue
        k, w = len(p.bidders), len(p.winners & p.bidders)
        step = math.log10(1 - w / k) if w and k > w else 0.0
        for a, b in combinations(sorted(p.bidders), 2):
            if g.cobid[a][b]["weight"] < PAIR_MIN_COBID:
                continue
            s = stats.get((a, b)) or stats.setdefault((a, b), PairStats(a, b))
            s.n_cobid += 1
            if w:
                s.contested += 1
                a_won, b_won = a in p.winners, b in p.winners
                s.a_wins += a_won
                s.b_wins += b_won
                if not a_won:
                    s.log10_p_a_loses += step
                if not b_won:
                    s.log10_p_b_loses += step
    bids: Counter[int] = Counter()
    wins: Counter[int] = Counter()
    contested_by: dict[int, set[str]] = defaultdict(set)
    for p in g.processes.values():
        if p.winners:
            for e in p.bidders:
                bids[e] += 1
                wins[e] += e in p.winners
                contested_by[e].add(p.ocid)
    for s in stats.values():
        if s.contested < G03_MIN_CONTESTED:
            continue
        for loser, winner_wins, log_p in (
            (s.b, s.a_wins, s.log10_p_b_loses),
            (s.a, s.b_wins, s.log10_p_a_loses),
        ):
            loser_wins = s.b_wins if loser == s.b else s.a_wins
            if loser_wins == 0 and winner_wins > 0:
                other = s.a if loser == s.b else s.b
                elsewhere = [o for o in contested_by[loser] if other not in g.processes[o].bidders]
                s.loser, s.loser_score = loser, round(-log_p, 4)
                s.loser_win_rate_elsewhere = (
                    sum(loser in g.processes[o].winners for o in elsewhere) / len(elsewhere)
                    if elsewhere
                    else None
                )
    return stats


# ---------------------------------------------------------------- entities, G04, G05


@dataclass(frozen=True)
class EntityStats:
    entity_id: int
    n_bids: int
    n_wins: int
    n_buyers_won: int
    exclusive_buyer_id: str | None
    exclusive_share: float | None
    consortium_overlap: int


def entity_stats(g: BidGraph) -> list[EntityStats]:
    bids: Counter[int] = Counter()
    wins_by_buyer: dict[int, Counter[str]] = defaultdict(Counter)
    buyer_awarded: Counter[str] = Counter()
    for p in g.processes.values():
        for e in p.bidders:
            bids[e] += 1
        if p.buyer_id and p.winners:
            buyer_awarded[p.buyer_id] += 1
            for e in p.winners:
                wins_by_buyer[e][p.buyer_id] += 1
    overlap: Counter[int] = Counter()
    for p in g.processes.values():
        for c, members in g.consortium_members.items():
            if c in p.bidders and members & p.bidders:
                overlap[c] += 1
    out = []
    for e in sorted(bids):
        by_buyer = wins_by_buyer.get(e, Counter())
        n_wins = sum(by_buyer.values())
        exclusive = next(iter(by_buyer)) if len(by_buyer) == 1 and n_wins >= G04_MIN_WINS else None
        out.append(
            EntityStats(
                e,
                bids[e],
                n_wins,
                len(by_buyer),
                exclusive,
                n_wins / buyer_awarded[exclusive] if exclusive else None,
                overlap[e],
            )
        )
    return out


# ---------------------------------------------------------------- clusters and G02


def consistent_cobid_graph(g: BidGraph) -> nx.Graph[int]:
    """Edges between entities that bid together often AND consistently.

    Raw co-bid counts make busy firms look linked to everyone, so an edge needs both
    ≥ CLUSTER_EDGE_MIN shared processes and an overlap coefficient (shared / the smaller firm's
    number of bids) of at least CLUSTER_MIN_OVERLAP.
    """
    bids: Counter[int] = Counter(e for p in g.processes.values() for e in p.bidders)
    strong: nx.Graph[int] = nx.Graph()
    strong.add_weighted_edges_from(
        (a, b, d["weight"])
        for a, b, d in sorted(g.cobid.edges(data=True))
        if d["weight"] >= CLUSTER_EDGE_MIN
        and d["weight"] / min(bids[a], bids[b]) >= CLUSTER_MIN_OVERLAP
    )
    return strong


def _split(graph: nx.Graph[int], nodes: Iterable[int], min_weight: int) -> list[list[int]]:
    """Split a community larger than CLUSTER_MAX_SIZE by doubling the edge-weight threshold.

    Inside a large community only the strongest ties are kept (shared processes ≥ 2x the last
    threshold), isolated firms drop out, and Louvain runs again on what is left. A community whose
    ties never become strong enough to fall below CLUSTER_MAX_SIZE yields no group.
    """
    group = sorted(nodes)
    if len(group) <= CLUSTER_MAX_SIZE:
        return [group]
    threshold = min_weight * 2
    sub: nx.Graph[int] = nx.Graph()
    sub.add_weighted_edges_from(
        (a, b, d["weight"])
        for a, b, d in sorted(graph.subgraph(group).edges(data=True))
        if d["weight"] >= threshold
    )
    if sub.number_of_edges() == 0:
        return []
    parts = nx.community.louvain_communities(sub, weight="weight", seed=SEED)
    return [c for part in parts for c in _split(sub, part, threshold)]


def clusters(g: BidGraph) -> list[list[int]]:
    """Groups of 2 to CLUSTER_MAX_SIZE entities that bid together consistently (seeded Louvain)."""
    strong = consistent_cobid_graph(g)
    if strong.number_of_edges() == 0:
        return []
    found: list[list[int]] = []
    for community in nx.community.louvain_communities(strong, weight="weight", seed=SEED):
        found.extend(_split(strong, community, CLUSTER_EDGE_MIN))
    return sorted((c for c in found if len(c) >= 2), key=lambda c: c[0])


def _shared(g: BidGraph, members: frozenset[int]) -> list[Proc]:
    procs = [p for p in g.processes.values() if p.winners and len(p.bidders & members) >= 2]
    return sorted(procs, key=lambda p: (p.date or _EPOCH, p.ocid))


def _stats(
    procs: Sequence[Proc], winners: Sequence[frozenset[int]], members: frozenset[int]
) -> tuple[float, int]:
    """(share of processes won by a member, repeat wins between consecutive member wins)."""
    won = [ws & members for ws in winners]
    share = sum(1 for w in won if w) / len(procs)
    repeats = sum(1 for prev, cur in pairwise(won) if prev and cur and prev & cur)
    return share, repeats


@dataclass(frozen=True)
class RotationTest:
    n_shared: int
    group_win_share: float | None
    null_p_share: float | None
    repeat_wins: int | None
    null_p_alternation: float | None
    flagged: bool


def rotation_test(g: BidGraph, members: Sequence[int], seed: int) -> RotationTest:
    mset = frozenset(members)
    procs = _shared(g, mset)
    if len(procs) < CLUSTER_MIN_SHARED:
        return RotationTest(len(procs), None, None, None, None, False)
    share, repeats = _stats(procs, [p.winners for p in procs], mset)
    rng = random.Random(seed)  # noqa: S311 - reproducible null model, not security
    pools = [sorted(p.bidders) for p in procs]
    counts = [len(p.winners & p.bidders) or 1 for p in procs]
    ge_share = le_repeats = 0
    for _ in range(NULL_PERMUTATIONS):
        drawn = [frozenset(rng.sample(pool, n)) for pool, n in zip(pools, counts, strict=True)]
        s, r = _stats(procs, drawn, mset)
        ge_share += s >= share
        le_repeats += r <= repeats
    p_share = (1 + ge_share) / (1 + NULL_PERMUTATIONS)
    p_alt = (1 + le_repeats) / (1 + NULL_PERMUTATIONS)
    return RotationTest(
        len(procs),
        round(share, 4),
        round(p_share, 4),
        repeats,
        round(p_alt, 4),
        p_share < G02_P_SHARE and p_alt < G02_P_ALTERNATION,
    )


@dataclass(frozen=True)
class Cluster:
    cluster_id: int
    members: tuple[int, ...]
    rotation: RotationTest
    n_loser_pairs: int
    n_consortium_overlaps: int
    awarded_pyg: Decimal
    rank: int = 0


def rank_clusters(
    g: BidGraph, pairs: dict[tuple[int, int], PairStats], ents: Sequence[EntityStats]
) -> list[Cluster]:
    overlap = {e.entity_id: e.consortium_overlap for e in ents}
    awarded: dict[int, Decimal] = defaultdict(Decimal)
    for (_, e), v in g.awarded_pyg.items():
        awarded[e] += v
    out = []
    for i, members in enumerate(clusters(g), start=1):
        mset = set(members)
        losers = sum(
            1
            for (a, b), s in pairs.items()
            if a in mset and b in mset and (s.loser_score or 0) >= G03_MIN_SCORE
        )
        out.append(
            Cluster(
                i,
                tuple(members),
                rotation_test(g, members, SEED + i),
                losers,
                sum(overlap.get(e, 0) for e in members),
                sum((awarded[e] for e in members), Decimal(0)),
            )
        )

    def key(c: Cluster) -> tuple[object, ...]:
        r = c.rotation
        return (
            not r.flagged,
            -c.n_loser_pairs,
            -c.n_consortium_overlaps,
            r.null_p_share if r.null_p_share is not None else 2.0,
            -c.awarded_pyg,
            c.cluster_id,
        )

    ranked = sorted(out, key=key)
    return [
        Cluster(
            c.cluster_id,
            c.members,
            c.rotation,
            c.n_loser_pairs,
            c.n_consortium_overlaps,
            c.awarded_pyg,
            rank,
        )
        for rank, c in enumerate(ranked, start=1)
    ]
