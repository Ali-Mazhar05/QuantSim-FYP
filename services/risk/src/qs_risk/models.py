"""Tables of risk_db. Every change here needs a migration in ``migrations/versions``.

A TDA analysis (ADR 07) has one row per rolling window and, for each window that is not
skipped, every stage of the pipeline: the distance matrix, the persistence pairs, the Betti
curves and the landscape. Every window has a score (or the reason it has none) and, when it
and the window before it were analysed, a transition. The database itself refuses what must
never exist (C-FR-11, C-NFR-10): a basket outside 8 to 40, an inverted date range, a score
outside 0 to 100 without a reason, a pair that dies before it is born, and so on. Every rule
is named, so a refusal says which rule it broke.

Correlations, distances and scores are floats: they are measurements, not money.
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from qs_template.jobs import job_table

metadata = MetaData()

job = job_table(metadata)

MIN_BASKET = 8
MAX_BASKET = 40  # the market service's correlation limit (ADR 07 D1)
ANALYSIS_STATUSES = ("queued", "running", "succeeded", "failed")
GRID_POINTS = 200
LANDSCAPE_LEVELS = 5

tda_analysis = Table(
    "tda_analysis",
    metadata,
    Column("id", Uuid, nullable=False, server_default=text("gen_random_uuid()")),
    Column("owner_id", Uuid, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'queued'")),
    Column("failure_reason", Text),
    Column("instrument_ids", ARRAY(Uuid), nullable=False),
    # The basket's symbols in the market service's order; empty until the first fetch
    Column("symbols", ARRAY(Text)),
    Column("start_date", Date, nullable=False),
    Column("end_date", Date, nullable=False),
    Column("window_length", Integer, nullable=False),
    Column("step", Integer, nullable=False),
    Column("grid_points", Integer, nullable=False, server_default=text(str(GRID_POINTS))),
    Column("grid_max", Float, nullable=False, server_default=text("2.0")),
    Column("qs_quant_version", Text, nullable=False),
    Column("tda_code_version", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("job_id", Uuid),
    Column("windows_total", Integer),
    Column("windows_done", Integer, nullable=False, server_default=text("0")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("finished_at", DateTime(timezone=True)),
    PrimaryKeyConstraint("id", name="tda_analysis_pk"),
    UniqueConstraint("owner_id", "idempotency_key", name="tda_analysis_idempotency"),
    CheckConstraint(
        f"cardinality(instrument_ids) BETWEEN {MIN_BASKET} AND {MAX_BASKET}",
        name="tda_analysis_basket_size",
    ),
    CheckConstraint("start_date < end_date", name="tda_analysis_dates"),
    CheckConstraint("window_length >= 20", name="tda_analysis_window_length"),
    CheckConstraint("step >= 1", name="tda_analysis_step"),
    CheckConstraint(
        f"status IN ({', '.join(repr(s) for s in ANALYSIS_STATUSES)})", name="tda_analysis_status"
    ),
    CheckConstraint(
        "status <> 'failed' OR failure_reason IS NOT NULL", name="tda_analysis_failure_reason"
    ),
)

tda_window = Table(
    "tda_window",
    metadata,
    Column("id", Uuid, nullable=False, server_default=text("gen_random_uuid()")),
    Column("analysis_id", Uuid, nullable=False),
    Column("seq", Integer, nullable=False),
    Column("start_date", Date, nullable=False),
    Column("end_date", Date, nullable=False),
    Column("n_obs", Integer, nullable=False),
    Column("source_fingerprint", Text, nullable=False),
    # The kept assets, in the market service's order
    Column("symbols", ARRAY(Text), nullable=False),
    # [{"symbol": ..., "reason": ...}] for every asset left out of the window
    Column("dropped", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("skipped_reason", Text),
    PrimaryKeyConstraint("id", name="tda_window_pk"),
    ForeignKeyConstraint(
        ["analysis_id"], ["tda_analysis.id"], name="tda_window_analysis", ondelete="CASCADE"
    ),
    UniqueConstraint("analysis_id", "seq", name="tda_window_seq"),
    UniqueConstraint("analysis_id", "start_date", name="tda_window_start"),
    CheckConstraint("start_date < end_date", name="tda_window_dates"),
)


def _window_key(table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["window_id"], ["tda_window.id"], name=f"{table}_window", ondelete="CASCADE"
    )


distance_matrix = Table(
    "distance_matrix",
    metadata,
    Column("window_id", Uuid, nullable=False),
    # The upper triangle above the diagonal, row by row: D[0,1], D[0,2], ..., D[n-2,n-1]
    Column("condensed", ARRAY(Float), nullable=False),
    PrimaryKeyConstraint("window_id", name="distance_matrix_pk"),
    _window_key("distance_matrix"),
)

persistence_diagram = Table(
    "persistence_diagram",
    metadata,
    Column("window_id", Uuid, nullable=False),
    Column("dim", SmallInteger, nullable=False),
    Column("idx", Integer, nullable=False),
    Column("birth", Float, nullable=False),
    Column("death", Float, nullable=False),
    PrimaryKeyConstraint("window_id", "dim", "idx", name="persistence_diagram_pk"),
    _window_key("persistence_diagram"),
    CheckConstraint("dim IN (0, 1)", name="persistence_diagram_dim"),
    CheckConstraint("death >= birth", name="persistence_diagram_order"),
)

betti_sequence = Table(
    "betti_sequence",
    metadata,
    Column("window_id", Uuid, nullable=False),
    Column("dim", SmallInteger, nullable=False),
    Column("counts", ARRAY(Integer), nullable=False),
    PrimaryKeyConstraint("window_id", "dim", name="betti_sequence_pk"),
    _window_key("betti_sequence"),
    CheckConstraint("dim IN (0, 1)", name="betti_sequence_dim"),
    CheckConstraint(f"cardinality(counts) = {GRID_POINTS}", name="betti_sequence_length"),
)

persistence_landscape = Table(
    "persistence_landscape",
    metadata,
    Column("window_id", Uuid, nullable=False),
    Column("levels", ARRAY(Float, dimensions=2), nullable=False),
    Column("l1", Float, nullable=False),
    Column("l2", Float, nullable=False),
    PrimaryKeyConstraint("window_id", name="persistence_landscape_pk"),
    _window_key("persistence_landscape"),
    CheckConstraint(
        f"array_length(levels, 1) = {LANDSCAPE_LEVELS} AND array_length(levels, 2) = {GRID_POINTS}",
        name="persistence_landscape_shape",
    ),
    CheckConstraint("l1 >= 0 AND l2 >= 0", name="persistence_landscape_norms"),
)

# A TimescaleDB hypertable partitioned by window_end, so its time column is in the primary key
topological_risk_score = Table(
    "topological_risk_score",
    metadata,
    Column("window_id", Uuid, nullable=False),
    Column("window_end", Date, nullable=False),
    Column("analysis_id", Uuid, nullable=False),
    Column("score", Float),
    Column("reason", Text),
    PrimaryKeyConstraint("window_id", "window_end", name="topological_risk_score_pk"),
    _window_key("topological_risk_score"),
    ForeignKeyConstraint(
        ["analysis_id"],
        ["tda_analysis.id"],
        name="topological_risk_score_tda_analysis",
        ondelete="CASCADE",
    ),
    CheckConstraint(
        # "score IS NOT NULL" matters: with no score, "score BETWEEN 0 AND 100" is unknown, not
        # false, and PostgreSQL accepts a row whose check is unknown
        "(score IS NOT NULL AND score BETWEEN 0 AND 100 AND reason IS NULL)"
        " OR (score IS NULL AND reason IS NOT NULL)",
        name="topological_risk_score_value",
    ),
    Index("topological_risk_score_analysis", "analysis_id", "window_end"),
)

regime_transition = Table(
    "regime_transition",
    metadata,
    Column("window_id", Uuid, nullable=False),
    Column("previous_window_id", Uuid, nullable=False),
    Column("landscape_distance", Float, nullable=False),
    # None until 52 earlier distances exist (ADR 07 D7)
    Column("threshold", Float),
    Column("flagged", Boolean, nullable=False),
    PrimaryKeyConstraint("window_id", name="regime_transition_pk"),
    _window_key("regime_transition"),
    ForeignKeyConstraint(
        ["previous_window_id"],
        ["tda_window.id"],
        name="regime_transition_previous_window",
        ondelete="CASCADE",
    ),
    CheckConstraint("threshold IS NOT NULL OR NOT flagged", name="regime_transition_flag"),
)
