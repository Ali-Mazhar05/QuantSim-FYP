"""risk_db TDA tables: analyses, windows, every pipeline stage, scores and transitions (ADR 07).

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# Every table this migration creates, in creation order; the downgrade drops them in reverse
TABLES = (
    "tda_analysis",
    "tda_window",
    "distance_matrix",
    "persistence_diagram",
    "betti_sequence",
    "persistence_landscape",
    "topological_risk_score",
    "regime_transition",
)


def _window_key(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["window_id"], ["tda_window.id"], name=f"{table}_window", ondelete="CASCADE"
    )


def upgrade() -> None:
    op.create_table(
        "tda_analysis",
        sa.Column("id", sa.Uuid(), nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("failure_reason", sa.Text()),
        sa.Column("instrument_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("symbols", postgresql.ARRAY(sa.Text())),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("window_length", sa.Integer(), nullable=False),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.Column("grid_points", sa.Integer(), nullable=False, server_default=sa.text("200")),
        sa.Column("grid_max", sa.Float(), nullable=False, server_default=sa.text("2.0")),
        sa.Column("qs_quant_version", sa.Text(), nullable=False),
        sa.Column("tda_code_version", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("job_id", sa.Uuid()),
        sa.Column("windows_total", sa.Integer()),
        sa.Column("windows_done", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("id", name="tda_analysis_pk"),
        sa.UniqueConstraint("owner_id", "idempotency_key", name="tda_analysis_idempotency"),
        sa.CheckConstraint(
            "cardinality(instrument_ids) BETWEEN 8 AND 40", name="tda_analysis_basket_size"
        ),
        sa.CheckConstraint("start_date < end_date", name="tda_analysis_dates"),
        sa.CheckConstraint("window_length >= 20", name="tda_analysis_window_length"),
        sa.CheckConstraint("step >= 1", name="tda_analysis_step"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="tda_analysis_status"
        ),
        sa.CheckConstraint(
            "status <> 'failed' OR failure_reason IS NOT NULL", name="tda_analysis_failure_reason"
        ),
    )

    op.create_table(
        "tda_window",
        sa.Column("id", sa.Uuid(), nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("analysis_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("n_obs", sa.Integer(), nullable=False),
        sa.Column("source_fingerprint", sa.Text(), nullable=False),
        sa.Column("symbols", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column(
            "dropped",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("skipped_reason", sa.Text()),
        sa.PrimaryKeyConstraint("id", name="tda_window_pk"),
        sa.ForeignKeyConstraint(
            ["analysis_id"], ["tda_analysis.id"], name="tda_window_analysis", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("analysis_id", "seq", name="tda_window_seq"),
        sa.UniqueConstraint("analysis_id", "start_date", name="tda_window_start"),
        sa.CheckConstraint("start_date < end_date", name="tda_window_dates"),
    )

    op.create_table(
        "distance_matrix",
        sa.Column("window_id", sa.Uuid(), nullable=False),
        sa.Column("condensed", postgresql.ARRAY(sa.Float()), nullable=False),
        sa.PrimaryKeyConstraint("window_id", name="distance_matrix_pk"),
        _window_key("distance_matrix"),
    )

    op.create_table(
        "persistence_diagram",
        sa.Column("window_id", sa.Uuid(), nullable=False),
        sa.Column("dim", sa.SmallInteger(), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("birth", sa.Float(), nullable=False),
        sa.Column("death", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("window_id", "dim", "idx", name="persistence_diagram_pk"),
        _window_key("persistence_diagram"),
        sa.CheckConstraint("dim IN (0, 1)", name="persistence_diagram_dim"),
        sa.CheckConstraint("death >= birth", name="persistence_diagram_order"),
    )

    op.create_table(
        "betti_sequence",
        sa.Column("window_id", sa.Uuid(), nullable=False),
        sa.Column("dim", sa.SmallInteger(), nullable=False),
        sa.Column("counts", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.PrimaryKeyConstraint("window_id", "dim", name="betti_sequence_pk"),
        _window_key("betti_sequence"),
        sa.CheckConstraint("dim IN (0, 1)", name="betti_sequence_dim"),
        sa.CheckConstraint("cardinality(counts) = 200", name="betti_sequence_length"),
    )

    op.create_table(
        "persistence_landscape",
        sa.Column("window_id", sa.Uuid(), nullable=False),
        sa.Column("levels", postgresql.ARRAY(sa.Float(), dimensions=2), nullable=False),
        sa.Column("l1", sa.Float(), nullable=False),
        sa.Column("l2", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("window_id", name="persistence_landscape_pk"),
        _window_key("persistence_landscape"),
        sa.CheckConstraint(
            "array_length(levels, 1) = 5 AND array_length(levels, 2) = 200",
            name="persistence_landscape_shape",
        ),
        sa.CheckConstraint("l1 >= 0 AND l2 >= 0", name="persistence_landscape_norms"),
    )

    op.create_table(
        "topological_risk_score",
        sa.Column("window_id", sa.Uuid(), nullable=False),
        sa.Column("window_end", sa.Date(), nullable=False),
        sa.Column("analysis_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Float()),
        sa.Column("reason", sa.Text()),
        sa.PrimaryKeyConstraint("window_id", "window_end", name="topological_risk_score_pk"),
        _window_key("topological_risk_score"),
        sa.ForeignKeyConstraint(
            ["analysis_id"],
            ["tda_analysis.id"],
            name="topological_risk_score_tda_analysis",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "(score IS NOT NULL AND score BETWEEN 0 AND 100 AND reason IS NULL)"
            " OR (score IS NULL AND reason IS NOT NULL)",
            name="topological_risk_score_value",
        ),
    )
    op.create_index(
        "topological_risk_score_analysis",
        "topological_risk_score",
        ["analysis_id", "window_end"],
    )
    # Scores are a time series per analysis: TimescaleDB partitions them by window end. The
    # primary key and the index above cover the reads, so no default time index
    op.execute(
        "SELECT create_hypertable('topological_risk_score', by_range('window_end',"
        " INTERVAL '1 year'), create_default_indexes => false)"
    )

    op.create_table(
        "regime_transition",
        sa.Column("window_id", sa.Uuid(), nullable=False),
        sa.Column("previous_window_id", sa.Uuid(), nullable=False),
        sa.Column("landscape_distance", sa.Float(), nullable=False),
        sa.Column("threshold", sa.Float()),
        sa.Column("flagged", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("window_id", name="regime_transition_pk"),
        _window_key("regime_transition"),
        sa.ForeignKeyConstraint(
            ["previous_window_id"],
            ["tda_window.id"],
            name="regime_transition_previous_window",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("threshold IS NOT NULL OR NOT flagged", name="regime_transition_flag"),
    )


def downgrade() -> None:
    # Dropping the hypertable drops its chunks too; the timescaledb extension is left alone
    for table in reversed(TABLES):
        op.drop_table(table)
