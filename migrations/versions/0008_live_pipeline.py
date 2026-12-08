"""live pipeline, review cards and watch (ADR 0012)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-07 23:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now() -> sa.TextClause:
    return sa.text("now()")


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "live_sources",
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("etag", sa.String(length=200), nullable=True),
        sa.Column("last_modified", sa.String(length=80), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("bytes", sa.BigInteger(), nullable=True),
        sa.Column("local_path", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_live_sources")),
    )
    op.create_table(
        "pipeline_jobs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("step", sa.String(length=40), nullable=True),
        sa.Column("params", sa.Text(), nullable=True),
        sa.Column("counts", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pipeline_jobs")),
    )
    op.create_table(
        "review_cards",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ocid", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("rule_score", sa.Float(), nullable=True),
        sa.Column("tier", sa.String(length=16), nullable=True),
        sa.Column("reasons", sa.Text(), nullable=True),
        sa.Column("job_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_review_cards")),
        sa.UniqueConstraint("ocid", name=op.f("uq_review_cards_ocid")),
    )
    op.create_index("ix_review_cards_status", "review_cards", ["status", "rule_score"])
    op.create_table(
        "reviews",
        sa.Column("card_id", sa.BigInteger(), nullable=False),
        sa.Column("decision", sa.String(length=12), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["card_id"],
            ["review_cards.id"],
            name=op.f("fk_reviews_card_id_review_cards"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("card_id", name=op.f("pk_reviews")),
    )
    op.create_table(
        "sanction_watch",
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("ruc", sa.String(length=40), nullable=False),
        sa.Column("sanction_type", sa.String(length=8), nullable=False),
        sa.Column("start_date", sa.String(length=10), nullable=True),
        sa.Column("status", sa.String(length=120), nullable=True),
        sa.Column("first_seen", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.Column("matched_entity_id", sa.BigInteger(), nullable=True),
        sa.Column("digested_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_sanction_watch")),
    )
    op.create_index(op.f("ix_sanction_watch_ruc"), "sanction_watch", ["ruc"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_sanction_watch_ruc"), table_name="sanction_watch")
    op.drop_table("sanction_watch")
    op.drop_table("reviews")
    op.drop_index("ix_review_cards_status", table_name="review_cards")
    op.drop_table("review_cards")
    op.drop_table("pipeline_jobs")
    op.drop_table("live_sources")
