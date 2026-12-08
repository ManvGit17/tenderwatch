"""One compact record per process with everything the per-tender flags read.

Built in a few set-based SQL queries over the ingested tables and the resolved entity_suppliers, so
the rules in rules.py stay pure functions over plain data. Complaints and cancellations are not
loaded: they are evaluation labels, not risk inputs (ADR 0003).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Connection, text

ROUND_UNIT_PYG = Decimal(10_000_000)


@dataclass(frozen=True)
class TenderFacts:
    ocid: str
    buyer_id: str | None = None
    method: str | None = None  # procurementMethodDetails, e.g. "Concurso de Ofertas"
    procurement_method: str | None = None  # open | selective | limited | direct
    status: str | None = None
    category: str | None = None
    title: str | None = None
    currency: str | None = None
    estimate: Decimal | None = None
    date_published: datetime | None = None
    tender_end: datetime | None = None
    n_tenderers: int | None = None
    award_sum: Decimal | None = None  # active awards in the tender's currency
    n_active_awards: int = 0
    round_award: bool | None = None  # None: no active PYG award to judge
    winner_entities: frozenset[int] = field(default_factory=frozenset)
    amendment_ratio: float | None = None  # max over contracts of amendments / contract value


_TENDERS = """
select t.ocid, t.buyer_id, t.title, t.method_details, t.procurement_method, t.status,
       t.main_category, t.currency, t.value_amount, t.date_published, t.tender_end,
       t.number_of_tenderers,
       (select count(*) from tenderers x where x.ocid = t.ocid) as n_listed
from tenders t order by t.ocid
"""
_AWARDS = """
select a.ocid, a.value_amount, a.currency from awards a where a.status = 'active'
"""
_WINNERS = """
select s.ocid, es.entity_id
from award_suppliers s
join awards a on a.ocid = s.ocid and a.award_id = s.award_id and a.status = 'active'
join entity_suppliers es on es.supplier_id = s.supplier_id
"""
_CONTRACTS = """
select ocid, value_amount, amendments_amount from contracts where value_amount > 0
"""


def load_facts(conn: Connection) -> list[TenderFacts]:
    awards: dict[str, list[tuple[Decimal | None, str | None]]] = defaultdict(list)
    for ocid, value, currency in conn.execute(text(_AWARDS)):
        awards[ocid].append((value, currency))
    winners: dict[str, set[int]] = defaultdict(set)
    for ocid, entity_id in conn.execute(text(_WINNERS)):
        winners[ocid].add(int(entity_id))
    amend: dict[str, float] = {}
    for ocid, value, amount in conn.execute(text(_CONTRACTS)):
        ratio = float(amount or 0) / float(value)
        amend[ocid] = max(ratio, amend.get(ocid, 0.0))

    facts = []
    for r in conn.execute(text(_TENDERS)).mappings():
        ocid = r["ocid"]
        active = awards.get(ocid, [])
        same_ccy = [v for v, c in active if v is not None and c == r["currency"]]
        pyg = [v for v, c in active if v is not None and v > 0 and c == "PYG"]
        n_listed = int(r["n_listed"])
        facts.append(
            TenderFacts(
                ocid=ocid,
                buyer_id=r["buyer_id"],
                method=r["method_details"],
                procurement_method=r["procurement_method"],
                status=r["status"],
                category=r["main_category"],
                title=r["title"],
                currency=r["currency"],
                estimate=r["value_amount"],
                date_published=r["date_published"],
                tender_end=r["tender_end"],
                n_tenderers=n_listed if n_listed else r["number_of_tenderers"],
                award_sum=sum(same_ccy, Decimal(0)) if same_ccy else None,
                n_active_awards=len(active),
                round_award=any(v % ROUND_UNIT_PYG == 0 for v in pyg) if pyg else None,
                winner_entities=frozenset(winners.get(ocid, ())),
                amendment_ratio=amend.get(ocid),
            )
        )
    return facts
