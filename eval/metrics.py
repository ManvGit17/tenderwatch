"""Ranking metrics for evaluation (ADR 0009). Pure functions over numpy arrays.

precision@k, recall@k and lift@k are **tie-aware**: when the cutoff splits a block of equal
scores, each unit in the block counts as included with probability (slots left / block size), the
expected value of a random tie-break. Without this, a score with many ties (rule scores of 0, the
binary single-bidder baseline) would get an arbitrary precision from the sort order.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray
from sklearn.metrics import average_precision_score, roc_auc_score

Arr = NDArray[np.float64]


def expected_hits(scores: Arr, y: Arr, k: int) -> float:
    """Expected number of positives among the top `k` scores, ties broken at random."""
    if k <= 0:
        return 0.0
    order = np.argsort(-scores, kind="stable")
    s, yy = scores[order], y[order]
    hits, taken, i, n = 0.0, 0, 0, len(s)
    while i < n and taken < k:
        j = i
        while j < n and s[j] == s[i]:
            j += 1
        block, pos = j - i, float(yy[i:j].sum())
        room = k - taken
        if block <= room:
            hits += pos
            taken += block
        else:
            hits += pos * room / block
            taken = k
        i = j
    return hits


def top_k(n: int, frac: float) -> int:
    return max(1, math.ceil(n * frac - 1e-9))


def at_k(scores: Arr, y: Arr, frac: float) -> tuple[float, float, float]:
    """(precision, recall, lift) at the top `frac` of units."""
    n, npos = len(y), float(y.sum())
    if n == 0 or npos == 0:
        return float("nan"), float("nan"), float("nan")
    k = top_k(n, frac)
    hits = expected_hits(scores, y, k)
    precision = hits / k
    return precision, hits / npos, precision / (npos / n)


def auc(scores: Arr, y: Arr) -> float:
    return float(roc_auc_score(y, scores)) if 0 < y.sum() < len(y) else float("nan")


def pr_auc(scores: Arr, y: Arr) -> float:
    return float(average_precision_score(y, scores)) if y.sum() > 0 else float("nan")


KS = (0.01, 0.05, 0.10)


def metric_vector(scores: Arr, y: Arr) -> list[float]:
    """[AUC, PR-AUC, then precision, recall, lift for each k in KS]."""
    out = [auc(scores, y), pr_auc(scores, y)]
    for frac in KS:
        out += list(at_k(scores, y, frac))
    return out


METRIC_NAMES = ["auc", "pr_auc"] + [
    f"{m}_at_{round(100 * f)}" for f in KS for m in ("precision", "recall", "lift")
]
