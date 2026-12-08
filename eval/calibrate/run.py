"""Calibrate the scores on the development split and report the result (make calibrate).

Fits a two-parameter logistic (Platt) map from a score's percentile rank to the label rate, on
`dev` entities only. The holdout stays sealed for the evaluation (eval/labels.py). Because dev
set has few positive suppliers, every interval is a cluster bootstrap (resampling winning
entities, 1,000 draws, seeded), not a per-tender binomial interval. The reliability curve uses
leave-one-fold-out predictions inside dev, so it is not an in-sample fit.

Output: docs/calibration.md (aggregate; no entity named), docs/calibration-*.svg, and the
`score_calibration` table. Weights and tiers are not tuned here and are never chosen from labels.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sqlalchemy import Connection, text

from eval import stats
from eval.labels import Labels, load_labels
from eval.stats import ci
from tenderwatch.db import get_engine
from tenderwatch.privacy import write_reports
from tenderwatch.provenance import stamp
from tenderwatch.score.folds import DEV, DEV_FOLDS, entity_fold

SEED = 20261208
BOOTSTRAP = 1000
MIN_POSITIVES = 10
DOCS = "calibration.md"
Arr = NDArray[np.float64]


@dataclass
class Unit:
    key: str
    x: float  # score percentile rank, 0-1
    y: int
    cluster: int  # winning entity (tender) or the entity itself
    folds: frozenset[int]
    tier: str
    coverage: float | None
    vol: float = 0.0  # supplier level: number of won tenders (exposure baseline)


def _tier_from_pct(score_pct: float) -> str:
    return "high" if score_pct >= 95 else "elevated" if score_pct >= 80 else "other"


def collect(conn: Connection, labels: Labels, level: str, mode: str) -> list[Unit]:
    units: list[Unit] = []
    if level == "tender":
        rows = conn.execute(
            text(
                "select ocid, rule_pct, anomaly_score, tier, coverage from tender_scores "
                "where split = :s"
            ),
            {"s": DEV},
        )
        for ocid, rule_pct, anomaly, tier, coverage in rows:
            if ocid not in labels.tender:
                continue
            x = float(rule_pct) if mode == "rules" else float(anomaly) / 100.0
            t = str(tier) if mode == "rules" else _tier_from_pct(float(anomaly))
            ws = labels.tender_winners[ocid]
            units.append(
                Unit(
                    ocid,
                    x,
                    int(labels.tender[ocid]),
                    labels.tender_cluster[ocid],
                    frozenset(entity_fold(e) for e in ws),
                    t,
                    float(coverage),
                )
            )
    else:
        rows = conn.execute(
            text(
                "select entity_id, rule_pct, anomaly_score, tier, n_tenders from entity_scores "
                "where split = :s and basis = 'wins'"
            ),
            {"s": DEV},
        )
        for eid, rule_pct, anomaly, tier, n_tenders in rows:
            x = float(rule_pct) if mode == "rules" else float(anomaly) / 100.0
            t = str(tier) if mode == "rules" else _tier_from_pct(float(anomaly))
            units.append(
                Unit(
                    str(eid),
                    x,
                    int(labels.entity[int(eid)]),
                    int(eid),
                    frozenset({entity_fold(int(eid))}),
                    t,
                    None,
                    float(n_tenders),
                )
            )
    return sorted(units, key=lambda u: u.key)


def platt(x: Arr, y: Arr) -> tuple[float, float]:
    model = LogisticRegression(C=1e6, solver="lbfgs", max_iter=1000)
    model.fit(x.reshape(-1, 1), y)
    return float(model.intercept_[0]), float(model.coef_[0][0])


def predict(a: float, b: float, x: Arr) -> Arr:
    return 1.0 / (1.0 + np.exp(-(a + b * x)))


def cv_predictions(units: Sequence[Unit]) -> Arr:
    """Leave-one-fold-out inside dev: a unit is predicted by a map fitted on units that share no
    entity fold with it, so its supplier's label is never in the fit."""
    x = np.array([u.x for u in units])
    y = np.array([u.y for u in units], dtype=float)
    out = np.zeros(len(units))
    for k in sorted(DEV_FOLDS):
        test = np.array([k in u.folds for u in units])
        train = ~test
        if y[train].sum() < 2 or test.sum() == 0:
            out[test] = y.mean()
            continue
        a, b = platt(x[train], y[train])
        out[test] = predict(a, b, x[test])
    return out


