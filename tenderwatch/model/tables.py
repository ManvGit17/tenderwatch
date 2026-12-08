"""Relational model of OCDS contracting processes (Postgres, SQLAlchemy 2.x).

OCDS identifiers are preserved: `ocid` for processes, the publisher's ids for awards, lots, bids,
contracts and complaints. Suppliers are keyed by (scheme, identifier) — the tax ID (`PY-RUC`) for
almost all of them — so one firm is one row across processes. Child rows of a process are
replaced as a unit when the process changes (see tenderwatch/ingest/loader.py).

Names of natural-person suppliers are stored because they are part of the public record and
entity resolution needs them, but they must never leave the database unmasked (docs/ethics.md).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

Money = Numeric(20, 2)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class Process(Base):
    """One OCDS contracting process (compiled release) and its ingest fingerprint."""

    __tablename__ = "processes"
    ocid: Mapped[str] = mapped_column(String(120), primary_key=True)
    release_id: Mapped[str | None] = mapped_column(String(200))
    release_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    content_sha256: Mapped[str] = mapped_column(String(64))
    source_key: Mapped[str] = mapped_column(String(80), index=True)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Buyer(Base):
    __tablename__ = "buyers"
    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)


class Supplier(Base):
    """A bidder/supplier firm or person, identified across processes by (scheme, identifier)."""

    __tablename__ = "suppliers"
    __table_args__ = (UniqueConstraint("scheme", "identifier", name="uq_suppliers_key"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scheme: Mapped[str] = mapped_column(String(40))
    identifier: Mapped[str] = mapped_column(String(200))
    latest_name: Mapped[str | None] = mapped_column(Text)
    legal_entity_type: Mapped[str | None] = mapped_column(String(120))
    is_natural_person: Mapped[bool] = mapped_column(Boolean, default=False)
    is_consortium: Mapped[bool] = mapped_column(Boolean, default=False)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupplierName(Base):
    """Every distinct name a supplier key has appeared under (input to entity resolution)."""

    __tablename__ = "supplier_names"
    supplier_id: Mapped[int] = mapped_column(
        ForeignKey("suppliers.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    ocid_first_seen: Mapped[str] = mapped_column(String(120))


def _process_fk() -> ForeignKey:
    return ForeignKey("processes.ocid", ondelete="CASCADE")


class Tender(Base):
    __tablename__ = "tenders"
    ocid: Mapped[str] = mapped_column(_process_fk(), primary_key=True)
    tender_id: Mapped[str | None] = mapped_column(String(120))
    buyer_id: Mapped[str | None] = mapped_column(ForeignKey("buyers.id"), index=True)
    title: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(40), index=True)
    status_details: Mapped[str | None] = mapped_column(String(120))
    procurement_method: Mapped[str | None] = mapped_column(String(40))
    method_details: Mapped[str | None] = mapped_column(String(120))
    main_category: Mapped[str | None] = mapped_column(String(40))
    value_amount: Mapped[Decimal | None] = mapped_column(Money)
    currency: Mapped[str | None] = mapped_column(String(3))
    date_published: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tender_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tender_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    number_of_tenderers: Mapped[int | None] = mapped_column(Integer)


class Lot(Base):
    __tablename__ = "lots"
    ocid: Mapped[str] = mapped_column(_process_fk(), primary_key=True)
    lot_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    title: Mapped[str | None] = mapped_column(Text)
    value_amount: Mapped[Decimal | None] = mapped_column(Money)
    currency: Mapped[str | None] = mapped_column(String(3))
    status: Mapped[str | None] = mapped_column(String(40))


class Tenderer(Base):
    """Bid participation: supplier appears in `tender.tenderers[]` of a process."""

    __tablename__ = "tenderers"
    ocid: Mapped[str] = mapped_column(_process_fk(), primary_key=True)
    supplier_id: Mapped[int] = mapped_column(
        ForeignKey("suppliers.id"), primary_key=True, index=True
    )


class Bid(Base):
    __tablename__ = "bids"
    ocid: Mapped[str] = mapped_column(_process_fk(), primary_key=True)
    bid_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    status: Mapped[str | None] = mapped_column(String(40))
    value_amount: Mapped[Decimal | None] = mapped_column(Money)
    currency: Mapped[str | None] = mapped_column(String(3))


class BidTenderer(Base):
    __tablename__ = "bid_tenderers"
    __table_args__ = (
        ForeignKeyConstraint(["ocid", "bid_id"], ["bids.ocid", "bids.bid_id"], ondelete="CASCADE"),
    )
    ocid: Mapped[str] = mapped_column(String(120), primary_key=True)
    bid_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), primary_key=True)


class Award(Base):
    __tablename__ = "awards"
    ocid: Mapped[str] = mapped_column(_process_fk(), primary_key=True)
    award_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    status: Mapped[str | None] = mapped_column(String(40))
    status_details: Mapped[str | None] = mapped_column(String(120))
    date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    value_amount: Mapped[Decimal | None] = mapped_column(Money)
    currency: Mapped[str | None] = mapped_column(String(3))


class AwardSupplier(Base):
    __tablename__ = "award_suppliers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["ocid", "award_id"], ["awards.ocid", "awards.award_id"], ondelete="CASCADE"
        ),
    )
    ocid: Mapped[str] = mapped_column(String(120), primary_key=True)
    award_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    supplier_id: Mapped[int] = mapped_column(
        ForeignKey("suppliers.id"), primary_key=True, index=True
    )


class Contract(Base):
    __tablename__ = "contracts"
    ocid: Mapped[str] = mapped_column(_process_fk(), primary_key=True)
    contract_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    award_id: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str | None] = mapped_column(String(40))
    value_amount: Mapped[Decimal | None] = mapped_column(Money)
    currency: Mapped[str | None] = mapped_column(String(3))
    date_signed: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    amendments_count: Mapped[int] = mapped_column(Integer, default=0)
    amendments_amount: Mapped[Decimal | None] = mapped_column(Money)


class Complaint(Base):
    """Complaint metadata only (an evaluation label source per ADR 0003, not a risk feature)."""

    __tablename__ = "complaints"
    ocid: Mapped[str] = mapped_column(_process_fk(), primary_key=True)
    complaint_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    events_count: Mapped[int] = mapped_column(Integer, default=0)
    last_event_type: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str | None] = mapped_column(String(40))


class IngestJob(Base):
    __tablename__ = "ingest_jobs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_key: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    seen: Mapped[int] = mapped_column(Integer, default=0)
    inserted: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def _supplier_fk() -> ForeignKey:
    return ForeignKey("suppliers.id", ondelete="CASCADE")


class ConsortiumMember(Base):
    """A member RUC of a consortium, from DNCP's public consortium pages (not in OCDS)."""

    __tablename__ = "consortium_members"
    consortium_supplier_id: Mapped[int] = mapped_column(_supplier_fk(), primary_key=True)
    member_identifier: Mapped[str] = mapped_column(String(200), primary_key=True)
    # Set when the member RUC is itself a supplier in the loaded data.
    member_supplier_id: Mapped[int | None] = mapped_column(_supplier_fk(), index=True)


