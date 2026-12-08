"""Frozen-model scoring (ADR 0012) on the synthetic ring: same scores and tiers as the fit."""

from __future__ import annotations

from sqlalchemy import Engine, text

from tenderwatch.entities.resolve import rebuild as resolve
from tenderwatch.flags.run import rebuild as flags
from tenderwatch.graph.run import rebuild as graph
from tenderwatch.ingest.loader import load_releases
from tenderwatch.live import frozen as fz
from tenderwatch.score.run import fingerprint, freeze, rebuild
from tests.db.test_graph_ring import CONSORTIUM, MEMBER, OTHER_MEMBER, _market

COLS = "ocid, rule_score, rule_pct, equal_score, coverage, tier, n_fired, reasons_rule"
ECOLS = "entity_id, basis, n_tenders, share_fired, rule_score, tier, reasons_rule"


def _rows(db: Engine) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
    with db.connect() as conn:
        t = [tuple(r) for r in conn.execute(text(f"select {COLS} from tender_scores order by 1"))]
        e = [tuple(r) for r in conn.execute(text(f"select {ECOLS} from entity_scores order by 1"))]
    return t, e


def test_live_mode_with_the_frozen_fit_reproduces_the_fit(db: Engine) -> None:
    load_releases(db, _market(), source_key="test-live-score")
    resolve(db, {CONSORTIUM: frozenset({MEMBER, OTHER_MEMBER})})
    flags(db)
    graph(db)
    rebuild(db, "rules")
    fitted = _rows(db)
    weights_fp = fingerprint(db)["score_weights"]
    with db.connect() as conn:
        model = fz.from_json(fz.to_json(freeze(conn), {}))  # through JSON, as the live DB loads it

    rebuild(db, "live", model)
    assert _rows(db) == fitted
    assert fingerprint(db)["score_weights"] == weights_fp
    with db.connect() as conn:
        assert conn.execute(text("select count(anomaly_score) from tender_scores")).scalar() == 0


def test_live_mode_needs_a_frozen_model_and_only_live_takes_one(db: Engine) -> None:
    import pytest

    with pytest.raises(ValueError):
        rebuild(db, "live")
    with pytest.raises(ValueError):
        rebuild(db, "rules", fz.load())


def test_the_committed_frozen_model_is_the_preregistered_one() -> None:
    m = fz.load()
    assert fz.EXPECTED_WEIGHTS_HASH == "28658b6f5bf02394"
    assert len(m.weights) == 13 and m.tender_cuts[0] > m.tender_cuts[1] > 0
