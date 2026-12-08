"""Feature matrices for the anomaly model (tender level and supplier level). Label-free."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping

import numpy as np
from sqlalchemy import Connection, text

from tenderwatch.flags.facts import TenderFacts
from tenderwatch.flags.rules import FIRED, NA, FlagResult, window_days
from tenderwatch.graph.build import BidGraph
from tenderwatch.score.anomaly import FeatureSet, group_percentiles
from tenderwatch.score.weights import FLAG_IDS, FLAGS

Statuses = Mapping[str, Mapping[str, FlagResult]]


def _rank_labels() -> dict[str, str]:
    return {
        "log_estimate": "estimated value, unusual for its procedure",
        "award_ratio": "awarded value relative to estimate",
        "window_days": "length of the submission window",
        "n_bidders": "number of bidders",
        "amendment_ratio": "contract amendments relative to value",
        "buyer_hhi": "the buyer's award concentration (HHI)",
        "buyer_n_awarded": "the buyer's number of awarded tenders",
        "winner_n_buyers": "number of buyers the winner has won from",
        "winner_excl_share": "winner's share of one buyer's awards (exclusive supplier)",
        "winner_consortium_overlap": "winner's consortium-versus-member overlaps",
        "winner_g03": "winner's consistent-loser score",
    }


def tender_features(
    conn: Connection, facts: Mapping[str, TenderFacts], statuses: Statuses
) -> FeatureSet:
    hhi = {
        str(b): (float(h) if h is not None else None, int(n))
        for b, h, n in conn.execute(text("select buyer_id, hhi, n_awarded from graph_buyers"))
    }
    ents = {
        int(e): (int(nb), float(es) if es is not None else 0.0, int(co))
        for e, nb, es, co in conn.execute(
            text(
                "select entity_id, n_buyers_won, exclusive_share, consortium_overlap "
                "from graph_entities"
            )
        )
    }
    g03: dict[int, float] = defaultdict(float)
    for e, s in conn.execute(
        text("select loser_entity_id, loser_score from graph_pairs where loser_score is not null")
    ):
        g03[int(e)] = max(g03[int(e)], float(s))

    ids = sorted(facts)
    cont: dict[str, list[float | None]] = {k: [] for k in _rank_labels()}
    groups: list[str] = []
    flag_cols: dict[str, list[float]] = {}
    has_award: list[float] = []
    for ocid in ids:
        f = facts[ocid]
        groups.append(f.method or "unknown")
        has_award.append(1.0 if f.n_active_awards else 0.0)
        est = float(f.estimate) if f.estimate is not None else None
        cont["log_estimate"].append(
            math.log10(est) if est and est > 0 and f.currency == "PYG" else None
        )
        cont["award_ratio"].append(
            float(f.award_sum) / est if f.award_sum is not None and est and est > 0 else None
        )
        cont["window_days"].append(window_days(f))
        cont["n_bidders"].append(float(f.n_tenderers) if f.n_tenderers is not None else None)
        cont["amendment_ratio"].append(f.amendment_ratio)
        h, n = hhi.get(f.buyer_id or "", (None, 0))
        cont["buyer_hhi"].append(h)
        cont["buyer_n_awarded"].append(math.log1p(n) if f.buyer_id in hhi else None)
        w = [ents[e] for e in f.winner_entities if e in ents]
        cont["winner_n_buyers"].append(float(max(x[0] for x in w)) if w else None)
        cont["winner_excl_share"].append(max(x[1] for x in w) if w else None)
        cont["winner_consortium_overlap"].append(float(max(x[2] for x in w)) if w else None)
        cont["winner_g03"].append(
            max((g03[e] for e in f.winner_entities), default=0.0) if w else None
        )
        res = statuses.get(ocid, {})
        for fid in FLAG_IDS:
            st = res.get(fid, FlagResult(NA)).status
            flag_cols.setdefault(f"fired_{fid}", []).append(1.0 if st == FIRED else 0.0)
            flag_cols.setdefault(f"evaluable_{fid}", []).append(0.0 if st == NA else 1.0)

    names: list[str] = []
    cols: list[list[float]] = []
    neutral: list[float] = []
    explain: list[int] = []
    labels = _rank_labels()
    for k in cont:
        explain.append(len(names))
        names.append(k)
        cols.append(group_percentiles(cont[k], groups))
        neutral.append(0.5)
    for fid in FLAG_IDS:
        explain.append(len(names))
        names.append(f"fired_{fid}")
        labels[f"fired_{fid}"] = f"{fid} {FLAGS[fid][1].lower()} fired"
        cols.append(flag_cols[f"fired_{fid}"])
        neutral.append(0.0)
    for fid in FLAG_IDS:  # inputs only: an unusual pattern of missing data is not a reason
        names.append(f"evaluable_{fid}")
        cols.append(flag_cols[f"evaluable_{fid}"])
        neutral.append(1.0)
    names.append("has_award")
    cols.append(has_award)
    neutral.append(1.0)
    return FeatureSet(ids, names, labels, np.array(cols, dtype=float).T, neutral, explain)


def entity_features(
    conn: Connection,
    g: BidGraph,
    entity_ids: list[int],
    share_fired: Mapping[int, float],
    n_won: Mapping[int, int],
) -> FeatureSet:
    stats = {
        int(e): (int(nb), int(nbuy), float(es) if es is not None else 0.0, int(co))
        for e, nb, nbuy, es, co in conn.execute(
            text(
                "select entity_id, n_bids, n_buyers_won, exclusive_share, consortium_overlap "
                "from graph_entities"
            )
        )
    }
    g03: dict[int, float] = defaultdict(float)
    for e, s in conn.execute(
        text("select loser_entity_id, loser_score from graph_pairs where loser_score is not null")
    ):
        g03[int(e)] = max(g03[int(e)], float(s))
    wins_by_buyer: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for p in g.processes.values():
        if p.buyer_id:
            for e in p.winners:
                wins_by_buyer[e][p.buyer_id] += 1

    ids = sorted(entity_ids)
    groups = [g.entities[e].kind for e in ids]
    spec: dict[str, list[float | None]] = {
        k: []
        for k in (
            "log_wins",
            "log_bids",
            "win_rate",
            "n_buyers_won",
            "top_buyer_share",
            "exclusive_share",
            "consortium_overlap",
            "g03_as_loser",
            "share_fired",
        )
    }
    for e in ids:
        nb, nbuy, es, co = stats[e]
        wins = n_won.get(e, 0)
        spec["log_wins"].append(math.log1p(wins))
        spec["log_bids"].append(math.log1p(nb))
        spec["win_rate"].append(wins / nb if nb else None)
        spec["n_buyers_won"].append(float(nbuy) if wins else None)
        by_buyer = wins_by_buyer.get(e)
        spec["top_buyer_share"].append(
            max(by_buyer.values()) / sum(by_buyer.values()) if by_buyer else None
        )
        spec["exclusive_share"].append(es if wins else None)
        spec["consortium_overlap"].append(float(co))
        spec["g03_as_loser"].append(g03.get(e, 0.0))
        spec["share_fired"].append(share_fired.get(e))
    labels = {
        "log_wins": "number of tenders won, unusual for its kind",
        "log_bids": "number of tenders bid on",
        "win_rate": "share of its bids that it wins",
        "n_buyers_won": "number of buyers it has won from",
        "top_buyer_share": "share of its wins from one buyer",
        "exclusive_share": "its share of one buyer's awards (exclusive supplier)",
        "consortium_overlap": "consortium-versus-member overlaps",
        "g03_as_loser": "strongest consistent-loser score",
        "share_fired": "share of its won tenders with a fired flag",
    }
    names = list(spec)
    cols = [group_percentiles(spec[k], groups) for k in names]
    return FeatureSet(
        ids=[str(e) for e in ids],
        names=names,
        labels=labels,
        matrix=np.array(cols, dtype=float).T,
        neutral=[0.5] * len(names),
        explain=list(range(len(names))),
    )