class Entity(Base):
    """A resolved legal entity: one or more supplier keys. `id` is its lowest supplier id, so a
    rebuild from the same suppliers yields the same ids (ADR 0005)."""

    __tablename__ = "entities"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    kind: Mapped[str] = mapped_column(String(20))  # company | consortium | person | foreign
    n_suppliers: Mapped[int] = mapped_column(Integer)


class EntitySupplier(Base):
    """Which entity a supplier key belongs to, by which rule and with what confidence."""

    __tablename__ = "entity_suppliers"
    supplier_id: Mapped[int] = mapped_column(_supplier_fk(), primary_key=True)
    entity_id: Mapped[int] = mapped_column(
        ForeignKey("entities.id", ondelete="CASCADE"), index=True
    )
    rule: Mapped[str] = mapped_column(String(40))
    confidence: Mapped[float] = mapped_column(Float)
    evidence: Mapped[str | None] = mapped_column(Text)


class SupplierRelation(Base):
    """Two supplier keys that are related but NOT merged (e.g. same name, different tax IDs).

    Stored with a_supplier_id < b_supplier_id. A relation is a reason for review, not identity.
    """

    __tablename__ = "supplier_relations"
    a_supplier_id: Mapped[int] = mapped_column(_supplier_fk(), primary_key=True)
    b_supplier_id: Mapped[int] = mapped_column(_supplier_fk(), primary_key=True, index=True)
    relation: Mapped[str] = mapped_column(String(40), primary_key=True)
    score: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[str | None] = mapped_column(Text)


