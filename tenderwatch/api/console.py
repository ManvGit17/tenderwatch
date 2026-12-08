"""Console API (`/v1`): read-only tenders, suppliers, buyers and supplier graphs (ADR 0011).

Everything here is a risk indicator for analyst review, not a finding of wrongdoing. Rules:

- suppliers appear only through `display.entity_label` (tax ID; persons and foreign suppliers
  masked); supplier names are read once, only to redact titles, and are never returned;
- titles pass through `display.TitleRedactor`;
- no anomaly score and no calibrated probability are exposed;
- explanations come from `explain.store`, re-validated on every read;
- lists use keyset cursors (`cursor.py`), never OFFSET;
- nothing is written: score, flag and graph tables are only read.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from functools import cache
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import Connection, Engine, text

from tenderwatch.api import cursor
from tenderwatch.api.display import TitleRedactor, entity_label, fold
from tenderwatch.api.schemas import (
    AwardOut,
    Bidder,
    BuyerPage,
    BuyerRow,
    Citation,
    EgoGraph,
    EvidenceItem,
    ExplainedPoint,
    ExplanationOut,
    FlagOut,
    GraphEdge,
    GraphFactsOut,
    GraphNode,
    InnocentOut,
    Meta,
    Provenance,
    Reason,
    SupplierDetail,
    SupplierPage,
    SupplierReason,
    SupplierRow,
    TenderDetail,
    TenderPage,
    TenderRow,
)
from tenderwatch.explain.catalogue import name as flag_name
from tenderwatch.explain.evidence import Packet
from tenderwatch.explain.store import Served, best_explanation
from tenderwatch.explain.template import CAVEAT, innocent_by_flag
from tenderwatch.graph.indicators import G03_MIN_SCORE
from tenderwatch.score.weights import FLAG_IDS

LABEL = "Risk indicators for analyst review — not a finding of wrongdoing"
ATTRIBUTION = (
    "© DNCP Paraguay, CC BY 4.0, transformed by TenderWatch. DNCP does not endorse this project."
)
GRAPH_CAPTION = "Co-bidding is common in small markets; a link is not evidence of coordination."
MAX_BUYERS = 15
MAX_COBIDDERS = 25
STATUS = {"fired": "fired", "clear": "clear", "na": "not evaluable"}


def _f(x: Decimal | float | None) -> float | None:
    return None if x is None else float(x)


def _d(x: datetime | None) -> Any:
    return None if x is None else x.date()


def _limit(limit: int) -> int:
    return max(1, min(limit, cursor.MAX_LIMIT))


def _after(c: str | None) -> tuple[float | None, Any]:
    if c is None:
        return None, None
    try:
        return cursor.decode(c)
    except cursor.BadCursor as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "malformed cursor") from exc


def _like(q: str | None) -> str | None:
    if not q or not q.strip():
        return None
    s = fold(q.strip()).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{s}%"


def _cite(packet: Packet, cid: str) -> Citation:
    it = packet.item(cid)
    return Citation(id=cid, flag=it.flag if it else None, name=it.name if it else None)


def explanation_out(served: Served) -> ExplanationOut:
    exp, packet = served.explanation, served.packet
    innocent = [
        InnocentOut(text=i.text, cite=_cite(packet, i.evidence)) for i in exp.innocent_explanations
    ]
    covered = {c.cite.flag for c in innocent}
    innocent += [
        InnocentOut(text=t, cite=_cite(packet, it.id))
        for flag, (it, t) in innocent_by_flag(packet).items()
        if flag not in covered
    ]
    return ExplanationOut(
        source="model" if served.source == "model" else "template",
        model=served.model,
        framing=exp.framing,
        summary=exp.summary,
        summary_cites=[_cite(packet, c) for c in exp.summary_evidence],
        points=[
            ExplainedPoint(text=p.text, cites=[_cite(packet, c) for c in p.evidence])
            for p in exp.points
        ],
        innocent=innocent,
        evidence=[
            EvidenceItem(id=i.id, flag=i.flag, name=i.name, facts=i.facts) for i in packet.items
        ],
        caveat=CAVEAT,
        stale_rows_ignored=served.stale_rows,
    )


def _person_names(conn: Connection) -> list[str]:
    """Natural-person supplier names, read only to redact them from titles; never returned."""
    return [
        str(n)
        for (n,) in conn.execute(
            text(
                "select n.name from supplier_names n join suppliers s on s.id = n.supplier_id "
                "where s.is_natural_person union "
                "select latest_name from suppliers "
                "where is_natural_person and latest_name is not null"
            )
        )
    ]


def _provenance() -> Provenance:
    from tenderwatch import provenance as pv

    def safe(f: Callable[[], str]) -> str | None:
        try:
            return f()
        except Exception:
            return None

    return Provenance(dataset_sha256=safe(pv.dataset_hash), source_tree=safe(pv.source_tree_hash))


SUPPLIER_LABEL_SQL = (
    "select e.id, e.kind, s.identifier, s.is_natural_person "
    "from entities e join suppliers s on s.id = e.id where e.id = any(:ids)"
)


def _labels(conn: Connection, ids: list[int]) -> dict[int, tuple[str, str]]:
    """entity id -> (label, kind), from the entity's primary supplier key."""
    if not ids:
        return {}
    return {
        int(e): (entity_label(str(k), str(ident), is_natural_person=bool(p)), str(k))
        for e, k, ident, p in conn.execute(text(SUPPLIER_LABEL_SQL), {"ids": ids})
    }


