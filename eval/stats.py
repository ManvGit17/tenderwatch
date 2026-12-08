"""Cluster bootstrap shared by calibration and evaluation.

A supplier's tenders share one label, so tenders are not independent: intervals resample whole
clusters (winning entities, or buyers for buyer-level labels), never single tenders.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray

BOOTSTRAP = 1000
Arr = NDArray[np.float64]
Idx = NDArray[np.intp]


def _order(kv: tuple[Hashable, list[int]]) -> tuple[str, Any]:
    return (type(kv[0]).__name__, kv[0])


def cluster_indices(clusters: Sequence[Hashable]) -> list[Idx]:
    by: dict[Hashable, list[int]] = {}
    for i, c in enumerate(clusters):
        by.setdefault(c, []).append(i)
    return [np.array(v, dtype=np.intp) for _, v in sorted(by.items(), key=_order)]


def bootstrap(
    clusters: Sequence[Hashable],
    stat: Callable[[Idx], Arr],
    seed: int,
    n: int = BOOTSTRAP,
) -> Arr:
    """`n` cluster-bootstrap draws of `stat(indices)`, a vector per draw."""
    rng = np.random.default_rng(seed)
    groups = cluster_indices(clusters)
    draws = []
    for _ in range(n):
        pick = rng.integers(0, len(groups), len(groups))
        draws.append(stat(np.concatenate([groups[i] for i in pick])))
    return np.array(draws, dtype=float)


def ci(draws: Arr) -> tuple[Arr, Arr]:
    """95% percentile interval per column (NaN draws ignored)."""
    return np.nanpercentile(draws, 2.5, axis=0), np.nanpercentile(draws, 97.5, axis=0)