def bootstrap(units: Sequence[Unit], stat: Callable[[NDArray[np.intp]], Arr]) -> Arr:
    """Cluster-bootstrap draws of `stat(indices)`; resamples winning entities (eval/stats.py)."""
    return stats.bootstrap([u.cluster for u in units], stat, SEED, BOOTSTRAP)


def _rate(y: Arr, idx: NDArray[np.intp]) -> float:
    return float(y[idx].mean()) if len(idx) else float("nan")


def auc(x: Arr, y: Arr, idx: NDArray[np.intp]) -> float:
    yy = y[idx]
    return float(roc_auc_score(yy, x[idx])) if 0 < yy.sum() < len(yy) else float("nan")


def tier_table(units: Sequence[Unit], tiers: Sequence[str]) -> list[dict[str, Any]]:
    y = np.array([u.y for u in units], dtype=float)
    base = float(y.mean())
    members = {t: np.array([u.tier == t for u in units]) for t in tiers}

    def stat(idx: NDArray[np.intp]) -> Arr:
        mask_y = y[idx]
        t_arr = np.array([units[i].tier for i in idx])
        overall = mask_y.mean()
        out = []
        for t in tiers:
            m = t_arr == t
            r = mask_y[m].mean() if m.any() else np.nan
            out += [r, r / overall if overall > 0 else np.nan]
        return np.array(out)

    lo, hi = ci(bootstrap(units, stat))
    rows = []
    for k, t in enumerate(tiers):
        m = members[t]
        rate = float(y[m].mean()) if m.any() else float("nan")
        rows.append(
            {
                "tier": t,
                "units": int(m.sum()),
                "positives": int(y[m].sum()),
                "rate": rate,
                "rate_lo": float(lo[2 * k]),
                "rate_hi": float(hi[2 * k]),
                "lift": rate / base if base else float("nan"),
                "lift_lo": float(lo[2 * k + 1]),
                "lift_hi": float(hi[2 * k + 1]),
            }
        )
    return rows


def decile_table(units: Sequence[Unit], p_cv: Arr) -> list[dict[str, Any]]:
    x = np.array([u.x for u in units])
    y = np.array([u.y for u in units], dtype=float)
    edges = np.linspace(0, 1, 11)
    which = np.minimum(np.digitize(x, edges[1:-1]), 9)

    def stat(idx: NDArray[np.intp]) -> Arr:
        w, yy = which[idx], y[idx]
        return np.array([yy[w == d].mean() if (w == d).any() else np.nan for d in range(10)])

    lo, hi = ci(bootstrap(units, stat))
    rows = []
    for d in range(10):
        m = which == d
        if not m.any():
            continue
        rows.append(
            {
                "decile": d + 1,
                "units": int(m.sum()),
                "mean_p": float(p_cv[m].mean()),
                "rate": float(y[m].mean()),
                "lo": float(lo[d]),
                "hi": float(hi[d]),
            }
        )
    return rows


