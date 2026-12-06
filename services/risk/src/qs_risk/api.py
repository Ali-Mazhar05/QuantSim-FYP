"""HTTP API of the Risk service, under ``/api/risk``."""

from fastapi import APIRouter

from qs_risk.api_tda import build_tda_routers
from qs_risk.ports import CorrelationSource
from qs_risk.settings import RiskSettings
from qs_template import Database
from qs_template.auth import Authenticator


def build_routers(
    *,
    auth: Authenticator,
    database: Database,
    settings: RiskSettings,
    source: CorrelationSource | None,
) -> list[APIRouter]:
    """Every router of the service. Add new routers here."""
    return build_tda_routers(auth=auth, database=database, settings=settings, source=source)
