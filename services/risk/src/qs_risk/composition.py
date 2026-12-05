"""How the service's pieces are put together: where TDA analyses read their correlations, and the
job handlers built from that. The API process (embedded workers) and the standalone worker both
use this, so a job is run by the same code wherever it is claimed.

The correlation source is a file when ``QS_RISK_CORRELATION_FILE`` is set (tests and offline
runs), else the market service through the service client (K3) when ``QS_RISK_MARKET_URL`` is set,
else none: then POST /tda/analyses answers 503 and the job is not registered.
"""

from collections.abc import Mapping
from pathlib import Path

import httpx

from qs_risk.adapters.file_correlations import FileCorrelationSource
from qs_risk.adapters.market_client import JsonPoster
from qs_risk.adapters.market_correlations import MarketCorrelationSource
from qs_risk.jobs import HANDLERS
from qs_risk.ports import CorrelationSource
from qs_risk.settings import RiskSettings
from qs_risk.tda_job import KIND as TDA_ANALYSIS
from qs_risk.tda_job import make_handler
from qs_template import Database
from qs_template.jobs import Handler
from qs_template.logging import get_logger
from qs_template.service_client import ServiceClient, service_tokens_from_settings

log = get_logger(__name__)

# One C4 chunk takes about 8 s of market work at 40 names; K3's default of 10 s is too short
MARKET_TIMEOUT_SECONDS = 90.0


def market_source(
    settings: RiskSettings, *, transport: httpx.AsyncBaseTransport | None = None
) -> MarketCorrelationSource:
    """The market's correlations through one service client: service token, timeouts, retries and a
    circuit breaker (K3). ``transport`` lets a test stand in for the network."""
    client = ServiceClient(
        settings.risk_market_url,
        caller="risk",
        tokens=service_tokens_from_settings(settings),
        timeout_seconds=MARKET_TIMEOUT_SECONDS,
        transport=transport,
    )
    return MarketCorrelationSource(JsonPoster(client))


def correlation_source(settings: RiskSettings) -> CorrelationSource | None:
    """What this deployment reads correlations from.

    A market URL without service credentials is a configuration mistake, but it must not take the
    whole service down (its health and its reads of stored analyses still work): it is logged and
    POST /tda/analyses answers 503 until the credentials are set."""
    if settings.risk_correlation_file:
        return FileCorrelationSource(Path(settings.risk_correlation_file))
    if settings.risk_market_url:
        try:
            return market_source(settings)
        except ValueError as error:
            log.error(
                "the market URL is set but the service credentials are not usable: "
                "TDA analyses are unavailable",
                reason=str(error),
            )
    return None


def build_handlers(
    settings: RiskSettings, database: Database, source: CorrelationSource | None
) -> Mapping[str, Handler]:
    """The handlers a worker can run: the TDA job only when there is a correlation source."""
    handlers: dict[str, Handler] = dict(HANDLERS)
    if source is not None:
        handlers[TDA_ANALYSIS] = make_handler(database, source, settings.job_max_attempts)
    return handlers