class TenderFlag(Base):
    """One red-flag evaluation of one process: fired, clear, or na (could not be evaluated).

    A fired flag is a risk indicator for analyst review, not a finding (docs/ethics.md).
    """

    __tablename__ = "tender_flags"
    ocid: Mapped[str] = mapped_column(_process_fk(), primary_key=True)
    flag_id: Mapped[str] = mapped_column(String(8), primary_key=True, index=True)
    status: Mapped[str] = mapped_column(String(8))  # fired | clear | na
    value: Mapped[float | None] = mapped_column(Float)
    threshold: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[str | None] = mapped_column(Text)


def _entity_fk() -> ForeignKey:
    return ForeignKey("entities.id", ondelete="CASCADE")


class GraphBuyer(Base):
    """G01: concentration of a buyer's awarded value across winning entities."""

    __tablename__ = "graph_buyers"
    buyer_id: Mapped[str] = mapped_column(
        ForeignKey("buyers.id", ondelete="CASCADE"), primary_key=True
    )
    n_awarded: Mapped[int] = mapped_column(Integer)
    hhi: Mapped[float | None] = mapped_column(Float)  # 0-10,000; None below the minimum size
    top_entity_id: Mapped[int | None] = mapped_column(_entity_fk())
    top_share: Mapped[float | None] = mapped_column(Float)


class GraphPair(Base):
    """Two entities that bid on the same processes (≥ 3), with who won (G03)."""

    __tablename__ = "graph_pairs"
    a_entity_id: Mapped[int] = mapped_column(_entity_fk(), primary_key=True)
    b_entity_id: Mapped[int] = mapped_column(_entity_fk(), primary_key=True, index=True)
    n_cobid: Mapped[int] = mapped_column(Integer)
    a_wins: Mapped[int] = mapped_column(Integer)
    b_wins: Mapped[int] = mapped_column(Integer)
    # G03, oriented so b is the side that never won: -log10 P(b loses every time by chance).
    loser_entity_id: Mapped[int | None] = mapped_column(_entity_fk())
    loser_score: Mapped[float | None] = mapped_column(Float)
    loser_win_rate_elsewhere: Mapped[float | None] = mapped_column(Float)


class GraphEntity(Base):
    """Per-entity graph facts: bids, wins, buyers, exclusivity (G04), consortium overlap (G05)."""

    __tablename__ = "graph_entities"
    entity_id: Mapped[int] = mapped_column(_entity_fk(), primary_key=True)
    n_bids: Mapped[int] = mapped_column(Integer)
    n_wins: Mapped[int] = mapped_column(Integer)
    n_buyers_won: Mapped[int] = mapped_column(Integer)
    exclusive_buyer_id: Mapped[str | None] = mapped_column(String(120))
    exclusive_share: Mapped[float | None] = mapped_column(Float)
    consortium_overlap: Mapped[int] = mapped_column(Integer, default=0)


class GraphCluster(Base):
    """A community of the co-bid graph with its bid-rotation test (G02) and rank."""

    __tablename__ = "graph_clusters"
    cluster_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    n_members: Mapped[int] = mapped_column(Integer)
    n_shared_processes: Mapped[int] = mapped_column(Integer)
    group_win_share: Mapped[float | None] = mapped_column(Float)
    null_p_share: Mapped[float | None] = mapped_column(Float)
    # Consecutive shared processes won by the same member; rotation means fewer than chance.
    repeat_wins: Mapped[int | None] = mapped_column(Integer)
    null_p_alternation: Mapped[float | None] = mapped_column(Float)
    rotation_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    n_loser_pairs: Mapped[int] = mapped_column(Integer, default=0)
    n_consortium_overlaps: Mapped[int] = mapped_column(Integer, default=0)
    awarded_pyg: Mapped[Decimal | None] = mapped_column(Money)
    rank: Mapped[int] = mapped_column(Integer, index=True)


