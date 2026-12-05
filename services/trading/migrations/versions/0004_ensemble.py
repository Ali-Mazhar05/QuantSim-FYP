"""trading_db: ensemble backtests (task A20, plan item I2-48).

``ensemble`` is one study of a portfolio's spec over the first ``paths`` paths of its
simulation run, submitted as an ``engine.ensemble`` job (``job_id``); its summary columns
stay null until the job has run every path. ``ensemble_path`` keeps how the spec ended on
each path, written as each path finishes, so a retried job resumes after the last one.
Neither is a projection of the trade log.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

CASH = sa.Numeric(20, 2)
RATIO = sa.Numeric(20, 12)


def upgrade() -> None:
    op.create_table(
        "ensemble",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("portfolio_id", sa.Uuid(), sa.ForeignKey("portfolio.id"), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("simulation_run_id", sa.Uuid(), nullable=False),
        sa.Column("paths", sa.Integer(), nullable=False),
        sa.Column("initial_capital", CASH, nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("mean_return", RATIO),
        sa.Column("median_return", RATIO),
        sa.Column("min_return", RATIO),
        sa.Column("max_return", RATIO),
        sa.Column("p_loss", RATIO),
        sa.Column("var_95", RATIO),
        sa.Column("cvar_95", RATIO),
        sa.Column("distribution_hash", sa.Text()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("paths BETWEEN 1 AND 100", name="ensemble_paths_range"),
        sa.CheckConstraint("initial_capital > 0", name="ensemble_capital_positive"),
        sa.CheckConstraint(
            "p_loss IS NULL OR p_loss BETWEEN 0 AND 1", name="ensemble_p_loss_share"
        ),
        sa.CheckConstraint(
            "(completed_at IS NULL) = (distribution_hash IS NULL)",
            name="ensemble_completed_with_hash",
        ),
    )
    op.create_index("ensemble_portfolio", "ensemble", ["portfolio_id"])

    op.create_table(
        "ensemble_path",
        sa.Column(
            "ensemble_id",
            sa.Uuid(),
            sa.ForeignKey("ensemble.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("path_index", sa.Integer(), nullable=False),
        sa.Column("source_fingerprint", sa.Text(), nullable=False),
        sa.Column("sessions", sa.Integer(), nullable=False),
        sa.Column("final_value", CASH, nullable=False),
        sa.Column("total_return", RATIO, nullable=False),
        sa.Column("final_hash", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("ensemble_id", "path_index"),
        sa.CheckConstraint(
            "path_index >= 0 AND sessions >= 1", name="ensemble_path_position_valid"
        ),
        sa.CheckConstraint("final_value >= 0", name="ensemble_path_value_non_negative"),
    )


def downgrade() -> None:
    op.drop_table("ensemble_path")
    op.drop_table("ensemble")
