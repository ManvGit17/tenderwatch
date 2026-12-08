"""Tender-level graph flags G02-G05, derived from the `graph_*` tables.

The graph indicators describe entities, pairs and groups; the rule score needs a per-tender view.
A tender is `fired` for G03 when two of its bidders form a flagged consistent-loser pair, for G05
when a consortium and one of its own members both bid, for G02 when two of its bidders belong to
a rotation-flagged group, and for G04 when a winner won only from this tender's buyer. G01 is not
a per-tender flag: T09 already measures an outsized share for one buyer, and counting both would
double-count it. Results are written to `tender_graph_flags`; `tender_flags` is never touched.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from sqlalchemy import Connection, text

from tenderwatch.flags.rules import CLEAR, FIRED, NA, FlagResult
from tenderwatch.graph.build import BidGraph
from tenderwatch.graph.indicators import G03_MIN_SCORE

GRAPH_FLAGS = ("G02", "G03", "G04", "G05")
NO_BIDDERS = "bidder list not published"
NO_WINNER = "no active award"


def tender_graph_flags(conn: Connection, g: BidGraph) -> dict[str, dict[str, FlagResult]]:
    ocids = [str(r[0]) for r in conn.execute(text("select ocid from tenders order by ocid"))]
    listed = {str(r[0]) for r in conn.execute(text("select distinct ocid from tenderers"))}
    loser_pairs: dict[tuple[int, int], float] = {
        (int(a), int(b)): float(s)
        for a, b, s in conn.execute(
            text(
                "select a_entity_id, b_entity_id, loser_score from graph_pairs "
                "where loser_score >= :m"
            ),
            {"m": G03_MIN_SCORE},
        )
    }
    exclusive = {
        int(e): str(b)
        for e, b in conn.execute(
            text(
                "select entity_id, exclusive_buyer_id from graph_entities "
                "where exclusive_buyer_id is not null"
            )
        )
    }
    rotation_group: dict[int, set[int]] = defaultdict(set)
    for cid, eid in conn.execute(
        text(
            "select m.cluster_id, m.entity_id from graph_cluster_members m "
            "join graph_clusters c using (cluster_id) where c.rotation_flag"
        )
    ):
        rotation_group[int(eid)].add(int(cid))

    out: dict[str, dict[str, FlagResult]] = {}
    for ocid in ocids:
        p = g.processes.get(ocid)
        res: dict[str, FlagResult] = {}
        if p is None or ocid not in listed:
            for fid in ("G02", "G03", "G05"):
                res[fid] = FlagResult(NA, evidence=NO_BIDDERS)
        else:
            pair_scores = [
                loser_pairs[(a, b)]
                for a, b in combinations(sorted(p.bidders), 2)
                if (a, b) in loser_pairs
            ]
            res["G03"] = (
                FlagResult(
                    FIRED,
                    max(pair_scores),
                    G03_MIN_SCORE,
                    f"{len(pair_scores)} consistent-loser pair(s) among the bidders; "
                    f"strongest chance score {max(pair_scores):.1f}",
                )
                if pair_scores
                else FlagResult(CLEAR)
            )
            groups: dict[int, int] = defaultdict(int)
            for e in p.bidders:
                for cid in rotation_group.get(e, ()):
                    groups[cid] += 1
            in_group = max(groups.values(), default=0)
            res["G02"] = (
                FlagResult(
                    FIRED,
                    float(in_group),
                    2.0,
                    f"{in_group} bidders belong to one rotation-flagged group",
                )
                if in_group >= 2
                else FlagResult(CLEAR)
            )
            overlaps = sum(
                1 for c, ms in g.consortium_members.items() if c in p.bidders and ms & p.bidders
            )
            res["G05"] = (
                FlagResult(
                    FIRED, float(overlaps), 1.0, "a consortium and one of its own members both bid"
                )
                if overlaps
                else FlagResult(CLEAR)
            )
        if p is None or not p.winners:
            res["G04"] = FlagResult(NA, evidence=NO_WINNER)
        else:
            excl = [e for e in p.winners if p.buyer_id and exclusive.get(e) == p.buyer_id]
            res["G04"] = (
                FlagResult(
                    FIRED,
                    float(len(excl)),
                    1.0,
                    "a winner has only ever won from this buyer (at least 3 wins)",
                )
                if excl
                else FlagResult(CLEAR)
            )
        out[ocid] = res
    return out
