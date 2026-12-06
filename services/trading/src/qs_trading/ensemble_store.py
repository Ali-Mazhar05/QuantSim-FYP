"""trading_db persistence of ensemble backtests (task A20, I2-48).

The ``engine.ensemble`` job writes one ``ensemble_path`` row per path as soon as the path
has run, each in its own transaction, so a retried or reclaimed job reads what is already
there and runs only the paths still missing. When every path is stored the summary is
computed from the stored rows (never from memory) and written to the ``ensemble`` row,
with ``completed_at``; the summary is therefore always the summary of what is stored.
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from qs_trading.ensemble import EnsembleSummary, PathOutcome
from qs_trading.models import ensemble, ensemble_path

__all__ = [
    "EnsembleNotFound",
    "EnsembleRow",
    "complete_ensemble",
    "load_ensemble",
    "store_path",
    "stored_paths",
]


class EnsembleNotFound(LookupError):
    """The job names an ensemble that does not exist."""


@dataclass(frozen=True, slots=True)
class EnsembleRow:
    id: uuid.UUID
    portfolio_id: uuid.UUID
    paths: int
    initial_capital: Decimal
    completed: bool


async def load_ensemble(session: AsyncSession, ensemble_id: uuid.UUID) -> EnsembleRow:
    e = ensemble.c
    row = (
        await session.execute(
            select(e.id, e.portfolio_id, e.paths, e.initial_capital, e.completed_at).where(
                e.id == ensemble_id
            )
        )
    ).first()
    if row is None:
        raise EnsembleNotFound(str(ensemble_id))
    return EnsembleRow(
        row.id, row.portfolio_id, row.paths, row.initial_capital, row.completed_at is not None
    )


async def stored_paths(session: AsyncSession, ensemble_id: uuid.UUID) -> list[PathOutcome]:
    """The outcomes already stored, by path index."""
    p = ensemble_path.c
    rows = await session.execute(
        select(ensemble_path).where(p.ensemble_id == ensemble_id).order_by(p.path_index)
    )
    return [
        PathOutcome(
            path_index=row.path_index,
            source_fingerprint=row.source_fingerprint,
            sessions=row.sessions,
            final_value=row.final_value,
            total_return=row.total_return,
            final_hash=row.final_hash,
        )
        for row in rows
    ]


async def store_path(session: AsyncSession, ensemble_id: uuid.UUID, outcome: PathOutcome) -> None:
    """Stores one path's outcome; a path already stored (by a worker that lost the job)
    is left as it is: both computed it from the same spec and ticks."""
    await session.execute(
        pg_insert(ensemble_path)
        .values(
            ensemble_id=ensemble_id,
            path_index=outcome.path_index,
            source_fingerprint=outcome.source_fingerprint,
            sessions=outcome.sessions,
            final_value=outcome.final_value,
            total_return=outcome.total_return,
            final_hash=outcome.final_hash,
        )
        .on_conflict_do_nothing(index_elements=["ensemble_id", "path_index"])
    )


async def complete_ensemble(
    session: AsyncSession, ensemble_id: uuid.UUID, summary: EnsembleSummary
) -> None:
    await session.execute(
        update(ensemble)
        .where(ensemble.c.id == ensemble_id)
        .values(
            mean_return=summary.mean_return,
            median_return=summary.median_return,
            min_return=summary.min_return,
            max_return=summary.max_return,
            p_loss=summary.p_loss,
            var_95=summary.var_95,
            cvar_95=summary.cvar_95,
            distribution_hash=summary.distribution_hash,
            completed_at=func.now(),
        )
    )
