"""Stored analyses for the read tests, made the real way: an analysis row and its job as POST
leaves them, then the job run on a generated correlation file."""

import importlib.metadata
import uuid
from datetime import date
from pathlib import Path

from sqlalchemy import insert, update

from qs_risk.adapters.file_correlations import FileCorrelationSource
from qs_risk.jobs import job_queue
from qs_risk.models import tda_analysis
from qs_risk.settings import RiskSettings
from qs_risk.tda_job import KIND, make_handler
from qs_template import Database
from qs_template.jobs import Job


async def queued_analysis(
    database: Database, settings: RiskSettings, *, owner_id: uuid.UUID | None = None, size: int = 10
) -> tuple[uuid.UUID, uuid.UUID]:
    """A queued analysis and its job; returns (analysis id, job id)."""
    analysis_id = uuid.uuid4()
    async with database.transaction() as session:
        await session.execute(
            insert(tda_analysis).values(
                id=analysis_id,
                owner_id=owner_id or uuid.uuid4(),
                instrument_ids=[uuid.uuid4() for _ in range(size)],
                start_date=date(2015, 1, 1),
                end_date=date(2030, 12, 31),
                window_length=60,
                step=5,
                qs_quant_version=importlib.metadata.version("qs-quant"),
                tda_code_version="1",
                idempotency_key=uuid.uuid4().hex,
            )
        )
        submitted = await job_queue(settings).submit(
            session, KIND, {"analysis_id": str(analysis_id)}, idempotency_key=uuid.uuid4().hex
        )
        await session.execute(
            update(tda_analysis).where(tda_analysis.c.id == analysis_id).values(job_id=submitted.id)
        )
    return analysis_id, submitted.id


async def no_report(progress: float) -> None:
    return None


async def analysed(
    database: Database, settings: RiskSettings, path: Path, *, owner_id: uuid.UUID | None = None
) -> uuid.UUID:
    """A succeeded analysis of the file at ``path``."""
    analysis_id, _ = await queued_analysis(database, settings, owner_id=owner_id)
    handler = make_handler(database, FileCorrelationSource(path), settings.job_max_attempts)
    await handler(Job(uuid.uuid4(), KIND, {"analysis_id": str(analysis_id)}, 1, "k"), no_report)
    return analysis_id
