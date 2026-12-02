"""HTTP API of the Simulation service, under ``/api/simulation``."""

from fastapi import APIRouter

from qs_simulation.api_admin import build_admin_routers
from qs_simulation.api_calibrations import build_calibration_routers
from qs_simulation.api_limits import build_limit_routers
from qs_simulation.api_runs import build_run_routers
from qs_simulation.api_scenarios import build_scenario_routers
from qs_simulation.composition import Dependencies
from qs_template import Database
from qs_template.auth import Authenticator
from qs_template.jobs import JobQueue


def build_routers(
    *,
    auth: Authenticator,
    database: Database,
    queue: JobQueue,
    deps: Dependencies,
    max_run_values: int,
) -> list[APIRouter]:
    """Every router of the service. Add new routers here."""
    return [
        *build_calibration_routers(
            auth=auth,
            database=database,
            queue=queue,
            calibrator=deps.calibrator,
            can_run=deps.can_calibrate,
        ),
        *build_admin_routers(auth=auth, database=database),
        *build_limit_routers(auth=auth, max_run_values=max_run_values),
        *build_scenario_routers(auth=auth, database=database),
        *build_run_routers(
            auth=auth,
            database=database,
            queue=queue,
            risk=deps.risk,
            max_run_values=max_run_values,
            can_run=deps.can_run,
        ),
    ]