def reliability_svg(rows: list[dict[str, float]], title: str) -> str:
    size, pad = 360, 48
    top = max(
        0.05, max(r["hi"] for r in rows if r["hi"] == r["hi"]), max(r["mean_p"] for r in rows)
    )
    top = min(1.0, round(top * 1.15 + 0.005, 2))

    def px(v: float) -> float:
        return pad + (size - 2 * pad) * v / top

    def py(v: float) -> float:
        return size - pad - (size - 2 * pad) * v / top

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{size}" '
        f'height="{size}" font-family="sans-serif" font-size="10">',
        f'<rect width="{size}" height="{size}" fill="white"/>',
        f'<text x="{size / 2}" y="16" text-anchor="middle" font-size="11">{title}</text>',
        f'<line x1="{px(0)}" y1="{py(0)}" x2="{px(top)}" y2="{py(top)}" stroke="#999" '
        f'stroke-dasharray="4 3"/>',
        f'<line x1="{px(0)}" y1="{py(0)}" x2="{px(top)}" y2="{py(0)}" stroke="black"/>',
        f'<line x1="{px(0)}" y1="{py(0)}" x2="{px(0)}" y2="{py(top)}" stroke="black"/>',
        f'<text x="{size / 2}" y="{size - 8}" text-anchor="middle">predicted rate '
        f"(held-out fold)</text>",
        f'<text x="12" y="{size / 2}" transform="rotate(-90 12 {size / 2})" '
        f'text-anchor="middle">observed rate in dev</text>',
        f'<text x="{px(top)}" y="{py(0) + 12}" text-anchor="end">{top:.0%}</text>',
        f'<text x="{px(0) - 4}" y="{py(top) + 4}" text-anchor="end">{top:.0%}</text>',
    ]
    for r in rows:
        x = px(r["mean_p"])
        out.append(
            f'<line x1="{x:.1f}" y1="{py(r["lo"]):.1f}" x2="{x:.1f}" y2="{py(r["hi"]):.1f}" '
            f'stroke="#2a6fb0"/><circle cx="{x:.1f}" cy="{py(r["rate"]):.1f}" r="3.5" '
            f'fill="#2a6fb0"/>'
        )
    out.append("</svg>")
    return "\n".join(out) + "\n"


def coverage_table(units: Sequence[Unit]) -> list[tuple[str, int, int, float]]:
    bands = [("< 0.4", 0.0, 0.4), ("0.4 to 0.8", 0.4, 0.8), ("0.8 and above", 0.8, 1.01)]
    out = []
    for name, lo, hi in bands:
        sel = [u for u in units if u.coverage is not None and lo <= u.coverage < hi]
        if sel:
            out.append((name, len(sel), sum(u.y for u in sel), sum(u.y for u in sel) / len(sel)))
    return out


