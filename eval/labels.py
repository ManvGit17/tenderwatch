"""Ground-truth labels for evaluation (ADR 0003). The only module that turns sanctions into labels.

Labels are never score inputs: `tenderwatch/score/` must not import this module (tested).
Entity and tender labels are returned **per split**; the holdout split is sealed. Calibration
may only ask for `dev`. The evaluation asks for `holdout` with `unseal=True` exactly once
and records that it did. The seal is a process control, not a technical wall.

Entity label: a not-revoked DNCP debarment starting on or after 2024-01-01 (ADR 0003 §1).
Tender label: some winning entity has such a debarment starting **after the tender's award date**
(ADR 0003 §1, the per-tender tightening). The award date is the earliest active award date, else
the publication date; a tender with neither date is left unlabelled.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import Connection, text

from eval.groundtruth.coverage import LATER_FROM
from eval.groundtruth.dncp_sanctions import OUT as SANCTIONS_CSV
from eval.groundtruth.dncp_sanctions import Sanction, read_csv
from tenderwatch.score.folds import DEV, HOLDOUT


@dataclass(frozen=True)
class Labels:
    split: str
    entity: dict[int, bool]  # entity id -> positive
    tender: dict[str, bool]  # ocid -> positive
    tender_cluster: dict[str, int]  # ocid -> lowest winning entity id (bootstrap cluster)
    tender_winners: dict[str, frozenset[int]]


def entity_sanctions(conn: Connection) -> dict[int, list[Sanction]]:
    """entity id -> every register entry for its supplier keys (joined on the exact RUC)."""
    by_ruc: dict[str, list[Sanction]] = defaultdict(list)
    for s in read_csv(SANCTIONS_CSV):
        by_ruc[s.ruc.strip().upper()].append(s)
    out: dict[int, list[Sanction]] = defaultdict(list)
    for entity_id, ident in conn.execute(
        text(
            "select es.entity_id, s.identifier from entity_suppliers es "
            "join suppliers s on s.id = es.supplier_id"
        )
    ):
        out[int(entity_id)].extend(by_ruc.get(str(ident).strip().upper(), []))
    return out


def is_debarment(s: Sanction) -> bool:
    """A not-revoked debarment with a start date: the only entries that make a positive."""
    return s.sanction_type.startswith("Inhab") and not s.revoked and bool(s.start_date)


def _debarment_starts(conn: Connection) -> dict[int, list[str]]:
    """entity id -> start dates of its not-revoked debarments."""
    return {
        e: [s.start_date for s in rows if is_debarment(s)]
        for e, rows in entity_sanctions(conn).items()
    }


def load_labels(conn: Connection, split: str, *, unseal: bool = False) -> Labels:
    if split not in (DEV, HOLDOUT):
        raise ValueError(f"split must be {DEV!r} or {HOLDOUT!r}")
    if split == HOLDOUT and not unseal:
        raise PermissionError("the holdout split is sealed until the evaluation (pass unseal=True)")
    starts = _debarment_starts(conn)
    entity = {
        int(e): any(d >= LATER_FROM for d in starts.get(int(e), []))
        for (e,) in conn.execute(
            text("select entity_id from entity_scores where split = :s"), {"s": split}
        )
    }
    winners: dict[str, set[int]] = defaultdict(set)
    for ocid, e in conn.execute(
        text(
            "select s.ocid, es.entity_id from award_suppliers s "
            "join awards a on a.ocid = s.ocid and a.award_id = s.award_id and a.status = 'active' "
            "join entity_suppliers es on es.supplier_id = s.supplier_id "
            "join tender_scores t on t.ocid = s.ocid where t.split = :s"
        ),
        {"s": split},
    ):
        winners[ocid].add(int(e))
    dates: dict[str, str] = {
        str(o): d.date().isoformat()
        for o, d in conn.execute(
            text(
                "select t.ocid, coalesce((select min(a.date) from awards a where a.ocid = t.ocid "
                "and a.status = 'active'), t.date_published) from tenders t"
            )
        )
        if d is not None
    }
    tender: dict[str, bool] = {}
    for ocid, ws in winners.items():
        award_day = dates.get(ocid)
        if award_day is None:
            continue
        tender[ocid] = any(d >= LATER_FROM and d > award_day for e in ws for d in starts.get(e, []))
    return Labels(
        split,
        entity,
        tender,
        {o: min(winners[o]) for o in tender},
        {o: frozenset(winners[o]) for o in tender},
    )
