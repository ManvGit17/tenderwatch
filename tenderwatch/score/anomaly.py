"""Unsupervised anomaly score: an isolation forest over label-free features (ADR 0008).

Features are flag outcomes (fired and evaluable kept as separate columns, so `na` is never
imputed as clear) plus continuous facts ranked *within a peer group* (procedure type for tenders,
entity kind for suppliers), so a tender is odd for its procedure, not because its procedure is rare.
Reasons come from occlusion: replace one feature by its neutral value, re-score, and report the
features whose neutralisation lowers the anomaly most. That is an approximation, not SHAP.
No complaint, cancellation, status or sanction field is ever a feature (`FORBIDDEN`).
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from sklearn.ensemble import IsolationForest

from tenderwatch.score.rules import percentile_ranks

SEED = 20261207
N_ESTIMATORS = 300
MIN_PEER_GROUP = 30
TOP_REASONS = 3
NEUTRAL_RANK = 0.5

# Feature names must never contain these: they are labels or label-adjacent (ADR 0003).
FORBIDDEN = ("complaint", "cancel", "status", "sanction", "debar", "warning", "protest")

Matrix = NDArray[np.float64]


def group_percentiles(values: Sequence[float | None], groups: Sequence[str]) -> list[float]:
    """Percentile rank of each value within its peer group; missing values get the neutral 0.5.
    Groups smaller than MIN_PEER_GROUP are pooled as 'other'."""
    size: dict[str, int] = defaultdict(int)
    for g in groups:
        size[g] += 1
    pooled = [g if size[g] >= MIN_PEER_GROUP else "other" for g in groups]
    idx: dict[str, list[int]] = defaultdict(list)
    for i, (v, g) in enumerate(zip(values, pooled, strict=True)):
        if v is not None:
            idx[g].append(i)
    out = [NEUTRAL_RANK] * len(values)
    for members in idx.values():
        ranks = percentile_ranks([float(values[i]) for i in members])  # type: ignore[arg-type]
        for i, r in zip(members, ranks, strict=True):
            out[i] = r
    return out


@dataclass(frozen=True)
class FeatureSet:
    ids: list[str]
    names: list[str]
    labels: dict[str, str]  # feature name -> plain-language label
    matrix: Matrix
    neutral: list[float]  # value that means "unremarkable" for each column
    explain: list[int]  # columns allowed in reasons

    def __post_init__(self) -> None:
        for n in self.names:
            if any(bad in n.lower() for bad in FORBIDDEN):
                raise ValueError(f"feature {n} is a label or label-adjacent (ADR 0003)")


def fit_and_score(fs: FeatureSet, seed: int = SEED) -> tuple[list[float], list[str]]:
    """Anomaly percentile (0-100, higher = more unusual) and top-3 reasons (JSON) per row."""
    forest = IsolationForest(
        n_estimators=N_ESTIMATORS, contamination="auto", random_state=seed, n_jobs=1
    )
    forest.fit(fs.matrix)
    base = -forest.score_samples(fs.matrix)
    pct = [round(100.0 * p, 6) for p in percentile_ranks(base.tolist())]
    gains = np.zeros((len(fs.ids), len(fs.explain)))
    for k, j in enumerate(fs.explain):
        occluded = fs.matrix.copy()
        occluded[:, j] = fs.neutral[j]
        gains[:, k] = base - (-forest.score_samples(occluded))
    reasons = []
    for i in range(len(fs.ids)):
        order = sorted(range(len(fs.explain)), key=lambda k: (-gains[i, k], fs.explain[k]))
        top = [k for k in order[:TOP_REASONS] if gains[i, k] > 1e-9]
        reasons.append(
            json.dumps(
                [
                    {
                        "feature": fs.names[fs.explain[k]],
                        "label": fs.labels[fs.names[fs.explain[k]]],
                        "contribution": round(float(gains[i, k]), 5),
                        "value": round(float(fs.matrix[i, fs.explain[k]]), 4),
                    }
                    for k in top
                ],
                ensure_ascii=False,
            )
        )
    return pct, reasons
