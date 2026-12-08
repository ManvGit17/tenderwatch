"""Scoring, folds, anomaly model and leakage guards. All data here is synthetic."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from eval.calibrate.run import Unit, cv_predictions, platt, predict
from eval.labels import load_labels
from tenderwatch.flags.rules import CLEAR, FIRED, NA, FlagResult
from tenderwatch.score import anomaly as anom
from tenderwatch.score.folds import (
    DEV,
    DEV_FOLDS,
    HOLDOUT,
    PURGED,
    UNLABELLED,
    entity_fold,
    entity_split,
    tender_split,
)
from tenderwatch.score.rules import assign_tiers, percentile_ranks, score_tender, shrunk_mean
from tenderwatch.score.weights import FLAG_IDS, SURPRISAL_CAP, compute_weights, surprisal

ROOT = Path(__file__).resolve().parents[1]

COUNTS = {
    "T01": (3470, 10000), "T02": (500, 10000), "T03": (280, 10000), "T04": (570, 6000),
    "T05": (140, 6000), "T06": (2000, 10000), "T07": (400, 10000), "T08": (270, 10000),
    "T09": (50, 10000), "G02": (0, 9000), "G03": (200, 9000), "G04": (500, 9000),
    "G05": (25, 9000),
}  # fmt: skip
W = compute_weights(COUNTS)


def _res(**kw: str) -> dict[str, FlagResult]:
    return {f: FlagResult(kw.get(f, CLEAR)) for f in FLAG_IDS}


def test_weights_sum_to_100_and_cap_surprisal() -> None:
    assert sum(w.weight for w in W.values()) == pytest.approx(100.0, abs=1e-3)
    assert surprisal(0.0) == SURPRISAL_CAP  # a flag that never fired does not get infinite weight
    assert surprisal(None) == 0.0
    assert W["T09"].surprisal == SURPRISAL_CAP > W["T01"].surprisal > 0


def test_rare_flag_outweighs_common_one_at_equal_tier_but_tier_still_counts() -> None:
    assert W["T09"].weight > W["T07"].weight  # same tier 2, rarer
    assert W["T06"].weight < W["T01"].weight  # a 20%-rate tier-1 heuristic stays weak


def test_na_adds_nothing_lowers_coverage_and_is_not_clear() -> None:
    clear = score_tender(_res(), W)
    unknown = score_tender(_res(T01=NA, T02=NA), W)
    assert clear.score == unknown.score == 0.0
    assert clear.coverage == pytest.approx(1.0)
    assert unknown.coverage == pytest.approx(1.0 - (W["T01"].weight + W["T02"].weight) / 100)
    assert score_tender(_res(**dict.fromkeys(FLAG_IDS, NA)), W).low_coverage


def test_planted_multi_flag_tender_outranks_single_flag_tenders() -> None:
    planted = score_tender(_res(T01=FIRED, T03=FIRED, G03=FIRED), W)
    singles = [score_tender(_res(**{f: FIRED}), W) for f in FLAG_IDS]
    assert planted.score > max(s.score for s in singles)
    assert planted.n_fired == 3 and "T03" in planted.reasons


def test_shrinkage_pulls_small_samples_to_the_global_mean() -> None:
    assert shrunk_mean([100.0], 5.0) < 25.0
    assert shrunk_mean([100.0] * 50, 5.0) > 90.0


def test_tiers_use_fixed_quantiles_and_exclude_low_coverage() -> None:
    scores = {f"t{i}": float(i) for i in range(100)}
    tiers = assign_tiers(scores, {"t99"})
    assert tiers["t99"] == "low_coverage"
    assert tiers["t98"] == "high" and tiers["t50"] == "other" and tiers["t0"] == "other"
    assert list(tiers.values()).count("high") <= 6


def test_percentile_ranks_share_ties() -> None:
    r = percentile_ranks([0.0, 0.0, 0.0, 5.0])
    assert r[0] == r[1] == r[2] < r[3]


def test_split_is_deterministic_and_purges_straddlers() -> None:
    ids = range(1, 2001)
    assert [entity_fold(i) for i in ids] == [entity_fold(i) for i in ids]
    share = sum(entity_split(i) == DEV for i in ids) / 2000
    assert 0.35 < share < 0.45
    dev = next(i for i in ids if entity_split(i) == DEV)
    hold = next(i for i in ids if entity_split(i) == HOLDOUT)
    assert tender_split([dev]) == DEV and tender_split([hold, hold]) == HOLDOUT
    assert tender_split([dev, hold]) == PURGED and tender_split([]) == UNLABELLED


def test_holdout_labels_are_sealed() -> None:
    with pytest.raises(PermissionError):
        load_labels(None, HOLDOUT)  # type: ignore[arg-type]


def test_score_package_never_touches_labels() -> None:
    banned = re.compile(
        r"(^|\s)(from|import)\s+eval\b|dncp_sanctions|\bcomplaints\b|sanctions\.csv"
    )
    for path in (ROOT / "tenderwatch" / "score").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        code = "\n".join(ln for ln in text.splitlines() if not ln.strip().startswith(("#", '"""')))
        code = re.sub(r'""".*?"""', "", code, flags=re.S)
        assert not banned.search(code), f"{path.name} touches a label source"


def test_forbidden_feature_names_are_rejected() -> None:
    with pytest.raises(ValueError):
        anom.FeatureSet(["a"], ["has_complaint"], {}, np.zeros((1, 1)), [0.0], [0])


def _planted_matrix() -> anom.FeatureSet:
    rng = np.random.default_rng(3)
    n = 400
    x = rng.uniform(0.3, 0.7, size=(n, 3))
    x[0] = [0.99, 0.5, 0.5]  # one tender extreme on feature 0 only
    names = ["log_estimate", "n_bidders", "window_days"]
    return anom.FeatureSet(
        [f"t{i:03d}" for i in range(n)], names, {k: k for k in names}, x, [0.5] * 3, [0, 1, 2]
    )


def test_anomaly_ranks_planted_outlier_first_and_names_the_feature() -> None:
    fs = _planted_matrix()
    pct, reasons = anom.fit_and_score(fs, seed=1)
    assert pct[0] == max(pct)
    assert '"feature": "log_estimate"' in reasons[0].split("}")[0]
    again, again_reasons = anom.fit_and_score(fs, seed=1)
    assert again == pct and again_reasons == reasons  # deterministic


def test_group_percentiles_use_peer_groups_and_neutral_for_missing() -> None:
    vals: list[float | None] = [float(i) for i in range(40)] + [None] + [1.0] * 5
    groups = ["big"] * 41 + ["tiny"] * 5  # 'tiny' is pooled as 'other'
    out = anom.group_percentiles(vals, groups)
    assert out[40] == 0.5 and out[39] > out[0]


def test_platt_is_increasing_for_an_informative_score_and_cv_ignores_test_folds() -> None:
    rng = np.random.default_rng(5)
    units = []
    for i in range(1, 801):
        score = float(rng.uniform())
        label = int(rng.uniform() < 0.02 + 0.3 * score * score)
        units.append(Unit(str(i), score, label, i, frozenset({entity_fold(i) % 4}), "other", None))
    x = np.array([u.x for u in units])
    y = np.array([u.y for u in units], dtype=float)
    a, b = platt(x, y)
    assert b > 0 and predict(a, b, np.array([0.9]))[0] > predict(a, b, np.array([0.1]))[0]
    p = cv_predictions(units)
    k = sorted(DEV_FOLDS)[0]
    test = np.array([k in u.folds for u in units])
    a2, b2 = platt(x[~test], y[~test])
    assert p[test] == pytest.approx(predict(a2, b2, x[test]))
