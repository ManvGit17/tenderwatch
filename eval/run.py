"""Evaluation on the sealed holdout (make eval). Protocol: docs/adr/0009.

Reads the holdout labels exactly as ADR 0009 fixes them and records every read in
eval/reports/unseal-log.json *before* reading. Computes the pre-registered primary metric, the
secondary metrics, baselines, per-flag signals, the holdout calibration check, sensitivity runs and
secondary labels, and writes eval/reports/results.json (aggregate only: no identifier). Rendering
is eval/report.py. No score, weight or flag is changed here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import Connection, text

from eval import stats
from eval.calibrate.run import predict
from eval.groundtruth.coverage import LATER_FROM
from eval.labels import Labels, entity_sanctions, is_debarment, load_labels
from eval.metrics import METRIC_NAMES, Arr, at_k, auc, metric_vector, pr_auc
from tenderwatch.db import get_engine
from tenderwatch.flags.rules import CLEAR, FIRED, NA, FlagResult
from tenderwatch.graph.build import load_graph
from tenderwatch.provenance import ROOT, dataset_hash, source_tree_hash, tool_versions
from tenderwatch.score.folds import DEV, HOLDOUT
from tenderwatch.score.rules import score_tender, shrunk_mean
from tenderwatch.score.run import _flag_counts, _read_weights
from tenderwatch.score.run import fingerprint as score_fingerprint
from tenderwatch.score.weights import FLAG_IDS, FLAGS, compute_weights, weights_hash

SEED = 20261210
REPORTS = ROOT / "eval" / "reports"
LOG = REPORTS / "unseal-log.json"
RESULTS = REPORTS / "results.json"
ADR = ROOT / "docs" / "adr" / "0009-evaluation-protocol.md"
PRIMARY_K = 0.10
REINSTATED = "habilitación del proveedor"
T04_WIDE = 0.90

Statuses = dict[str, dict[str, FlagResult]]


def _f(x: float) -> float | None:
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 6)


# ------------------------------------------------------------------ unseal log


def record_unseal(entry: dict[str, Any], path: Path = LOG) -> list[dict[str, Any]]:
    log: list[dict[str, Any]] = (
        json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    )
    log.append(entry)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(log, indent=1) + "\n", encoding="utf-8", newline="\n")
    return log


def unseal_status(log: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """First read vs the latest: are the scores and weights still those first unsealed?"""
    first, last = log[0], log[-1]
    clean = (
        first["weights_hash"] == last["weights_hash"]
        and first["fingerprints"] == last["fingerprints"]
        and first["adr_sha256"] == last["adr_sha256"]
    )
    return {"reads": len(log), "first": dict(first), "latest": dict(last), "clean": clean}


# ------------------------------------------------------------------ evaluation core


@dataclass
class EvalSet:
    y: Arr
    clusters: list[Hashable]
    scores: dict[str, Arr]


def evaluate(
    es: EvalSet,
    paired: Sequence[tuple[str, str]] = (),
    seed: int = SEED,
    metric: Callable[[Arr, Arr], list[float]] = metric_vector,
    names: Sequence[str] = METRIC_NAMES,
) -> dict[str, Any]:
    """Point metrics and 95% cluster-bootstrap intervals; paired PR-AUC and lift@10% deltas."""
    keys = list(es.scores)

    def vec(idx: stats.Idx) -> Arr:
        yy = es.y[idx]
        out: list[float] = []
        per = {k: metric(es.scores[k][idx], yy) for k in keys}
        for k in keys:
            out += per[k]
        for a, b in paired:
            out += [
                pr_auc(es.scores[a][idx], yy) - pr_auc(es.scores[b][idx], yy),
                at_k(es.scores[a][idx], yy, PRIMARY_K)[2]
                - at_k(es.scores[b][idx], yy, PRIMARY_K)[2],
            ]
        return np.array(out, dtype=float)

    point = vec(np.arange(len(es.y), dtype=np.intp))
    lo, hi = stats.ci(stats.bootstrap(es.clusters, vec, seed))
    m = len(names)
    res: dict[str, Any] = {
        "n": len(es.y),
        "positives": int(es.y.sum()),
        "positive_clusters": len({c for c, v in zip(es.clusters, es.y, strict=True) if v}),
        "base_rate": _f(float(es.y.mean())) if len(es.y) else None,
        "scores": {},
        "paired": {},
    }
    for i, k in enumerate(keys):
        res["scores"][k] = {
            n: {"value": _f(point[i * m + j]), "lo": _f(lo[i * m + j]), "hi": _f(hi[i * m + j])}
            for j, n in enumerate(names)
        }
    off = len(keys) * m
    for i, (a, b) in enumerate(paired):
        res["paired"][f"{a} - {b}"] = {
            stat: {
                "value": _f(point[off + 2 * i + j]),
                "lo": _f(lo[off + 2 * i + j]),
                "hi": _f(hi[off + 2 * i + j]),
            }
            for j, stat in enumerate(("pr_auc", "lift_at_10"))
        }
    return res


def light_metric(scores: Arr, y: Arr) -> list[float]:
    return [auc(scores, y), pr_auc(scores, y), at_k(scores, y, PRIMARY_K)[2]]


LIGHT_NAMES = ["auc", "pr_auc", "lift_at_10"]


# ------------------------------------------------------------------ inputs


def _statuses(conn: Connection) -> Statuses:
    out: Statuses = defaultdict(dict)
    for table in ("tender_flags", "tender_graph_flags"):
        for ocid, fid, status, value, threshold, evidence in conn.execute(
            text(f"select ocid, flag_id, status, value, threshold, evidence from {table}")  # noqa: S608
        ):
            out[ocid][fid] = FlagResult(status, value, threshold, evidence)
    return out


def tender_baselines(statuses: Statuses) -> dict[str, dict[str, float]]:
    """Label-free comparison scores: tier-only sum and single-bidder only."""
    tier = {
        o: float(sum(FLAGS[f][0] for f in FLAG_IDS if r.get(f, FlagResult(NA)).status == FIRED))
        for o, r in statuses.items()
    }
    single = {
        o: 1.0 if r.get("T01", FlagResult(NA)).status == FIRED else 0.0 for o, r in statuses.items()
    }
    return {"tier_only": tier, "single_bidder": single}


def rollup(tender_score: Mapping[str, float], wins: Mapping[int, list[str]]) -> dict[int, float]:
    """The scoring roll-up (shrunk mean of won tenders) applied to any tender score."""
    pairs = [tender_score.get(o, 0.0) for e in wins for o in wins[e]]
    mu = sum(pairs) / len(pairs) if pairs else 0.0
    return {e: shrunk_mean([tender_score.get(o, 0.0) for o in os_], mu) for e, os_ in wins.items()}


def widened_t04_scores(statuses: Statuses) -> dict[str, float]:
    """Sensitivity (ADR 0006): T04 fired at [90%, 100%) of the ceiling, weights recomputed."""
    wide: Statuses = {}
    for o, res in statuses.items():
        r = dict(res)
        t4 = r.get("T04")
        if t4 is not None and t4.status != NA and t4.value is not None:
            fired = T04_WIDE <= t4.value < 1.0
            r["T04"] = FlagResult(FIRED if fired else CLEAR, t4.value, T04_WIDE, t4.evidence)
        wide[o] = r
    w = compute_weights(_flag_counts(wide))
    return {o: score_tender(r, w).score for o, r in wide.items()}


# ------------------------------------------------------------------ main pieces


def _entity_set(
    ents: Sequence[int], labels: Mapping[int, bool], scores: Mapping[str, Mapping[int, float]]
) -> EvalSet:
    ids = sorted(ents)
    return EvalSet(
        np.array([float(labels[e]) for e in ids]),
        list(ids),
        {k: np.array([v[e] for e in ids], dtype=float) for k, v in scores.items()},
    )


def _tender_set(lab: Labels, scores: Mapping[str, Mapping[str, float]]) -> EvalSet:
    ids = sorted(lab.tender)
    return EvalSet(
        np.array([float(lab.tender[o]) for o in ids]),
        [lab.tender_cluster[o] for o in ids],
        {k: np.array([v[o] for o in ids], dtype=float) for k, v in scores.items()},
    )


def flag_signals(lab: Labels, statuses: Statuses) -> list[dict[str, Any]]:
    ids = sorted(lab.tender)
    y = np.array([float(lab.tender[o]) for o in ids])
    st = {f: np.array([statuses[o].get(f, FlagResult(NA)).status for o in ids]) for f in FLAG_IDS}

    def vec(idx: stats.Idx) -> Arr:
        out = []
        for f in FLAG_IDS:
            s, yy = st[f][idx], y[idx]
            fired, clear = yy[s == FIRED], yy[s == CLEAR]
            rf = fired.mean() if len(fired) else np.nan
            rc = clear.mean() if len(clear) else np.nan
            out += [rf, rc, rf / rc if rc and not np.isnan(rc) else np.nan]
        return np.array(out, dtype=float)

    point = vec(np.arange(len(ids), dtype=np.intp))
    lo, hi = stats.ci(stats.bootstrap([lab.tender_cluster[o] for o in ids], vec, SEED))
    rows = []
    for i, f in enumerate(FLAG_IDS):
        rows.append(
            {
                "flag": f,
                "name": FLAGS[f][1],
                "fired": int((st[f] == FIRED).sum()),
                "clear": int((st[f] == CLEAR).sum()),
                "positives_fired": int(y[st[f] == FIRED].sum()),
                "rate_fired": _f(point[3 * i]),
                "rate_clear": _f(point[3 * i + 1]),
                "risk_ratio": _f(point[3 * i + 2]),
                "rr_lo": _f(lo[3 * i + 2]),
                "rr_hi": _f(hi[3 * i + 2]),
            }
        )
    return rows


def calibration_check(
    conn: Connection, lab: Labels, entity_ids: Sequence[int]
) -> list[dict[str, Any]]:
    maps = {
        (lv, md): (a, b)
        for lv, md, a, b in conn.execute(
            text("select level, mode, intercept, slope from score_calibration")
        )
    }
    t = {
        o: (rp, an, tier)
        for o, rp, an, tier in conn.execute(
            text("select ocid, rule_pct, anomaly_score, tier from tender_scores where split = :s"),
            {"s": HOLDOUT},
        )
    }
    e = {
        int(i): (rp, an, tier)
        for i, rp, an, tier in conn.execute(
            text(
                "select entity_id, rule_pct, anomaly_score, tier from entity_scores "
                "where split = :s and basis = 'wins'"
            ),
            {"s": HOLDOUT},
        )
    }
    out = []
    for level, mode in sorted(maps):
        a, b = maps[(level, mode)]
        if level == "tender":
            ids: list[Any] = sorted(lab.tender)
            rows = [t[o] for o in ids]
            y = np.array([float(lab.tender[o]) for o in ids])
            clusters: list[Hashable] = [lab.tender_cluster[o] for o in ids]
        else:
            ids = sorted(entity_ids)
            rows = [e[i] for i in ids]
            y = np.array([float(lab.entity[i]) for i in ids])
            clusters = list(ids)
        x = np.array([r[0] if mode == "rules" else r[1] / 100.0 for r in rows], dtype=float)
        tiers = np.array(
            [
                r[2]
                if mode == "rules"
                else ("high" if r[1] >= 95 else "elevated" if r[1] >= 80 else "other")
                for r in rows
            ]
        )
        p = predict(a, b, x)
        names = [n for n in ("high", "elevated", "other", "low_coverage") if (tiers == n).any()]

        def vec(idx: stats.Idx, y: Arr = y, tiers: Any = tiers, names: list[str] = names) -> Arr:
            yy, tt = y[idx], tiers[idx]
            base = yy.mean()
            return np.array(
                [
                    v
                    for n in names
                    for v in (
                        yy[tt == n].mean() if (tt == n).any() else np.nan,
                        (yy[tt == n].mean() / base) if (tt == n).any() and base else np.nan,
                    )
                ],
                dtype=float,
            )

        lo, hi = stats.ci(stats.bootstrap(clusters, vec, SEED))
        rows_out = []
        for j, n in enumerate(names):
            m = tiers == n
            rate = float(y[m].mean())
            rows_out.append(
                {
                    "tier": n,
                    "units": int(m.sum()),
                    "positives": int(y[m].sum()),
                    "mean_predicted": _f(float(p[m].mean())),
                    "observed": _f(rate),
                    "observed_lo": _f(lo[2 * j]),
                    "observed_hi": _f(hi[2 * j]),
                    "lift": _f(rate / y.mean()) if y.mean() else None,
                    "lift_lo": _f(lo[2 * j + 1]),
                    "lift_hi": _f(hi[2 * j + 1]),
                }
            )
        out.append({"level": level, "mode": mode, "slope": _f(b), "tiers": rows_out})
    return out


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    engine = get_engine()
    with engine.connect() as conn:
        weights = _read_weights(conn)
    fps = score_fingerprint(engine)
    entry = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_tree": source_tree_hash(),
        "weights_hash": weights_hash(weights),
        "fingerprints": {k: fps[k] for k in ("tender_scores", "entity_scores", "score_weights")},
        "adr_sha256": hashlib.sha256(ADR.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
    }
    log = record_unseal(entry)  # recorded before the holdout is read
    with engine.connect() as conn:
        hold = load_labels(conn, HOLDOUT, unseal=True)
        dev = load_labels(conn, DEV)
        statuses = _statuses(conn)
        g = load_graph(conn)
        t_rows = {
            o: (float(r), float(a), float(eq))
            for o, r, a, eq in conn.execute(
                text("select ocid, rule_score, anomaly_score, equal_score from tender_scores")
            )
        }
        e_rows = {
            int(i): (s, b, float(r), float(a))
            for i, s, b, r, a in conn.execute(
                text("select entity_id, split, basis, rule_score, anomaly_score from entity_scores")
            )
        }
        sanctions = entity_sanctions(conn)
        complaints = {str(o) for (o,) in conn.execute(text("select distinct ocid from complaints"))}
        status = {
            str(o): (str(s or ""), str(b or o))
            for o, s, b in conn.execute(text("select ocid, status, buyer_id from tenders"))
        }
        calib = calibration_check(
            conn, hold, [e for e, r in e_rows.items() if r[0] == HOLDOUT and r[1] == "wins"]
        )

    # ---- tender-level scores
    tb = tender_baselines(statuses)
    t_scores: dict[str, dict[str, float]] = {
        "rules": {o: r[0] for o, r in t_rows.items()},
        "anomaly": {o: r[1] for o, r in t_rows.items()},
        "equal_weight": {o: r[2] for o, r in t_rows.items()},
        "tier_only": tb["tier_only"],
        "single_bidder": tb["single_bidder"],
    }
    # ---- entity-level scores (same roll-up as scoring)
    wins: dict[int, list[str]] = defaultdict(list)
    for ocid, p in sorted(g.processes.items()):
        if ocid in t_rows:
            for e in sorted(p.winners):
                wins[e].append(ocid)
    roll_rules = rollup(t_scores["rules"], wins)
    drift = max(abs(roll_rules[e] - e_rows[e][2]) for e in roll_rules if e in e_rows)
    if drift > 1e-4:
        raise SystemExit(f"roll-up does not reproduce entity_scores (max diff {drift})")
    e_scores: dict[str, dict[int, float]] = {
        "rules": {e: r[2] for e, r in e_rows.items()},
        "anomaly": {e: r[3] for e, r in e_rows.items()},
        **{k: rollup(t_scores[k], wins) for k in ("equal_weight", "tier_only", "single_bidder")},
        # Post hoc (added after the first unseal, ADR 0009 §5): volume alone, because the dev-split
        # check found the supplier anomaly score tracks the number of won tenders.
        "exposure": {e: float(len(os_)) for e, os_ in wins.items()},
    }
    hold_ents = sorted(e for e, r in e_rows.items() if r[0] == HOLDOUT and r[1] == "wins")
    dev_ents = sorted(e for e, r in e_rows.items() if r[0] == DEV and r[1] == "wins")
    paired = [
        ("rules", "single_bidder"),
        ("rules", "equal_weight"),
        ("anomaly", "single_bidder"),
        ("anomaly", "exposure"),
    ]

    entity_res = evaluate(_entity_set(hold_ents, hold.entity, e_scores), paired)
    tender_res = evaluate(_tender_set(hold, t_scores), paired[:3])
    signals = flag_signals(hold, statuses)

    # ---- sensitivity runs on the primary metric
    prim = {k: e_scores[k] for k in ("rules", "single_bidder")}
    sens: dict[str, Any] = {}
    prior = {
        e
        for e, rows in sanctions.items()
        if any(
            s.start_date
            and s.start_date < LATER_FROM
            and (is_debarment(s) or s.sanction_type.startswith("Amon"))
            for s in rows
        )
    }
    keep = [e for e in hold_ents if e not in prior]
    sens["without_prior_sanctions"] = {
        "removed": len(hold_ents) - len(keep),
        **evaluate(
            _entity_set(keep, hold.entity, prim),
            [("rules", "single_bidder")],
            metric=light_metric,
            names=LIGHT_NAMES,
        ),
    }
    reinstated_only = {
        e
        for e in hold_ents
        if hold.entity[e]
        and all(
            REINSTATED in s.status.lower()
            for s in sanctions.get(e, [])
            if is_debarment(s) and s.start_date >= LATER_FROM
        )
    }
    keep = [e for e in hold_ents if e not in reinstated_only]
    sens["without_reinstated_only_positives"] = {
        "removed": len(reinstated_only),
        **evaluate(
            _entity_set(keep, hold.entity, prim),
            [("rules", "single_bidder")],
            metric=light_metric,
            names=LIGHT_NAMES,
        ),
    }
    wide = rollup(widened_t04_scores(statuses), wins)
    sens["t04_widened_to_90"] = evaluate(
        _entity_set(
            hold_ents, hold.entity, {"rules": wide, "single_bidder": prim["single_bidder"]}
        ),
        [("rules", "single_bidder")],
        metric=light_metric,
        names=LIGHT_NAMES,
    )
    both_labels = {**dev.entity, **hold.entity}
    sens["dev_and_holdout"] = evaluate(
        _entity_set(
            dev_ents + hold_ents,
            both_labels,
            {k: e_scores[k] for k in ("rules", "anomaly", "single_bidder", "exposure")},
        ),
        [("rules", "single_bidder")],
        metric=light_metric,
        names=LIGHT_NAMES,
    )

    # ---- secondary labels (nothing was ever fitted on them, so every unit is usable)
    all_ents = sorted(dev_ents + hold_ents)
    warned = {
        e: any(
            s.sanction_type.startswith("Amon") and s.start_date >= LATER_FROM
            for s in sanctions.get(e, [])
        )
        for e in all_ents
    }
    sec: dict[str, Any] = {
        "warning_from_2024 (suppliers)": evaluate(
            _entity_set(
                all_ents, warned, {k: e_scores[k] for k in ("rules", "anomaly", "single_bidder")}
            ),
            metric=light_metric,
            names=LIGHT_NAMES,
        )
    }
    ocids = sorted(t_rows)
    for name, lab in (
        ("complaint (tenders)", {o: o in complaints for o in ocids}),
        ("cancelled (tenders)", {o: status[o][0] == "cancelled" for o in ocids}),
    ):
        es = EvalSet(
            np.array([float(lab[o]) for o in ocids]),
            [status[o][1] for o in ocids],  # buyer as cluster
            {
                k: np.array([t_scores[k][o] for o in ocids])
                for k in ("rules", "anomaly", "single_bidder")
            },
        )
        sec[name] = evaluate(es, metric=light_metric, names=LIGHT_NAMES)

    results = {
        "protocol": "docs/adr/0009-evaluation-protocol.md",
        "command": "make eval",
        "provenance": {
            "source_tree": entry["source_tree"],
            "dataset_sha256": dataset_hash("dncp-ocds-2024"),
            "sanctions_sha256": dataset_hash("dncp-sanctions"),
            "complaints_sha256": dataset_hash("dncp-complaints-2024"),
            "tools": tool_versions(),
            "fingerprints": fps,
            "weights_hash": entry["weights_hash"],
            "bootstrap": {"draws": stats.BOOTSTRAP, "seed": SEED, "cluster": "winning entity"},
        },
        "unseal": unseal_status(log),
        "entity": entity_res,
        "tender": tender_res,
        "flags": signals,
        "calibration_check": calib,
        "sensitivity": sens,
        "secondary_labels": sec,
    }
    RESULTS.write_text(
        json.dumps(results, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    p = entity_res["scores"]["rules"]["lift_at_10"]
    print(f"primary: supplier lift@10% {p['value']} ({p['lo']} to {p['hi']}); wrote {RESULTS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
