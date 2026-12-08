"""Read side of the explanations table, for the console API (ADR 0011).

`best_explanation` rebuilds the unit's evidence packet from the current score, flag and graph
tables, then serves the newest model-validated row whose evidence hash still matches, only after it
passes `validate()` again. Otherwise (no model row, a stale evidence hash, or a row that no longer
validates) it serves the template, built fresh from the packet: a `fallback` or `template` row holds
the same deterministic text, so nothing is lost by rebuilding it. Raw model output is never read.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Connection, text

from tenderwatch.explain.evidence import Packet
from tenderwatch.explain.schema import Explanation
from tenderwatch.explain.template import build_template
from tenderwatch.explain.units import TEMPLATE_MODEL, unit_for
from tenderwatch.explain.validate import validate


@dataclass(frozen=True)
class Served:
    source: str  # model | template
    model: str | None  # model tag with digest, when source == "model"
    explanation: Explanation
    packet: Packet
    stale_rows: int  # stored rows ignored because the evidence changed since


def best_explanation(conn: Connection, kind: str, unit_id: str) -> Served | None:
    """The explanation to show for a high-tier unit, re-validated; None if not high tier."""
    unit = unit_for(conn, kind, unit_id)
    if unit is None:
        return None
    packet = unit.packet
    rows = conn.execute(
        text(
            "select model, status, evidence_hash, output_json from explanations "
            "where unit_kind = :k and unit_id = :u order by created_at desc, model"
        ),
        {"k": kind, "u": unit_id},
    ).all()
    stale = sum(1 for r in rows if r.evidence_hash != packet.evidence_hash)
    for r in rows:
        if (
            r.status == "validated"
            and r.model != TEMPLATE_MODEL
            and r.evidence_hash == packet.evidence_hash
        ):
            exp, issues = validate(r.output_json, packet)
            if exp is not None and not issues:
                return Served("model", str(r.model), exp, packet, stale)
    return Served("template", None, build_template(packet), packet, stale)
