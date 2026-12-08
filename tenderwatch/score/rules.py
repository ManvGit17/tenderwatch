"""The weighted-rule score: tender score, tiers, and the roll-up to supplier entities (ADR 0008).

`na` means the flag could not be evaluated. It adds nothing to the score (no evidence found, which
is not the same as evidence of absence) and lowers `coverage`, the share of total weight that could
be evaluated. A score with low coverage is a lower bound and is kept out of the "high" tier.
Nothing here reads a label.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from tenderwatch.flags.rules import FIRED, NA, FlagResult
from tenderwatch.score.weights import FLAG_IDS, FLAGS, Weight

LOW_COVERAGE = 0.4
HIGH_QUANTILE = 0.95  # "high" = top 5% of rankable units
ELEVATED_QUANTILE = 0.80  # "elevated" = the next 15%
TOP_REASONS = 3
SHRINK_M = 5  # a supplier's mean is pulled to the global mean as if it had 5 more typical tenders


@dataclass(frozen=True)
class TenderRule:
    score: float
    equal_score: float
    coverage: float
    n_fired: int
    reasons: str  # JSON

    @property
    def low_coverage(self) -> bool:
        return self.coverage < LOW_COVERAGE


def score_tender(results: Mapping[str, FlagResult], weights: Mapping[str, Weight]) -> TenderRule:
    fired = [f for f in FLAG_IDS if results.get(f, FlagResult(NA)).status == FIRED]
    evaluable = [f for f in FLAG_IDS if results.get(f, FlagResult(NA)).status != NA]
    score = sum(weights[f].weight for f in fired)
    coverage = sum(weights[f].weight for f in evaluable) / 100.0
    top = sorted(fired, key=lambda f: (-weights[f].weight, f))[:TOP_REASONS]
    reasons = [
        {
            "flag": f,
            "name": FLAGS[f][1],
            "weight": round(weights[f].weight, 3),
            "evidence": results[f].evidence,
        }
        for f in top
    ]
    return TenderRule(
        round(score, 6),
        round(100.0 * len(fired) / len(FLAG_IDS), 6),
        round(coverage, 6),
        len(fired),
        json.dumps(reasons, ensure_ascii=False),
    )


def percentile_ranks(values: Sequence[float]) -> list[float]:
    """Mid-rank percentile in [0, 1]; ties share their average rank (so many zeros stay equal)."""
    if not values:
        return []
    arr = np.asarray(values, dtype=float)
    srt = np.sort(arr)
    lo = np.searchsorted(srt, arr, side="left")
    hi = np.searchsorted(srt, arr, side="right")
    return [round(float(x), 6) for x in (lo + hi) / 2.0 / len(arr)]


def tier_cuts(scores: Sequence[float]) -> tuple[float, float]:
    """(high, elevated) score cut-offs: the 95th and 80th percentiles of the rankable scores."""
    if not scores:
        return float("inf"), float("inf")
    return float(np.quantile(scores, HIGH_QUANTILE)), float(np.quantile(scores, ELEVATED_QUANTILE))


def assign_tiers[K: Hashable](
    scores: Mapping[K, float], excluded: set[K], cuts: tuple[float, float] | None = None
) -> dict[K, str]:
    """high = top 5%, elevated = next 15% of the rankable units (score > 0); cutoffs are fixed
    quantiles, never tuned on labels. `excluded` units (low coverage) get no ranked tier.
    `cuts` fixes the (high, elevated) cut-offs instead, as the live database does (ADR 0012)."""
    rankable = [s for k, s in scores.items() if k not in excluded]
    out: dict[K, str] = {}
    hi_cut, el_cut = cuts if cuts is not None else tier_cuts(rankable)
    for k, s in scores.items():
        if k in excluded:
            out[k] = "low_coverage"
        elif s > 0 and s >= hi_cut:
            out[k] = "high"
        elif s > 0 and s >= el_cut:
            out[k] = "elevated"
        else:
            out[k] = "other"
    return out


def shrunk_mean(values: Sequence[float], global_mean: float, m: int = SHRINK_M) -> float:
    """Empirical-Bayes mean: (n * mean + m * global) / (n + m). Neither max (rewards volume) nor
    a plain mean (lets one tender swing a small firm)."""
    n = len(values)
    return (sum(values) + m * global_mean) / (n + m)


@dataclass(frozen=True)
class EntityRule:
    score: float
    n_tenders: int
    share_fired: float
    basis: str
    reasons: str  # JSON


def rollup_entity(
    tender_scores: Sequence[float],
    tender_flags: Sequence[Mapping[str, FlagResult]],
    global_mean: float,
    weights: Mapping[str, Weight],
    basis: str,
) -> EntityRule:
    n = len(tender_scores)
    counts: Counter[str] = Counter()
    any_fired = 0
    for res in tender_flags:
        fired = [f for f in FLAG_IDS if res.get(f, FlagResult(NA)).status == FIRED]
        counts.update(fired)
        any_fired += bool(fired)
    top = sorted(counts, key=lambda f: (-weights[f].weight * counts[f], f))[:TOP_REASONS]
    reasons = [
        {
            "flag": f,
            "name": FLAGS[f][1],
            "weight": round(weights[f].weight, 3),
            "n_fired": counts[f],
            "n_tenders": n,
        }
        for f in top
    ]
    return EntityRule(
        round(shrunk_mean(tender_scores, global_mean), 6),
        n,
        round(any_fired / n, 6) if n else 0.0,
        basis,
        json.dumps(reasons, ensure_ascii=False),
    )
