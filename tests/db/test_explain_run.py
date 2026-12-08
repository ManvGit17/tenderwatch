"""Explanations end to end on the synthetic ring, with a fake model (no LLM)."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Engine, text

from tenderwatch.entities.resolve import rebuild as resolve
from tenderwatch.explain.client import Completion
from tenderwatch.explain.run import TEMPLATE_MODEL, explain_units, supplier_units, tender_units
from tenderwatch.explain.template import build_template
from tenderwatch.explain.validate import validate
from tenderwatch.flags.run import fingerprint as flags_fp
from tenderwatch.flags.run import rebuild as flags
from tenderwatch.graph.run import fingerprint as graph_fp
from tenderwatch.graph.run import rebuild as graph
from tenderwatch.ingest.loader import load_releases
from tenderwatch.score.run import fingerprint as score_fp
from tenderwatch.score.run import rebuild as score
from tests.db.test_graph_ring import CONSORTIUM, MEMBER, OTHER_MEMBER, _market


class TemplateEcho:
    """A fake model that answers with the template of the packet in the user message."""

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> Completion:
        self.calls += 1
        return Completion(json.dumps(self.answers.pop(0)), 10, 5, 3)

    answers: list[dict[str, Any]]


def _fps(db: Engine) -> dict[str, Any]:
    return {"flags": flags_fp(db), **graph_fp(db), **score_fp(db)}


def test_explanations_are_stored_cached_and_leave_scores_alone(db: Engine) -> None:
    load_releases(db, _market(), source_key="test-explain-ring")
    resolve(db, {CONSORTIUM: frozenset({MEMBER, OTHER_MEMBER})})
    flags(db)
    graph(db)
    score(db, "rules")
    before = _fps(db)

    with db.connect() as conn:
        units = tender_units(conn) + supplier_units(conn)
    assert units and {u.kind for u in units} == {"tender", "supplier"}
    for u in units:
        assert u.unit_id not in u.packet.canonical()

    assert explain_units(db, units, None, TEMPLATE_MODEL, "template v1") == {"template": len(units)}
    assert explain_units(db, units, None, TEMPLATE_MODEL, "template v1") == {"cached": len(units)}

    fake = TemplateEcho()
    fake.answers = [build_template(u.packet).model_dump() for u in units]
    counts = explain_units(db, units, fake, "fake@000000000000", "fake")
    assert counts == {"validated": len(units)} and fake.calls == len(units)
    assert explain_units(db, units, fake, "fake@000000000000", "fake") == {"cached": len(units)}
    assert fake.calls == len(units)  # the second run made no calls

    by_id = {(u.kind, u.unit_id): u.packet for u in units}
    with db.connect() as conn:
        rows = conn.execute(
            text("select unit_kind, unit_id, status, output_json from explanations")
        ).all()
    assert len(rows) == 2 * len(units)
    for kind, uid, _status, out in rows:
        assert validate(out, by_id[(kind, uid)])[1] == []
    assert _fps(db) == before
