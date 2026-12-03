"""Settings of the Risk service, on top of the template's (all ``QS_*``)."""

from pydantic import Field, SecretStr

from qs_template import ServiceSettings


class RiskSettings(ServiceSettings):
    service_name: str = "risk"

    # Redis for the shared token revocation list
    redis_url: SecretStr

    # Job worker (qs_template.jobs)
    job_lease_seconds: float = Field(default=60.0, gt=0)
    job_max_attempts: int = Field(default=3, ge=1)
    job_poll_seconds: float = Field(default=2.0, gt=0)

    # DEV runs the job worker and outbox relay inside the API process (one container per
    # service); other environments run them in their own containers
    embedded_workers: bool = False

    # Where TDA analyses read their rolling correlations (ADR 07 D2). A file in the market's
    # response shape wins (tests and offline runs); otherwise the market service at this URL,
    # for example "http://market:8000". With neither, POST /tda/analyses answers 503 and the
    # job is not registered.
    risk_correlation_file: str = ""
    risk_market_url: str = ""
