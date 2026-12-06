"""The parameter-recovery study (Lane C guide §7.5), shared by the CI test (10
replications) and the full study script (50 replications)."""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from qs_quant.calibration import FitResult, fit_gbm, fit_merton, fit_ou
from tests.calibration import simulate as sim

N_GBM_OU = 2_520
N_MERTON = 5_000
COVERAGE = 0.85
LOOSE_COVERAGE = 0.80
LOOSE = {("merton", "lam"), ("merton", "sigma_j")}
Z_95 = 1.959963984540054  # the 97.5% standard normal quantile


def wilson_interval(hits: int, n: int, z: float = Z_95) -> tuple[float, float]:
    """The Wilson score interval for a binomial proportion p = hits / n (95% by default).

    With p = hits / n:

        centre = (p + z^2 / (2n)) / (1 + z^2 / n)
        half = z / (1 + z^2 / n) * sqrt(p (1 - p) / n + z^2 / (4 n^2))
        CI = [centre - half, centre + half]

    It inverts the score test, so its bounds L solve (p - L)^2 = z^2 L (1 - L) / n. Unlike
    the Wald interval it stays inside [0, 1] and does not collapse to a point at p = 0 or
    p = 1, which matters here because coverages of 48/50 to 50/50 are typical.

    Reference: Wilson, E. B. (1927), "Probable inference, the law of succession, and
    statistical inference", J. American Statistical Association 22(158), 209-212; Brown,
    Cai and DasGupta (2001), "Interval estimation for a binomial proportion", Statistical
    Science 16(2), 101-133.
    """
    if n <= 0 or not 0 <= hits <= n:
        raise ValueError(f"need 0 <= hits <= n and n > 0, got hits={hits}, n={n}")
    p = hits / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z / denominator * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    # Exact at the edges: p = 0 has lower bound 0 and p = 1 upper bound 1
    lower = 0.0 if hits == 0 else max(0.0, centre - half)
    upper = 1.0 if hits == n else min(1.0, centre + half)
    return lower, upper


@dataclass(frozen=True)
class ParameterRecovery:
    model: str
    name: str
    true: float
    mean_estimate: float
    mean_se: float
    hits: int  # replications with the true value in estimate +- 2 SE
    replications: int
    standardised_bias: float  # mean(estimate - true) / mean(SE)
    required_coverage: float

    @property
    def coverage(self) -> float:
        """The share of replications with the true value in estimate +- 2 SE."""
        return self.hits / self.replications

    @property
    def coverage_interval(self) -> tuple[float, float]:
        """The 95% Wilson interval of the coverage (C-NFR-14)."""
        return wilson_interval(self.hits, self.replications)

    @property
    def passes(self) -> bool:
        return self.coverage >= self.required_coverage and abs(self.standardised_bias) < 1


def _sample(model: str, replication: int) -> FitResult:
    g = sim.rng(model, replication)
    if model == "gbm":
        return fit_gbm(sim.gbm_log_returns(g, N_GBM_OU, **sim.GBM_TRUE))
    if model == "ou":
        return fit_ou(sim.ou_log_prices(g, N_GBM_OU, **sim.OU_TRUE))
    return fit_merton(sim.merton_log_returns(g, N_MERTON, **sim.MERTON_TRUE))


TRUTH: dict[str, dict[str, float]] = {
    "gbm": sim.GBM_TRUE,
    "ou": sim.OU_TRUE,
    "merton": sim.MERTON_TRUE,
}


def recover(
    model: str, replications: int, fit: Callable[[str, int], FitResult] = _sample
) -> list[ParameterRecovery]:
    """Fit ``replications`` simulated samples and summarise each parameter."""
    fits = [fit(model, rep) for rep in range(replications)]
    refused = [f.refusal_reason for f in fits if f.refused]
    if refused:
        raise AssertionError(f"{model}: {len(refused)} replications refused, e.g. {refused[0]}")
    out = []
    for name, true in TRUTH[model].items():
        est = np.array([f.params[name] for f in fits])
        se = np.array([f.std_errors[name] for f in fits])
        if not np.all(np.isfinite(se)):
            raise AssertionError(f"{model}.{name}: a standard error is not finite")
        mean_se = float(np.mean(se))
        out.append(
            ParameterRecovery(
                model=model,
                name=name,
                true=true,
                mean_estimate=float(np.mean(est)),
                mean_se=mean_se,
                hits=int(np.sum(np.abs(est - true) <= 2 * se)),
                replications=replications,
                standardised_bias=float(np.mean(est - true)) / mean_se,
                required_coverage=LOOSE_COVERAGE if (model, name) in LOOSE else COVERAGE,
            )
        )
    return out


def table(rows: list[ParameterRecovery], replications: int) -> str:
    """The results as a Markdown table, each coverage with its hits, n and 95% Wilson CI."""
    lines = [
        "| Model | Parameter | True | Mean estimate | Mean SE "
        f"| Coverage (+-2 SE, {replications} reps) | Hits / n | 95% CI (Wilson) "
        "| Required | Standardised bias | Pass |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        low, high = row.coverage_interval
        lines.append(
            f"| {row.model} | {row.name} | {row.true:.4g} | {row.mean_estimate:.4g} | "
            f"{row.mean_se:.3g} | {row.coverage:.0%} | {row.hits}/{row.replications} | "
            f"{low:.1%} to {high:.1%} | {row.required_coverage:.0%} | "
            f"{row.standardised_bias:+.2f} | {'yes' if row.passes else 'NO'} |"
        )
    return "\n".join(lines)


_COVERAGE_COLUMN = re.compile(r"Coverage \(\+-2 SE, (\d+) reps\)")


def parse_table(text: str) -> list[ParameterRecovery]:
    """The rows of a rendered study report, read back without refitting.

    Accepts the current table and the earlier one without the hits and interval columns.
    There a coverage is hits / n printed as a whole percent, which identifies hits exactly
    while 100 / n >= 1, that is n <= 100 (the study has 50); a coverage that does not
    round-trip raises ValueError.
    """
    lines = text.splitlines()
    header = next((line for line in lines if line.startswith("| Model |")), None)
    found = _COVERAGE_COLUMN.search(header or "")
    if header is None or found is None:
        raise ValueError("no recovery table with a coverage column in the report")
    n = int(found.group(1))
    columns = [c.strip() for c in header.strip().strip("|").split("|")]
    coverage_column = found.group(0)
    rows = []
    for line in lines:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not line.startswith("| ") or cells[0] not in TRUTH:
            continue
        cell = dict(zip(columns, cells, strict=True))
        model, name = cell["Model"], cell["Parameter"]
        if "Hits / n" in cell:
            hits = int(cell["Hits / n"].split("/")[0])
        else:
            shown = cell[coverage_column]
            hits = round(float(shown.rstrip("%")) / 100 * n)
            if f"{hits / n:.0%}" != shown:
                raise ValueError(f"{model}.{name}: coverage {shown} is not k/{n}")
        rows.append(
            ParameterRecovery(
                model=model,
                name=name,
                true=TRUTH[model][name],
                mean_estimate=float(cell["Mean estimate"]),
                mean_se=float(cell["Mean SE"]),
                hits=hits,
                replications=n,
                standardised_bias=float(cell["Standardised bias"]),
                required_coverage=LOOSE_COVERAGE if (model, name) in LOOSE else COVERAGE,
            )
        )
    return rows


__all__ = ["ParameterRecovery", "parse_table", "recover", "table", "wilson_interval"]
