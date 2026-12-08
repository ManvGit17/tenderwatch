"""risk scores

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-07 09:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "tender_graph_flags",
        sa.Column("ocid", sa.String(length=120), nullable=False),
        sa.Column("flag_id", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("threshold", sa.Float(), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["ocid"],
            ["processes.ocid"],
            name=op.f("fk_tender_graph_flags_ocid_processes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("ocid", "flag_id", name=op.f("pk_tender_graph_flags")),
    )
    op.create_index(
        op.f("ix_tender_graph_flags_flag_id"), "tender_graph_flags", ["flag_id"], unique=False
    )
    op.create_table(
        "score_weights",
        sa.Column("flag_id", sa.String(length=8), nullable=False),
        sa.Column("tier", sa.Integer(), nullable=False),
        sa.Column("fire_rate", sa.Float(), nullable=True),
        sa.Column("surprisal", sa.Float(), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("flag_id", name=op.f("pk_score_weights")),
    )
    op.create_table(
        "tender_scores",
        sa.Column("ocid", sa.String(length=120), nullable=False),
        sa.Column("split", sa.String(length=12), nullable=False),
        sa.Column("rule_score", sa.Float(), nullable=True),
        sa.Column("rule_pct", sa.Float(), nullable=True),
        sa.Column("equal_score", sa.Float(), nullable=True),
        sa.Column("coverage", sa.Float(), nullable=True),
        sa.Column("tier", sa.String(length=16), nullable=True),
        sa.Column("n_fired", sa.Integer(), nullable=True),
        sa.Column("reasons_rule", sa.Text(), nullable=True),
        sa.Column("anomaly_score", sa.Float(), nullable=True),
        sa.Column("reasons_anomaly", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["ocid"],
            ["processes.ocid"],
            name=op.f("fk_tender_scores_ocid_processes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("ocid", name=op.f("pk_tender_scores")),
    )
    op.create_index(op.f("ix_tender_scores_split"), "tender_scores", ["split"], unique=False)
    op.create_table(
        "entity_scores",
        sa.Column("entity_id", sa.BigInteger(), nullable=False),
        sa.Column("split", sa.String(length=12), nullable=False),
        sa.Column("basis", sa.String(length=8), nullable=False),
        sa.Column("n_tenders", sa.Integer(), nullable=False),
        sa.Column("share_fired", sa.Float(), nullable=True),
        sa.Column("rule_score", sa.Float(), nullable=True),
        sa.Column("rule_pct", sa.Float(), nullable=True),
        sa.Column("tier", sa.String(length=16), nullable=True),
        sa.Column("reasons_rule", sa.Text(), nullable=True),
        sa.Column("anomaly_score", sa.Float(), nullable=True),
        sa.Column("reasons_anomaly", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["entities.id"],
            name=op.f("fk_entity_scores_entity_id_entities"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("entity_id", name=op.f("pk_entity_scores")),
    )
    op.create_index(op.f("ix_entity_scores_split"), "entity_scores", ["split"], unique=False)
    op.create_table(
        "score_calibration",
        sa.Column("level", sa.String(length=8), nullable=False),
        sa.Column("mode", sa.String(length=8), nullable=False),
        sa.Column("method", sa.String(length=40), nullable=False),
        sa.Column("intercept", sa.Float(), nullable=False),
        sa.Column("slope", sa.Float(), nullable=False),
        sa.Column("n_units", sa.Integer(), nullable=False),
        sa.Column("n_positive", sa.Integer(), nullable=False),
        sa.Column("fitted_on", sa.String(length=12), nullable=False),
        sa.PrimaryKeyConstraint("level", "mode", name=op.f("pk_score_calibration")),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("score_calibration")
    op.drop_index(op.f("ix_entity_scores_split"), table_name="entity_scores")
    op.drop_table("entity_scores")
    op.drop_index(op.f("ix_tender_scores_split"), table_name="tender_scores")
    op.drop_table("tender_scores")
    op.drop_table("score_weights")
    op.drop_index(op.f("ix_tender_graph_flags_flag_id"), table_name="tender_graph_flags")
    op.drop_table("tender_graph_flags")
