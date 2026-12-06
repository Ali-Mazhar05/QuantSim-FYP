"""A real K1 worker of the Trading service, run as its own process by the kill test
(A-FR-13, A-NFR-07) so the test can hard-kill it mid-run.

Usage: ``python crash_worker.py <database_url> <environments_dir> <lease_seconds> <pause>``

It runs the service's ``engine.run`` handler under its own short lease and waits
``pause`` seconds after every committed session, which gives the test time to see a
session land and kill the process after it. Nothing else differs from a deployed worker.
"""

import asyncio
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from qs_template import Database
from qs_template.jobs import Job, ProgressReporter, Worker
from qs_trading.adapters.file_environment import file_environments
from qs_trading.jobs import ENGINE_RUN, build_handlers, job_queue
from qs_trading.settings import TradingSettings

WORKER_ID = "worker-to-be-killed"


async def main(database_url: str, environments: Path, lease_seconds: float, pause: float) -> None:
    settings = TradingSettings(
        database_url=SecretStr(database_url),
        redis_url=SecretStr("redis://127.0.0.1:1/0"),
        content_hash="test-hash",
        job_lease_seconds=lease_seconds,
    )
    database = Database(settings)
    queue = job_queue(settings)
    run = build_handlers(database, file_environments(environments), queue)[ENGINE_RUN]

    async def slowed(job: Job, report: ProgressReporter) -> Mapping[str, Any] | None:
        async def progress(share: float) -> None:
            await report(share)
            await asyncio.sleep(pause)

        return await run(job, progress)

    worker = Worker(database, queue, {ENGINE_RUN: slowed}, worker_id=WORKER_ID, poll_seconds=0.1)
    try:
        await worker.run()
    finally:
        await database.close()


if __name__ == "__main__":
    url, directory, lease, delay = sys.argv[1:5]
    asyncio.run(main(url, Path(directory), float(lease), float(delay)))