class GraphClusterMember(Base):
    __tablename__ = "graph_cluster_members"
    cluster_id: Mapped[int] = mapped_column(
        ForeignKey("graph_clusters.cluster_id", ondelete="CASCADE"), primary_key=True
    )
    entity_id: Mapped[int] = mapped_column(_entity_fk(), primary_key=True, index=True)


class TenderGraphFlag(Base):
    """Per-tender view of G02-G05, from the graph_* tables. Same shape as tender_flags."""

    __tablename__ = "tender_graph_flags"
    ocid: Mapped[str] = mapped_column(_process_fk(), primary_key=True)
    flag_id: Mapped[str] = mapped_column(String(8), primary_key=True, index=True)
    status: Mapped[str] = mapped_column(String(8))  # fired | clear | na
    value: Mapped[float | None] = mapped_column(Float)
    threshold: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[str | None] = mapped_column(Text)


class ScoreWeight(Base):
    """The rule-score weights of the last run (pre-registered before calibration, ADR 0008)."""

    __tablename__ = "score_weights"
    flag_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    tier: Mapped[int] = mapped_column(Integer)
    fire_rate: Mapped[float | None] = mapped_column(Float)
    surprisal: Mapped[float] = mapped_column(Float)
    weight: Mapped[float] = mapped_column(Float)


class TenderScore(Base):
    """Risk indicators for one process: weighted-rule score and anomaly score, with reasons.

    Scores are for analyst review, not findings of wrongdoing. `split` is the scoring fold
    (dev / holdout / purged / unlabelled); no label is read to compute any column here.
    """

    __tablename__ = "tender_scores"
    ocid: Mapped[str] = mapped_column(_process_fk(), primary_key=True)
    split: Mapped[str] = mapped_column(String(12), index=True)
    rule_score: Mapped[float | None] = mapped_column(Float)  # 0-100
    rule_pct: Mapped[float | None] = mapped_column(Float)  # percentile rank 0-1
    equal_score: Mapped[float | None] = mapped_column(Float)  # equal-weight baseline, 0-100
    coverage: Mapped[float | None] = mapped_column(Float)  # weight share of evaluable flags
    tier: Mapped[str | None] = mapped_column(String(16))  # high | elevated | other | low_coverage
    n_fired: Mapped[int | None] = mapped_column(Integer)
    reasons_rule: Mapped[str | None] = mapped_column(Text)  # JSON
    anomaly_score: Mapped[float | None] = mapped_column(Float)  # percentile rank 0-100
    reasons_anomaly: Mapped[str | None] = mapped_column(Text)  # JSON


class EntityScore(Base):
    """Risk indicators for one resolved supplier entity, rolled up from its tenders."""

    __tablename__ = "entity_scores"
    entity_id: Mapped[int] = mapped_column(_entity_fk(), primary_key=True)
    split: Mapped[str] = mapped_column(String(12), index=True)  # dev | holdout
    basis: Mapped[str] = mapped_column(String(8))  # wins | bids
    n_tenders: Mapped[int] = mapped_column(Integer)
    share_fired: Mapped[float | None] = mapped_column(Float)
    rule_score: Mapped[float | None] = mapped_column(Float)
    rule_pct: Mapped[float | None] = mapped_column(Float)
    tier: Mapped[str | None] = mapped_column(String(16))  # high | elevated | other | unranked
    reasons_rule: Mapped[str | None] = mapped_column(Text)
    anomaly_score: Mapped[float | None] = mapped_column(Float)
    reasons_anomaly: Mapped[str | None] = mapped_column(Text)


class ScoreCalibration(Base):
    """A calibration map fitted on the development fold only (eval/calibrate)."""

    __tablename__ = "score_calibration"
    level: Mapped[str] = mapped_column(String(8), primary_key=True)  # tender | entity
    mode: Mapped[str] = mapped_column(String(8), primary_key=True)  # rules | anomaly
    method: Mapped[str] = mapped_column(String(40))
    intercept: Mapped[float] = mapped_column(Float)
    slope: Mapped[float] = mapped_column(Float)
    n_units: Mapped[int] = mapped_column(Integer)
    n_positive: Mapped[int] = mapped_column(Integer)
    fitted_on: Mapped[str] = mapped_column(String(12))