def _fmt(v: float) -> str:
    return "n/a" if v != v else f"{v:.3f}"


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    engine = get_engine()
    sections: list[str] = []
    fits: list[dict[str, object]] = []
    with engine.begin() as conn:
        labels = load_labels(conn, DEV)  # holdout is never requested here
        conn.execute(text("delete from score_calibration"))
        for level in ("tender", "entity"):
            for mode in ("rules", "anomaly"):
                units = collect(conn, labels, level, mode)
                y = np.array([u.y for u in units], dtype=float)
                x = np.array([u.x for u in units])
                n_pos = int(y.sum())
                head = f"### {level.capitalize()} level, {mode} score"
                if n_pos < MIN_POSITIVES:
                    sections.append(f"{head}\n\nOnly {n_pos} positives in dev: not fitted.\n")
                    continue
                a, b = platt(x, y)
                conn.execute(
                    text(
                        "insert into score_calibration (level, mode, method, intercept, slope, "
                        "n_units, n_positive, fitted_on) values "
                        "(:l, :m, 'platt-on-percentile-rank', :a, :b, :n, :p, 'dev')"
                    ),
                    {"l": level, "m": mode, "a": a, "b": b, "n": len(units), "p": n_pos},
                )
                p_cv = cv_predictions(units)

                def auc_stat(idx: NDArray[np.intp], x: Arr = x, y: Arr = y) -> Arr:
                    return np.array([auc(x, y, idx)])

                draws = bootstrap(units, auc_stat)
                a_lo, a_hi = ci(draws)
                tiers = ("high", "elevated", "other") + (
                    ("low_coverage",) if level == "tender" and mode == "rules" else ()
                )
                tt = tier_table(units, tiers)
                dt = decile_table(units, p_cv)
                svg_name = f"calibration-{level}-{mode}.svg"
                write_svg(svg_name, reliability_svg(dt, f"{level} / {mode}"))
                lines = [
                    head,
                    "",
                    f"Dev units {len(units):,}; positives {n_pos:,} in "
                    f"{len({u.cluster for u in units if u.y}):,} winning entities; base rate "
                    f"{y.mean():.3f}. Map: p = 1 / (1 + exp(-({a:.3f} + {b:.3f} x))), x = score "
                    f"percentile rank. AUC {_fmt(auc(x, y, np.arange(len(y))))} "
                    f"(95% cluster-bootstrap {_fmt(float(a_lo[0]))} to {_fmt(float(a_hi[0]))}).",
                    "",
                    "| Tier | Units | Positives | Label rate (95% CI) | Lift (95% CI) |",
                    "|---|---:|---:|---|---|",
                ]
                for r in tt:
                    lines.append(
                        f"| {r['tier']} | {r['units']:,} | {r['positives']:,} | "
                        f"{_fmt(float(r['rate']))} ({_fmt(float(r['rate_lo']))} to "
                        f"{_fmt(float(r['rate_hi']))}) | {_fmt(float(r['lift']))} "
                        f"({_fmt(float(r['lift_lo']))} to {_fmt(float(r['lift_hi']))}) |"
                    )
                high = tt[0]
                verdict = (
                    "High tier shows a label rate above the dev base rate (lift interval above 1)."
                    if float(high["lift_lo"]) > 1.0
                    else "No lift demonstrated for the high tier on dev: its lift interval "
                    "includes or lies below 1.0. Reported as found; nothing was retuned."
                )
                lines.insert(4, f"Verdict: {verdict}")
                lines.insert(5, "")
                if level == "entity":
                    vol = np.array([u.vol for u in units])
                    lines.insert(
                        6,
                        "Exposure check (informational, not used for selection): AUC of the "
                        f"number of won tenders alone is {_fmt(auc(vol, y, np.arange(len(y))))}.",
                    )
                    lines.insert(7, "")
                lines += [
                    "",
                    "| Score decile | Units | Mean predicted (held-out fold) | Observed (95% CI) |",
                    "|---:|---:|---:|---|",
                ]
                for r in dt:
                    lines.append(
                        f"| {int(r['decile'])} | {int(r['units']):,} | {r['mean_p']:.3f} | "
                        f"{r['rate']:.3f} ({_fmt(r['lo'])} to {_fmt(r['hi'])}) |"
                    )
                if level == "tender" and mode == "rules":
                    lines += [
                        "",
                        "| Coverage band | Units | Positives | Rate |",
                        "|---|---:|---:|---:|",
                    ]
                    for name, n, pos, rate in coverage_table(units):
                        lines.append(f"| {name} | {n:,} | {pos:,} | {rate:.3f} |")
                lines += ["", f"![reliability]({svg_name})", ""]
                sections.append("\n".join(lines))
                fits.append({"level": level, "mode": mode, "auc": auc(x, y, np.arange(len(y)))})
    body = [
        "# Calibration on the development split",
        "",
        "Generated by `make calibrate` (`eval/calibrate/run.py`). Do not edit by hand. Decisions: "
        "[ADR 0008](adr/0008-scoring-and-calibration.md).",
        "",
        stamp(),
        "",
        "> A score is a risk indicator for review, not a finding of wrongdoing. The label is a "
        "DNCP debarment that started after the award: a lagging, partial label (ADR 0003).",
        "",
        "Only the development split (40% of entities, chosen by a fixed hash before any label was "
        "read) is used here. The holdout is sealed for the evaluation; this page reports no label "
        "count for it. Weights and tier cutoffs are fixed and are not tuned on these labels. "
        "Intervals resample winning entities (1,000 draws, seed 20261208), because a supplier's "
        "tenders share one label.",
        "",
        "Reading the tables: lift is a tier's label rate divided by the dev base rate. A "
        "confidence interval that includes 1.0 means this split cannot tell the tier from "
        "average. Percentile ranks of tied scores are shared, so many zero-score tenders sit in "
        "the lower deciles.",
        "",
        *sections,
    ]
    write_reports(DOCS, "\n".join(body) + "\n", "\n".join(body) + "\n")
    print(f"wrote docs/{DOCS}: {fits}")
    return 0


def write_svg(name: str, svg: str) -> bool:
    from tenderwatch.settings import get_settings

    path = get_settings().data_root / "docs" / name
    path.write_text(svg, encoding="utf-8", newline="\n")
    return True


if __name__ == "__main__":
    raise SystemExit(main())
