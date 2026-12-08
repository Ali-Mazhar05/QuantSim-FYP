"""What a run may ask for, ``GET /api/simulation/limits``.

The configure page checks a run's size before it is submitted. The bounds on paths, steps and
instruments are fixed, but the most prices one run may generate depends on the deployment's memory
(``QS_MAX_RUN_VALUES``), so the page reads them here instead of repeating them.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from qs_simulation.domain.runs import (
    FULL_STORAGE_MAX_INSTRUMENTS,
    FULL_STORAGE_MAX_VALUES,
    MAX_INSTRUMENTS,
    MIN_PATHS,
)
from qs_simulation.models import MAX_PATHS, MAX_STEPS
from qs_template.auth import Authenticator, Principal


class RunLimits(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "min_paths": 20,
                    "max_paths": 100000,
                    "max_steps": 2520,
                    "max_instruments": 40,
                    "max_run_values": 20000000,
                    "full_storage_max_values": 252000,
                    "full_storage_max_instruments": 10,
                }
            ]
        }
    )

    min_paths: int
    max_paths: int
    max_steps: int
    max_instruments: int
    max_run_values: int = Field(description="Most paths x steps x instruments in one run here")
    full_storage_max_values: int = Field(
        description="Every price is stored when paths x steps is at most this per instrument"
    )
    full_storage_max_instruments: int = Field(description="and there are at most this many")


def build_limit_routers(*, auth: Authenticator, max_run_values: int) -> list[APIRouter]:
    router = APIRouter(prefix="/limits", tags=["limits"])
    Reader = Annotated[Principal, Depends(auth.principal)]

    @router.get("", responses={401: {}})
    async def read_limits(_: Reader) -> RunLimits:
        return RunLimits(
            min_paths=MIN_PATHS,
            max_paths=MAX_PATHS,
            max_steps=MAX_STEPS,
            max_instruments=MAX_INSTRUMENTS,
            max_run_values=max_run_values,
            full_storage_max_values=FULL_STORAGE_MAX_VALUES,
            full_storage_max_instruments=FULL_STORAGE_MAX_INSTRUMENTS,
        )

    return [router]