DATASET = {
    "eval": "DNCP Paraguay OCDS 2024 snapshot (evaluated, ADR 0009)",
    "live": "DNCP Paraguay OCDS: 2024 snapshot plus newer registry releases, rescored with the "
    "frozen 2024 model (ADR 0012)",
}


def router_for(db: Engine, env: str = "eval") -> APIRouter:
    r = APIRouter(prefix="/v1", tags=["console"])

    @cache
    def redactor() -> TitleRedactor:
        with db.connect() as conn:
            return TitleRedactor(_person_names(conn))

    provenance = cache(_provenance)

    def explain(conn: Connection, kind: str, unit_id: str) -> Served | None:
        return best_explanation(conn, kind, unit_id)

    @r.get("/meta")
    def meta() -> Meta:
        with db.connect() as conn:
            tt = {
                str(t): int(n)
                for t, n in conn.execute(
                    text("select coalesce(tier, 'none'), count(*) from tender_scores group by 1")
                )
            }
            st = {
                str(t): int(n)
                for t, n in conn.execute(
                    text(
                        "select coalesce(tier, 'none'), count(*) from entity_scores "
                        "where basis = 'wins' group by 1"
                    )
                )
            }
        return Meta(
            label=LABEL,
            caveat=CAVEAT,
            attribution=ATTRIBUTION,
            graph_caption=GRAPH_CAPTION,
            tender_tiers=tt,
            supplier_tiers=st,
            flags={f: flag_name(f) for f in FLAG_IDS},
            provenance=provenance(),
            environment="live" if env == "live" else "eval",
            dataset=DATASET["live" if env == "live" else "eval"],
        )

    @r.get("/buyers")
    def buyers(
        q: str | None = None, cursor_: str | None = Query(None, alias="cursor"), limit: int = 25
    ) -> BuyerPage:
        n = _limit(limit)
        cs, ck = _after(cursor_)
        with db.connect() as conn:
            rows = conn.execute(
                text(
                    "with agg as (select t.buyer_id, count(*) n, "
                    " count(*) filter (where s.tier = 'high') nh "
                    " from tenders t left join tender_scores s using (ocid) group by t.buyer_id), "
                    "x as (select b.id, b.name, coalesce(a.n, 0) n, coalesce(a.nh, 0) nh, g.hhi "
                    " from buyers b left join agg a on a.buyer_id = b.id "
                    " left join graph_buyers g on g.buyer_id = b.id "
                    " where cast(:q as text) is null or translate(lower(coalesce(b.name, '')), "
                    " 'áéíóúüñ', 'aeiouun') like :q escape '\\') "
                    "select * from x where cast(:cs as float8) is null or nh < :cs "
                    " or (nh = :cs and id > cast(:ck as text)) "
                    "order by nh desc, id limit :lim"
                ),
                {"q": _like(q), "cs": cs, "ck": None if ck is None else str(ck), "lim": n + 1},
            ).all()
        items = [
            BuyerRow(
                id=str(x.id),
                name=x.name,
                tenders=int(x.n),
                high_tier_tenders=int(x.nh),
                hhi=_f(x.hhi),
            )
            for x in rows[:n]
        ]
        nxt = cursor.encode(items[-1].high_tier_tenders, items[-1].id) if len(rows) > n else None
        return BuyerPage(items=items, next_cursor=nxt)

    @r.get("/tenders")
    def tenders(
        buyer_id: str | None = None,
        supplier_id: int | None = None,
        tier: str | None = None,
        cursor_: str | None = Query(None, alias="cursor"),
        limit: int = 25,
    ) -> TenderPage:
        n = _limit(limit)
        cs, ck = _after(cursor_)
        with db.connect() as conn:
            rows = conn.execute(
                text(
                    "select s.ocid, t.title, t.buyer_id, b.name buyer_name, t.method_details, "
                    "t.value_amount, t.currency, t.date_published, s.rule_score, s.tier, "
                    "s.coverage, s.n_fired, s.reasons_rule, coalesce(s.rule_score, -1) sk "
                    "from tender_scores s join tenders t using (ocid) "
                    "left join buyers b on b.id = t.buyer_id "
                    "where (cast(:buyer as text) is null or t.buyer_id = :buyer) "
                    "and (cast(:tier as text) is null or s.tier = :tier) "
                    "and (cast(:sup as bigint) is null or exists (select 1 from award_suppliers a "
                    " join awards aw using (ocid, award_id) "
                    " join entity_suppliers es on es.supplier_id = a.supplier_id "
                    " where a.ocid = s.ocid and aw.status = 'active' and es.entity_id = :sup)) "
                    "and (cast(:cs as float8) is null or coalesce(s.rule_score, -1) < :cs "
                    " or (coalesce(s.rule_score, -1) = :cs and s.ocid > cast(:ck as text))) "
                    "order by sk desc, s.ocid limit :lim"
                ),
                {
                    "buyer": buyer_id,
                    "tier": tier,
                    "sup": supplier_id,
                    "cs": cs,
                    "ck": None if ck is None else str(ck),
                    "lim": n + 1,
                },
            ).all()
            red = redactor()
            items = []
            for x in rows[:n]:
                served = explain(conn, "tender", str(x.ocid)) if x.tier == "high" else None
                items.append(
                    TenderRow(
                        ocid=str(x.ocid),
                        title=red(x.title),
                        buyer_id=x.buyer_id,
                        buyer_name=x.buyer_name,
                        method=x.method_details,
                        value=_f(x.value_amount),
                        currency=x.currency,
                        published=_d(x.date_published),
                        rule_score=_f(x.rule_score),
                        tier=x.tier,
                        coverage=_f(x.coverage),
                        n_fired=x.n_fired,
                        reasons=[
                            Reason(flag=str(m["flag"]), name=flag_name(str(m["flag"])))
                            for m in json.loads(x.reasons_rule or "[]")
                        ],
                        explanation=None if served is None else served.source,  # type: ignore[arg-type]
                    )
                )
        nxt = None
        if len(rows) > n:
            last = rows[n - 1]
            nxt = cursor.encode(float(last.sk), str(last.ocid))
        return TenderPage(items=items, next_cursor=nxt)

    def bidders(conn: Connection, ocid: str) -> list[Bidder]:
        rows = conn.execute(
            text(
                "with keys as (select supplier_id from tenderers where ocid = :o "
                " union select a.supplier_id from award_suppliers a join awards aw "
                " using (ocid, award_id) where a.ocid = :o and aw.status = 'active'), "
                "won as (select distinct a.supplier_id from award_suppliers a join awards aw "
                " using (ocid, award_id) where a.ocid = :o and aw.status = 'active'), "
                "bid as (select bt.supplier_id, sum(b.value_amount) v, max(b.currency) cur "
                " from bid_tenderers bt join bids b using (ocid, bid_id) where bt.ocid = :o "
                " group by 1) "
                "select k.supplier_id, es.entity_id, e.kind, s.identifier, s.is_natural_person, "
                "w.supplier_id is not null won, bid.v, bid.cur "
                "from keys k join suppliers s on s.id = k.supplier_id "
                "join entity_suppliers es on es.supplier_id = k.supplier_id "
                "join entities e on e.id = es.entity_id "
                "left join won w on w.supplier_id = k.supplier_id "
                "left join bid on bid.supplier_id = k.supplier_id "
                "order by won desc, es.entity_id, k.supplier_id"
            ),
            {"o": ocid},
        ).all()
        return [
            Bidder(
                entity_id=int(x.entity_id),
                label=entity_label(
                    str(x.kind), str(x.identifier), is_natural_person=bool(x.is_natural_person)
                ),
                won=bool(x.won),
                bid_value=_f(x.v),
                currency=x.cur,
            )
            for x in rows
        ]

    def awards(conn: Connection, ocid: str) -> list[AwardOut]:
        sup: dict[str, list[Bidder]] = {}
        for x in conn.execute(
            text(
                "select a.award_id, es.entity_id, e.kind, s.identifier, s.is_natural_person "
                "from award_suppliers a join suppliers s on s.id = a.supplier_id "
                "join entity_suppliers es on es.supplier_id = a.supplier_id "
                "join entities e on e.id = es.entity_id where a.ocid = :o "
                "order by a.award_id, es.entity_id"
            ),
            {"o": ocid},
        ):
            sup.setdefault(str(x.award_id), []).append(
                Bidder(
                    entity_id=int(x.entity_id),
                    label=entity_label(
                        str(x.kind), str(x.identifier), is_natural_person=bool(x.is_natural_person)
                    ),
                    won=True,
                    bid_value=None,
                    currency=None,
                )
            )
        return [
            AwardOut(
                n=k,
                status=a.status,
                date=_d(a.date),
                value=_f(a.value_amount),
                currency=a.currency,
                suppliers=sup.get(str(a.award_id), []),
            )
            for k, a in enumerate(
                conn.execute(
                    text(
                        "select award_id, status, date, value_amount, currency from awards "
                        "where ocid = :o order by award_id"
                    ),
                    {"o": ocid},
                ),
                start=1,
            )
        ]

    @r.get("/tenders/{ocid}")
    def tender(ocid: str) -> TenderDetail:
        with db.connect() as conn:
            x = conn.execute(
                text(
                    "select t.ocid, t.title, t.buyer_id, b.name buyer_name, t.procurement_method, "
                    "t.method_details, t.main_category, t.status, t.value_amount, t.currency, "
                    "t.date_published, t.tender_end, s.rule_score, s.tier, s.coverage, s.n_fired "
                    "from tenders t left join tender_scores s using (ocid) "
                    "left join buyers b on b.id = t.buyer_id where t.ocid = :o"
                ),
                {"o": ocid},
            ).first()
            if x is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "tender not found")
            found = {
                str(f.flag_id): f
                for f in conn.execute(
                    text(
                        "select flag_id, status, value, threshold, evidence from tender_flags "
                        "where ocid = :o union all select flag_id, status, value, threshold, "
                        "evidence from tender_graph_flags where ocid = :o"
                    ),
                    {"o": ocid},
                )
            }
            flags = []
            for fid in FLAG_IDS:
                f = found.get(fid)
                flags.append(
                    FlagOut(
                        flag=fid,
                        name=flag_name(fid),
                        status=STATUS.get(str(f.status), "not evaluable") if f else "not evaluable",  # type: ignore[arg-type]
                        evidence=f.evidence if f else None,
                        value=f.value if f else None,
                        threshold=f.threshold if f else None,
                    )
                )
            ratio = conn.execute(
                text(
                    "select sum(amendments_amount) / nullif(sum(value_amount), 0) from contracts "
                    "where ocid = :o and amendments_amount is not null and value_amount > 0"
                ),
                {"o": ocid},
            ).scalar()
            served = explain(conn, "tender", ocid) if x.tier == "high" else None
            return TenderDetail(
                ocid=str(x.ocid),
                title=redactor()(x.title),
                buyer_id=x.buyer_id,
                buyer_name=x.buyer_name,
                method=x.procurement_method,
                method_details=x.method_details,
                category=x.main_category,
                status=x.status,
                value=_f(x.value_amount),
                currency=x.currency,
                published=_d(x.date_published),
                deadline=_d(x.tender_end),
                rule_score=_f(x.rule_score),
                tier=x.tier,
                coverage=_f(x.coverage),
                n_fired=x.n_fired,
                flags=flags,
                bidders=bidders(conn, ocid),
                awards=awards(conn, ocid),
                amendment_ratio=_f(ratio),
                explanation=None if served is None else explanation_out(served),
            )

    SUPPLIER_SQL = (
        "select es.entity_id, e.kind, s.identifier, s.is_natural_person, es.rule_score, es.tier, "
        "es.n_tenders, es.share_fired, es.reasons_rule, es.basis, e.n_suppliers, "
        "coalesce(es.rule_score, -1) sk "
        "from entity_scores es join entities e on e.id = es.entity_id "
        "join suppliers s on s.id = e.id "
    )

    def supplier_row(x: Any) -> dict[str, Any]:
        return {
            "entity_id": int(x.entity_id),
            "label": entity_label(
                str(x.kind), str(x.identifier), is_natural_person=bool(x.is_natural_person)
            ),
            "kind": str(x.kind),
            "rule_score": _f(x.rule_score),
            "tier": x.tier,
            "won_tenders": int(x.n_tenders) if x.basis == "wins" else 0,
            "share_fired": _f(x.share_fired),
            "reasons": [
                SupplierReason(
                    flag=str(m["flag"]),
                    name=flag_name(str(m["flag"])),
                    n_fired=int(m["n_fired"]),
                    n_tenders=int(m["n_tenders"]),
                )
                for m in json.loads(x.reasons_rule or "[]")
            ],
        }

    @r.get("/suppliers")
    def suppliers(
        tier: str | None = None, cursor_: str | None = Query(None, alias="cursor"), limit: int = 25
    ) -> SupplierPage:
        n = _limit(limit)
        cs, ck = _after(cursor_)
        if ck is not None and not isinstance(ck, int):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "malformed cursor")
        with db.connect() as conn:
            rows = conn.execute(
                text(
                    SUPPLIER_SQL + "where es.basis = 'wins' "
                    "and (cast(:tier as text) is null or es.tier = :tier) "
                    "and (cast(:cs as float8) is null or coalesce(es.rule_score, -1) < :cs "
                    " or (coalesce(es.rule_score, -1) = :cs "
                    " and es.entity_id > cast(:ck as bigint))) "
                    "order by sk desc, es.entity_id limit :lim"
                ),
                {"tier": tier, "cs": cs, "ck": ck, "lim": n + 1},
            ).all()
        items = [SupplierRow(**supplier_row(x)) for x in rows[:n]]
        nxt = None
        if len(rows) > n:
            last = rows[n - 1]
            nxt = cursor.encode(float(last.sk), int(last.entity_id))
        return SupplierPage(items=items, next_cursor=nxt)

    @r.get("/suppliers/{entity_id}")
    def supplier(entity_id: int) -> SupplierDetail:
        with db.connect() as conn:
            x = conn.execute(
                text(SUPPLIER_SQL + "where es.entity_id = :e"), {"e": entity_id}
            ).first()
            if x is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "supplier not found")
            g = conn.execute(
                text(
                    "select g.n_bids, g.n_wins, g.n_buyers_won, g.exclusive_buyer_id, b.name, "
                    "g.exclusive_share, g.consortium_overlap from graph_entities g "
                    "left join buyers b on b.id = g.exclusive_buyer_id where g.entity_id = :e"
                ),
                {"e": entity_id},
            ).first()
            losers = conn.execute(
                text(
                    "select count(*) from graph_pairs where loser_entity_id = :e "
                    "and loser_score >= :m"
                ),
                {"e": entity_id, "m": G03_MIN_SCORE},
            ).scalar_one()
            rotation = conn.execute(
                text(
                    "select count(*) from graph_cluster_members m join graph_clusters c "
                    "using (cluster_id) where c.rotation_flag and m.entity_id = :e"
                ),
                {"e": entity_id},
            ).scalar_one()
            served = (
                explain(conn, "supplier", str(entity_id))
                if x.tier == "high" and x.basis == "wins"
                else None
            )
        return SupplierDetail(
            **supplier_row(x),
            basis=str(x.basis),
            n_supplier_keys=int(x.n_suppliers),
            graph=GraphFactsOut(
                n_bids=g.n_bids if g else None,
                n_wins=g.n_wins if g else None,
                n_buyers_won=g.n_buyers_won if g else None,
                exclusive_buyer_id=g.exclusive_buyer_id if g else None,
                exclusive_buyer_name=g.name if g else None,
                exclusive_share=g.exclusive_share if g else None,
                consortium_overlap=int(g.consortium_overlap) if g else 0,
                loser_pairs=int(losers),
                rotation_groups=int(rotation),
            ),
            explanation=None if served is None else explanation_out(served),
            tenders_link=f"/v1/tenders?supplier_id={entity_id}",
        )

    @r.get("/suppliers/{entity_id}/graph")
    def graph(entity_id: int) -> EgoGraph:
        with db.connect() as conn:
            labels = _labels(conn, [entity_id])
            if entity_id not in labels:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "supplier not found")
            buyers_ = conn.execute(
                text(
                    "with won as (select distinct a.ocid from award_suppliers a "
                    " join awards aw using (ocid, award_id) "
                    " join entity_suppliers es on es.supplier_id = a.supplier_id "
                    " where aw.status = 'active' and es.entity_id = :e), "
                    "bid as (select t.ocid from tenderers t "
                    " join entity_suppliers es on es.supplier_id = t.supplier_id "
                    " where es.entity_id = :e union select ocid from won) "
                    "select t.buyer_id, b.name, count(*) n, "
                    "count(*) filter (where t.ocid in (select ocid from won)) w "
                    "from bid join tenders t using (ocid) left join buyers b on b.id = t.buyer_id "
                    "where t.buyer_id is not null group by 1, 2 "
                    "order by n desc, t.buyer_id limit :lim"
                ),
                {"e": entity_id, "lim": MAX_BUYERS + 1},
            ).all()
            pairs = conn.execute(
                text(
                    "select case when a_entity_id = :e then b_entity_id else a_entity_id end o, "
                    "n_cobid, case when a_entity_id = :e then b_wins else a_wins end o_wins, "
                    "loser_entity_id, loser_score from graph_pairs "
                    "where a_entity_id = :e or b_entity_id = :e "
                    "order by n_cobid desc, o limit :lim"
                ),
                {"e": entity_id, "lim": MAX_COBIDDERS + 1},
            ).all()
            rot = {
                int(m)
                for (m,) in conn.execute(
                    text(
                        "select distinct m2.entity_id from graph_cluster_members m1 "
                        "join graph_clusters c on c.cluster_id = m1.cluster_id and c.rotation_flag "
                        "join graph_cluster_members m2 on m2.cluster_id = m1.cluster_id "
                        "where m1.entity_id = :e"
                    ),
                    {"e": entity_id},
                )
            }
            labels |= _labels(conn, [int(p.o) for p in pairs[:MAX_COBIDDERS]])
        focus = f"e{entity_id}"
        nodes = [
            GraphNode(
                id=focus,
                type="focus",
                label=labels[entity_id][0],
                entity_id=entity_id,
                buyer_id=None,
                rotation_member=entity_id in rot,
            )
        ]
        edges: list[GraphEdge] = []
        for b in buyers_[:MAX_BUYERS]:
            bid_ = f"b{b.buyer_id}"
            nodes.append(
                GraphNode(
                    id=bid_,
                    type="buyer",
                    label=b.name or str(b.buyer_id),
                    entity_id=None,
                    buyer_id=str(b.buyer_id),
                    rotation_member=False,
                )
            )
            edges.append(
                GraphEdge(
                    source=focus,
                    target=bid_,
                    type="bid",
                    weight=int(b.n),
                    wins=int(b.w),
                    consistent_loser=None,
                )
            )
        for p in pairs[:MAX_COBIDDERS]:
            o = int(p.o)
            oid = f"e{o}"
            nodes.append(
                GraphNode(
                    id=oid,
                    type="cobidder",
                    label=labels.get(o, (f"entity:{o}", ""))[0],
                    entity_id=o,
                    buyer_id=None,
                    rotation_member=o in rot,
                )
            )
            flagged = p.loser_entity_id is not None and (p.loser_score or 0) >= G03_MIN_SCORE
            edges.append(
                GraphEdge(
                    source=focus,
                    target=oid,
                    type="cobid",
                    weight=int(p.n_cobid),
                    wins=int(p.o_wins),
                    consistent_loser=f"e{int(p.loser_entity_id)}" if flagged else None,
                )
            )
        return EgoGraph(
            focus=focus,
            nodes=nodes,
            edges=edges,
            truncated=len(buyers_) > MAX_BUYERS or len(pairs) > MAX_COBIDDERS,
            caption=GRAPH_CAPTION,
        )

    return r
