"""Score every tender and every supplier entity; rebuild the score tables (ADR 0008).

`python -m tenderwatch.score.run --mode rules|anomaly|all` (make score-rules / score-anomaly /
score). Mode `live` (the live database only, ADR 0012) scores rules with a frozen model: the
weights, tier cut-offs and supplier shrinkage means fitted on the evaluated 2024 snapshot.
Run `make resolve flags graph` first. Reads `tender_flags`, the `graph_*` tables, entities and
tender facts; **never a label**. One transaction; fixed seeds; a rerun yields identical
fingerprints for the same locked dependencies.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Engine, insert, text

from tenderwatch.db import get_engine
from tenderwatch.flags.facts import TenderFacts, load_facts
from tenderwatch.flags.rules import FIRED, NA, FlagResult
from tenderwatch.graph.build import load_graph
from tenderwatch.model.tables import (
    EntityScore,
    ScoreWeight,
    TenderGraphFlag,
    TenderScore,
)
from tenderwatch.score import anomaly as anom
from tenderwatch.score.features import entity_features, tender_features
from tenderwatch.score.folds import entity_split, tender_split
from tenderwatch.score.graph_flags import tender_graph_flags
from tenderwatch.score.rules import (
    SHRINK_M,
    EntityRule,
    TenderRule,
    assign_tiers,
    percentile_ranks,
    rollup_entity,
    score_tender,
    tier_cuts,
)
from tenderwatch.score.weights import FLAG_IDS, Weight, compute_weights, weights_hash

TABLES = {
    "tender_graph_flags": "ocid, flag_id",
    "score_weights": "flag_id",
    "tender_scores": "ocid",
    "entity_scores": "entity_id",
}
MODES = ("rules", "anomaly", "all")
LIVE = "live"


@dataclass(frozen=True)
class Frozen:
    """The scoring model fitted on the evaluated snapshot, applied unchanged to new data."""

    weights: dict[str, Weight]
    tender_cuts: tuple[float, float]  # (high, elevated)
    entity_cuts: tuple[float, float]
    mu_won: float
    mu_bid: float


Statuses = dict[str, dict[str, FlagResult]]


def _insert(conn: Connection, table: Any, rows: list[dict[str, Any]]) -> None:
    for i in range(0, len(rows), 5_000):
        conn.execute(insert(table), rows[i : i + 5_000])


def _read_flags(conn: Connection) -> Statuses:
    out: Statuses = defaultdict(dict)
    for ocid, fid, status, value, threshold, evidence in conn.execute(
        text("select ocid, flag_id, status, value, threshold, evidence from tender_flags")
    ):
        out[ocid][fid] = FlagResult(status, value, threshold, evidence)
    return out


def _flag_counts(statuses: Statuses) -> dict[str, tuple[int, int]]:
    counts = {f: (0, 0) for f in FLAG_IDS}
    for res in statuses.values():
        for f in FLAG_IDS:
            r = res.get(f)
            if r is not None and r.status != NA:
                fired, ev = counts[f]
                counts[f] = (fired + (r.status == FIRED), ev + 1)
    return counts


def _read_weights(conn: Connection) -> dict[str, Weight]:
    rows = conn.execute(
        text("select flag_id, tier, fire_rate, surprisal, weight from score_weights")
    ).all()
    if not rows:
        raise SystemExit("score_weights is empty: run `make score-rules` first")
    return {r[0]: Weight(r[0], r[1], r[2], r[3], r[4]) for r in rows}


def _existing(conn: Connection, table: str, key: str) -> dict[Any, dict[str, Any]]:
    result = conn.execute(text(f"select * from {table}"))  # noqa: S608 - fixed names
    return {row[key]: dict(row) for row in result.mappings()}


def rebuild(engine: Engine, mode: str, frozen: Frozen | None = None) -> dict[str, Any]:
    if (mode == LIVE) != (frozen is not None):
        raise ValueError("mode 'live' needs a frozen model, and only it takes one")
    with engine.begin() as conn:
        g = load_graph(conn)
        facts: dict[str, TenderFacts] = {f.ocid: f for f in load_facts(conn)}
        statuses = _read_flags(conn)
        do_rules, do_anomaly = mode in ("rules", "all", LIVE), mode in ("anomaly", "all")

        if do_rules:
            gflags = tender_graph_flags(conn, g)
            conn.execute(text("delete from tender_graph_flags"))
            _insert(
                conn,
                TenderGraphFlag,
                [
                    {
                        "ocid": o,
                        "flag_id": f,
                        "status": r.status,
                        "value": r.value,
                        "threshold": r.threshold,
                        "evidence": r.evidence,
                    }
                    for o in sorted(gflags)
                    for f, r in sorted(gflags[o].items())
                ],
            )
        else:
            gflags = defaultdict(dict)
            for ocid, fid, status, value, threshold, evidence in conn.execute(
                text(
                    "select ocid, flag_id, status, value, threshold, evidence "
                    "from tender_graph_flags"
                )
            ):
                gflags[ocid][fid] = FlagResult(status, value, threshold, evidence)
            if not gflags:
                raise SystemExit("tender_graph_flags is empty: run `make score-rules` first")
        for ocid in facts:
            statuses.setdefault(ocid, {}).update(gflags.get(ocid, {}))

        if do_rules:
            weights = frozen.weights if frozen else compute_weights(_flag_counts(statuses))
            conn.execute(text("delete from score_weights"))
            _insert(
                conn,
                ScoreWeight,
                [
                    {
                        "flag_id": w.flag_id,
                        "tier": w.tier,
                        "fire_rate": w.rate,
                        "surprisal": w.surprisal,
                        "weight": w.weight,
                    }
                    for w in weights.values()
                ],
            )
        else:
            weights = _read_weights(conn)
        print(f"weights pre-registered, hash {weights_hash(weights)}")

        ocids = sorted(facts)
        rules: dict[str, TenderRule] = {o: score_tender(statuses[o], weights) for o in ocids}
        pct = dict(zip(ocids, percentile_ranks([rules[o].score for o in ocids]), strict=True))
        tiers = assign_tiers(
            {o: rules[o].score for o in ocids},
            {o for o in ocids if rules[o].low_coverage},
            frozen.tender_cuts if frozen else None,
        )

        # ---- suppliers: roll up the tenders each entity won (or, if none, bid on)
        wins: dict[int, list[str]] = defaultdict(list)
        bids: dict[int, list[str]] = defaultdict(list)
        for ocid, p in sorted(g.processes.items()):
            if ocid not in rules:
                continue
            for e in sorted(p.bidders):
                (wins if e in p.winners else bids)[e].append(ocid)
        entity_ids = sorted(set(wins) | set(bids))
        won_scores = [rules[o].score for e in wins for o in wins[e]]
        bid_scores = [rules[o].score for e in entity_ids if e not in wins for o in bids[e]]
        mu_won = sum(won_scores) / len(won_scores) if won_scores else 0.0
        mu_bid = sum(bid_scores) / len(bid_scores) if bid_scores else 0.0
        if frozen is not None:
            mu_won, mu_bid = frozen.mu_won, frozen.mu_bid
        erules: dict[int, EntityRule] = {}
        for e in entity_ids:
            basis, lst = ("wins", wins[e]) if e in wins else ("bids", bids[e])
            erules[e] = rollup_entity(
                [rules[o].score for o in lst],
                [statuses[o] for o in lst],
                mu_won if basis == "wins" else mu_bid,
                weights,
                basis,
            )
        epct = dict(
            zip(entity_ids, percentile_ranks([erules[e].score for e in entity_ids]), strict=True)
        )
        won_entities = [e for e in entity_ids if erules[e].basis == "wins"]
        etier = assign_tiers(
            {e: erules[e].score for e in won_entities},
            set(),
            frozen.entity_cuts if frozen else None,
        )
        etier_s = etier

        # ---- anomaly mode
        t_anom: dict[str, tuple[float, str]] = {}
        e_anom: dict[int, tuple[float, str]] = {}
        if do_anomaly:
            fs = tender_features(conn, facts, statuses)
            a, r = anom.fit_and_score(fs)
            t_anom = dict(zip(fs.ids, zip(a, r, strict=True), strict=True))
            efs = entity_features(
                conn,
                g,
                entity_ids,
                {e: erules[e].share_fired for e in entity_ids if erules[e].basis == "wins"},
                {e: len(wins[e]) for e in wins},
            )
            ea, er = anom.fit_and_score(efs)
            e_anom = {int(i): (x, y) for i, x, y in zip(efs.ids, ea, er, strict=True)}

        old_t = _existing(conn, "tender_scores", "ocid")
        old_e = _existing(conn, "entity_scores", "entity_id")
        if mode == "anomaly" and not old_t:
            raise SystemExit("tender_scores is empty: run `make score-rules` first")

        t_rows = []
        for o in ocids:
            rr, old = rules[o], old_t.get(o, {})
            row: dict[str, Any] = {
                "ocid": o,
                "split": tender_split(facts[o].winner_entities),
                "rule_score": rr.score,
                "rule_pct": pct[o],
                "equal_score": rr.equal_score,
                "coverage": rr.coverage,
                "tier": tiers[o],
                "n_fired": rr.n_fired,
                "reasons_rule": rr.reasons,
                "anomaly_score": t_anom[o][0] if do_anomaly else old.get("anomaly_score"),
                "reasons_anomaly": t_anom[o][1] if do_anomaly else old.get("reasons_anomaly"),
            }
            if frozen is not None:  # the anomaly model is not part of the live model
                row["anomaly_score"] = row["reasons_anomaly"] = None
            t_rows.append(row)
        e_rows = []
        for e in entity_ids:
            er_, old = erules[e], old_e.get(e, {})
            e_rows.append(
                {
                    "entity_id": e,
                    "split": entity_split(e),
                    "basis": er_.basis,
                    "n_tenders": er_.n_tenders,
                    "share_fired": er_.share_fired,
                    "rule_score": er_.score,
                    "rule_pct": epct[e],
                    "tier": etier_s.get(e, "unranked"),
                    "reasons_rule": er_.reasons,
                    "anomaly_score": None
                    if frozen is not None
                    else e_anom[e][0]
                    if do_anomaly
                    else old.get("anomaly_score"),
                    "reasons_anomaly": None
                    if frozen is not None
                    else e_anom[e][1]
                    if do_anomaly
                    else old.get("reasons_anomaly"),
                }
            )
        conn.execute(text("delete from tender_scores"))
        conn.execute(text("delete from entity_scores"))
        _insert(conn, TenderScore, t_rows)
        _insert(conn, EntityScore, e_rows)
    return {
        "tenders": len(t_rows),
        "entities": len(e_rows),
        "entities_by_wins": len(won_entities),
        "tiers": {
            t: sum(1 for r in t_rows if r["tier"] == t)
            for t in ("high", "elevated", "other", "low_coverage")
        },
        "weights": {f: round(w.weight, 3) for f, w in weights.items()},
        "shrink_m": SHRINK_M,
    }


def freeze(conn: Connection) -> Frozen:
    """The model behind the current score tables: weights, tier cut-offs and shrinkage means,
    recomputed from the stored scores exactly as `rebuild` computed them."""
    weights = _read_weights(conn)
    t = [
        float(s)
        for (s,) in conn.execute(
            text("select rule_score from tender_scores where tier <> 'low_coverage'")
        )
    ]
    e = [
        float(s)
        for (s,) in conn.execute(
            text("select rule_score from entity_scores where basis = 'wins' order by entity_id")
        )
    ]
    scores = {
        str(o): float(s)
        for o, s in conn.execute(text("select ocid, rule_score from tender_scores"))
    }
    g = load_graph(conn)
    # the same roll-up order as `rebuild`, so the means are bit-identical
    wins: dict[int, list[str]] = defaultdict(list)
    bids: dict[int, list[str]] = defaultdict(list)
    for ocid, p in sorted(g.processes.items()):
        if ocid not in scores:
            continue
        for ent in sorted(p.bidders):
            (wins if ent in p.winners else bids)[ent].append(ocid)
    won = [scores[o] for ent in wins for o in wins[ent]]
    bid = [scores[o] for ent in sorted(set(wins) | set(bids)) if ent not in wins for o in bids[ent]]
    return Frozen(
        weights=weights,
        tender_cuts=tier_cuts(t),
        entity_cuts=tier_cuts(e),
        mu_won=sum(won) / len(won) if won else 0.0,
        mu_bid=sum(bid) / len(bid) if bid else 0.0,
    )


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
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=MODES, default="all")
    args = ap.parse_args()
    engine = get_engine()
    start = time.monotonic()
    summary = rebuild(engine, args.mode)
    print(json.dumps(summary, indent=1))
    for t, h in fingerprint(engine).items():
        print(f"fingerprint {t:20} {h}")
    print(f"took {time.monotonic() - start:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