class ExplanationRow(Base):
    """An explanation of one high-tier tender or supplier (ADR 0010).

    `output_json` always holds a validated explanation (the model's, or the template). `raw_output`
    is the model's text for audit only and is never rendered. No foreign keys: a rebuild of the
    score tables never cascades here; staleness shows as a changed `evidence_hash`.
    """

    __tablename__ = "explanations"
    unit_kind: Mapped[str] = mapped_column(String(10), primary_key=True)  # tender | supplier
    unit_id: Mapped[str] = mapped_column(String(120), primary_key=True)  # ocid | entity id
    model: Mapped[str] = mapped_column(String(200), primary_key=True)  # name@digest12 | template
    prompt_hash: Mapped[str] = mapped_column(String(16), primary_key=True)
    evidence_hash: Mapped[str] = mapped_column(String(16), primary_key=True)
    status: Mapped[str] = mapped_column(String(10))  # validated | fallback | failed | template
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    output_json: Mapped[str] = mapped_column(Text)
    raw_output: Mapped[str | None] = mapped_column(Text)
    validator_errors: Mapped[str | None] = mapped_column(Text)  # JSON, one list per attempt
    engine_version: Mapped[str | None] = mapped_column(String(200))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_explanations_unit", "unit_kind", "unit_id"),)


# ---------------------------------------------------------------- live pipeline (ADR 0012)
# Created in every database by the migrations, but written only in the live one (live/guard.py).
# None of them is a fingerprinted score, flag or graph table.


class LiveSource(Base):
    """A watched DNCP release file: what the registry last said about it, and what was ingested."""

    __tablename__ = "live_sources"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    url: Mapped[str] = mapped_column(Text)
    etag: Mapped[str | None] = mapped_column(String(200))
    last_modified: Mapped[str | None] = mapped_column(String(80))
    sha256: Mapped[str | None] = mapped_column(String(64))
    bytes: Mapped[int | None] = mapped_column(BigInteger)
    local_path: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PipelineJob(Base):
    """One run of the live pipeline (check | backfill | watch), started by n8n or by hand."""

    __tablename__ = "pipeline_jobs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|done|failed
    step: Mapped[str | None] = mapped_column(String(40))
    params: Mapped[str | None] = mapped_column(Text)  # JSON
    counts: Mapped[str | None] = mapped_column(Text)  # JSON: per-step counts and seconds
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewCard(Base):
    """A high-tier tender put in front of an analyst. `baseline` cards mark tenders that were
    already high-tier when the live database was seeded; they are never sent."""

    __tablename__ = "review_cards"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ocid: Mapped[str] = mapped_column(String(120), unique=True)
    status: Mapped[str] = mapped_column(String(12))  # baseline | pending | sent
    rule_score: Mapped[float | None] = mapped_column(Float)
    tier: Mapped[str | None] = mapped_column(String(16))
    reasons: Mapped[str | None] = mapped_column(Text)  # JSON: flag ids that fired
    job_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("ix_review_cards_status", "status", "rule_score"),)


class Review(Base):
    """An analyst's decision on a card: about the indicator, never about anyone's guilt."""

    __tablename__ = "reviews"
    card_id: Mapped[int] = mapped_column(
        ForeignKey("review_cards.id", ondelete="CASCADE"), primary_key=True
    )
    decision: Mapped[str] = mapped_column(String(12))  # closer_look | not_concern | unsure
    note: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SanctionWatch(Base):
    """A DNCP debarment seen by the daily watch. Never written to the eval ground truth."""

    __tablename__ = "sanction_watch"
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    ruc: Mapped[str] = mapped_column(String(40), index=True)
    sanction_type: Mapped[str] = mapped_column(String(8))
    start_date: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str | None] = mapped_column(String(120))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    matched_entity_id: Mapped[int | None] = mapped_column(BigInteger)
    digested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# Tables holding per-process child rows, in delete order (children before parents).
PROCESS_CHILD_TABLES: tuple[Table, ...] = tuple(
    Base.metadata.tables[name]
    for name in (
        "award_suppliers",
        "bid_tenderers",
        "awards",
        "bids",
        "tenderers",
        "lots",
        "contracts",
        "complaints",
        "tenders",
    )
)
