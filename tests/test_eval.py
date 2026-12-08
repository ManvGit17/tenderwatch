"""Evaluation metrics, bootstrap, unseal log and headline wording. Synthetic data only."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from sklearn.metrics import average_precision_score

from eval import stats
from eval.metrics import at_k, expected_hits, pr_auc, top_k
from eval.report import headline
from eval.run import LIGHT_NAMES, EvalSet, evaluate, light_metric, record_unseal, unseal_status

S = np.array([5.0, 4.0, 3.0, 3.0, 3.0, 1.0])
Y = np.array([1.0, 0.0, 1.0, 0.0, 0.0, 1.0])


def test_expected_hits_counts_a_split_tie_block_fractionally() -> None:
    assert expected_hits(S, Y, 2) == 1.0
    # top 3: 5, 4, then 1 slot in the tied block of three (one positive) -> 1 + 1/3
    assert expected_hits(S, Y, 3) == pytest.approx(1 + 1 / 3)
    assert expected_hits(S, Y, 5) == 2.0


def test_a_binary_score_gets_the_tie_average_not_the_sort_order() -> None:
    s = np.array([1.0, 1.0, 1.0, 1.0, 0.0, 0.0])
    y = np.array([0.0, 0.0, 1.0, 1.0, 0.0, 0.0])
    precision, recall, lift = at_k(s, y, 2 / 6)
    assert precision == pytest.approx(0.5) and recall == pytest.approx(0.5)
    assert lift == pytest.approx(1.5)


def test_top_k_rounds_up_and_is_at_least_one() -> None:
    assert top_k(1000, 0.10) == 100 and top_k(5, 0.01) == 1


def test_pr_auc_matches_sklearn_without_ties() -> None:
    rng = np.random.default_rng(1)
    s, y = rng.uniform(size=200), (rng.uniform(size=200) < 0.2).astype(float)
    assert pr_auc(s, y) == pytest.approx(average_precision_score(y, s))


def test_bootstrap_is_deterministic_and_paired_delta_of_identical_scores_is_zero() -> None:
    rng = np.random.default_rng(2)
    n = 300
    y = (rng.uniform(size=n) < 0.1).astype(float)
    s = rng.uniform(size=n)
    es = EvalSet(y, [i // 3 for i in range(n)], {"a": s, "b": s.copy()})
    r1 = evaluate(es, [("a", "b")], seed=7, metric=light_metric, names=LIGHT_NAMES)
    r2 = evaluate(es, [("a", "b")], seed=7, metric=light_metric, names=LIGHT_NAMES)
    assert r1 == r2
    delta = r1["paired"]["a - b"]["pr_auc"]
    assert delta["value"] == delta["lo"] == delta["hi"] == 0.0
    assert len(stats.cluster_indices([3, 1, 3, 2])) == 3


def test_unseal_log_appends_and_flags_changed_scores(tmp_path: Path) -> None:
    log_path = tmp_path / "log.json"
    base = {"weights_hash": "w", "fingerprints": {"t": "1"}, "adr_sha256": "a"}
    record_unseal({"time": "t1", **base}, log_path)
    log = record_unseal({"time": "t2", **base}, log_path)
    assert unseal_status(log)["clean"] and unseal_status(log)["reads"] == 2
    log = record_unseal({"time": "t3", **base, "fingerprints": {"t": "2"}}, log_path)
    st = unseal_status(log)
    assert not st["clean"] and st["first"]["time"] == "t1"


def _primary(value: float, lo: float, hi: float) -> dict[str, object]:
    return {
        "n": 2000, "positives": 60, "base_rate": 0.03,
        "scores": {"rules": {"lift_at_10": {"value": value, "lo": lo, "hi": hi},
                             "recall_at_10": {"value": value / 10, "lo": 0, "hi": 1}}},
    }  # fmt: skip


def test_headline_only_claims_lift_when_the_interval_is_above_one() -> None:
    assert "did not rank" in headline(_primary(1.2, 0.6, 1.9))
    assert "did not rank" in headline(_primary(0.5, 0.2, 0.9))
    claim = headline(_primary(2.5, 1.4, 3.6))
    assert "2.5" in claim and "more often than chance" in claim
