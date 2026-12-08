"""Response models of the console API (`/v1`); the OpenAPI schema the console's types come from.

Every model here describes risk indicators for analyst review, not findings of wrongdoing. Suppliers
appear only as `label` (built in `display.py`) and `entity_id`; no name field exists. No anomaly
score and no calibrated probability are exposed (ADR 0011).
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

FlagStatus = Literal["fired", "clear", "not evaluable"]
Source = Literal["model", "template"]


class Provenance(BaseModel):
    dataset_sha256: str | None
    source_tree: str | None


class Meta(BaseModel):
    label: str = Field(description="Shown on every screen")
    caveat: str
    attribution: str
    graph_caption: str
    tender_tiers: dict[str, int]
    supplier_tiers: dict[str, int] = Field(description="Suppliers with wins (basis = wins)")
    flags: dict[str, str] = Field(description="Flag id to flag name")
    provenance: Provenance
    environment: Literal["eval", "live"] = Field(
        "eval", description="live: new releases rescored with the frozen 2024 model (ADR 0012)"
    )
    dataset: str = Field("", description="What data this API serves")


class Reason(BaseModel):
    flag: str
    name: str


class BuyerRow(BaseModel):
    id: str
    name: str | None
    tenders: int
    high_tier_tenders: int
    hhi: float | None = Field(description="Award concentration 0-10,000 (G01), when computed")


class BuyerPage(BaseModel):
    items: list[BuyerRow]
    next_cursor: str | None


class TenderRow(BaseModel):
    ocid: str
    title: str | None = Field(description="Names of natural persons redacted")
    buyer_id: str | None
    buyer_name: str | None
    method: str | None
    value: float | None
    currency: str | None
    published: date | None
    rule_score: float | None
    tier: str | None
    coverage: float | None
    n_fired: int | None
    reasons: list[Reason]
    explanation: Source | None = Field(description="What the detail page will show, if anything")


class TenderPage(BaseModel):
    items: list[TenderRow]
    next_cursor: str | None


class Citation(BaseModel):
    id: str
    flag: str | None
    name: str | None


class ExplainedPoint(BaseModel):
    text: str
    cites: list[Citation]


class InnocentOut(BaseModel):
    text: str
    cite: Citation


class EvidenceItem(BaseModel):
    id: str
    flag: str | None
    name: str | None
    facts: str


class ExplanationOut(BaseModel):
    source: Source
    model: str | None
    framing: str
    summary: str
    summary_cites: list[Citation]
    points: list[ExplainedPoint]
    innocent: list[InnocentOut] = Field(description="Includes every fired flag")
    evidence: list[EvidenceItem]
    caveat: str
    stale_rows_ignored: int


class FlagOut(BaseModel):
    flag: str
    name: str
    status: FlagStatus
    evidence: str | None
    value: float | None
    threshold: float | None


class Bidder(BaseModel):
    entity_id: int
    label: str
    won: bool
    bid_value: float | None
    currency: str | None


class AwardOut(BaseModel):
    n: int = Field(description="Position; DNCP award ids embed supplier names, so none is shown")
    status: str | None
    date: date | None
    value: float | None
    currency: str | None
    suppliers: list[Bidder]


class TenderDetail(BaseModel):
    ocid: str
    title: str | None
    buyer_id: str | None
    buyer_name: str | None
    method: str | None
    method_details: str | None
    category: str | None
    status: str | None
    value: float | None
    currency: str | None
    published: date | None
    deadline: date | None
    rule_score: float | None
    tier: str | None
    coverage: float | None
    n_fired: int | None
    flags: list[FlagOut]
    bidders: list[Bidder]
    awards: list[AwardOut]
    amendment_ratio: float | None = Field(description="Amendments over contract value")
    explanation: ExplanationOut | None


class SupplierReason(BaseModel):
    flag: str
    name: str
    n_fired: int
    n_tenders: int


class SupplierRow(BaseModel):
    entity_id: int
    label: str
    kind: str
    rule_score: float | None
    tier: str | None
    won_tenders: int
    share_fired: float | None
    reasons: list[SupplierReason]


class SupplierPage(BaseModel):
    items: list[SupplierRow]
    next_cursor: str | None


class GraphFactsOut(BaseModel):
    n_bids: int | None
    n_wins: int | None
    n_buyers_won: int | None
    exclusive_buyer_id: str | None = Field(description="G04: all wins from this buyer")
    exclusive_buyer_name: str | None
    exclusive_share: float | None
    consortium_overlap: int = Field(description="G05 processes")
    loser_pairs: int = Field(description="G03 pairs where this entity never won")
    rotation_groups: int = Field(description="G02 rotation-flagged groups it belongs to")


class SupplierDetail(SupplierRow):
    basis: str
    n_supplier_keys: int
    graph: GraphFactsOut
    explanation: ExplanationOut | None
    tenders_link: str


class GraphNode(BaseModel):
    id: str
    type: Literal["focus", "buyer", "cobidder"]
    label: str
    entity_id: int | None
    buyer_id: str | None
    rotation_member: bool = Field(description="Shares a rotation-flagged group with the focus")


class GraphEdge(BaseModel):
    source: str
    target: str
    type: Literal["bid", "cobid"]
    weight: int = Field(description="Processes bid (bid) or bid together (cobid)")
    wins: int = Field(description="Wins by the supplier end of the edge")
    consistent_loser: str | None = Field(
        description="G03: node id of the side that never won, when the pair is flagged"
    )


class EgoGraph(BaseModel):
    focus: str
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    truncated: bool
    caption: str


# ---------------------------------------------------------------- review and watch

Decision = Literal["closer_look", "not_concern", "unsure"]
DECISION_TEXT: dict[str, str] = {
    "closer_look": "Worth a closer look",
    "not_concern": "Not a concern",
    "unsure": "Unsure",
}


class ReviewIn(BaseModel):
    decision: Decision
    note: str | None = Field(None, max_length=500)


class ReviewOut(BaseModel):
    """One review card. The decision is about the indicator, never about anyone's guilt."""

    label: str
    question: str = Field(description="What the reviewer is asked")
    ocid: str
    title: str | None = Field(description="Redacted title")
    buyer_name: str | None
    method: str | None
    value: float | None
    currency: str | None
    rule_score: float | None
    tier: str | None
    indicators: list[Reason]
    choices: dict[str, str] = Field(description="Decision value to button text")
    decision: Decision | None
    note: str | None
    decided_at: str | None
    expires_at: str | None


class Debarment(BaseModel):
    """A DNCP debarment seen by the daily watch that matches a supplier in the live graph."""

    label: str = Field(description="Tax-ID label; natural persons masked")
    entity_id: int | None
    sanction_type: str
    start_date: str | None
    status: str | None
    first_seen: str


class DebarmentPage(BaseModel):
    label: str
    caveat: str
    items: list[Debarment]
