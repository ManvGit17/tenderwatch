"""End to end on the synthetic ring: ingest -> resolve -> flags -> graph -> scores."""

from __future__ import annotations

from sqlalchemy import Engine, text

from tenderwatch.entities.resolve import rebuild as resolve
from tenderwatch.flags.run import rebuild as flags
from tenderwatch.graph.run import rebuild as graph
from tenderwatch.ingest.loader import load_releases
from tenderwatch.score.run import fingerprint, rebuild
from tests.db.test_graph_ring import CONSORTIUM, MEMBER, OTHER_MEMBER, _market


def test_scores_end_to_end_and_are_deterministic(db: Engine) -> None:
    load_releases(db, _market(), source_key="test-score-ring")
    resolve(db, {CONSORTIUM: frozenset({MEMBER, OTHER_MEMBER})})
    flags(db)
    graph(db)
    rebuild(db, "rules")
    rebuild(db, "anomaly")
    first = fingerprint(db)
    rebuild(db, "all")
    assert fingerprint(db) == first  # modes merge to the same tables as one full run

    with db.connect() as conn:
        n = conn.execute(text("select count(*) from processes")).scalar_one()
        scored = conn.execute(
            text(
                "select count(*) from tender_scores where rule_score is not null "
                "and anomaly_score is not null"
            )
        ).scalar_one()
        ring_g03 = conn.execute(
            text(
                "select count(*) from tender_graph_flags where flag_id = 'G03' and status = 'fired'"
            )
        ).scalar_one()
        g05 = (
            conn.execute(
                text(
                    "select ocid from tender_graph_flags where flag_id = 'G05' and status = 'fired'"
                )
            )
            .scalars()
            .all()
        )
        weights = conn.execute(text("select sum(weight) from score_weights")).scalar_one()
        by_basis: dict[str, int] = {
            str(b): int(n)
            for b, n in conn.execute(text("select basis, count(*) from entity_scores group by 1"))
        }
        ents = conn.execute(text("select count(*) from entity_scores")).scalar_one()
        reasons = conn.execute(
            text("select reasons_rule from tender_scores order by rule_score desc limit 1")
        ).scalar_one()
    assert n == scored == 41
    assert ring_g03 > 0  # the cover firm's pairs are consistent-loser pairs
    assert g05 == ["ocds-test-ring-099"]  # only the consortium-vs-member process
    assert abs(weights - 100.0) < 1e-3
    assert ents == sum(by_basis.values()) and by_basis["wins"] >= 5
    assert "G05" in reasons  # the heaviest fired flag leads the reasons
