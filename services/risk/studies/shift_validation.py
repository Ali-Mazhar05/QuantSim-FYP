"""The pre-registered test of the regime-shift score (ADR 07 D11, C-FR-24).

Run from services/risk on the inputs ``studies/fetch_validation_inputs.py`` saved for the
validation study (C-FR-17), so it needs no service and puts no load on DEV:

    uv run --frozen python -m studies.shift_validation

It reads ``studies/data/windows-60-5.json`` and ``returns.json`` and writes
``docs/report/tda-regime-shift.md`` and ``docs/report/figures/tda-regime-shift.png``. Every
TDA stage is the service's own code: the windows are cleaned and their Rips diagrams computed as
the job does, then ``qs_risk.domain.tda.scale.at_scale`` gives the regime-shift score and flags
at a scale, exactly as the signal read does.

D11 fixes the test before the data is seen. It runs at the analysis default ε and at ε = 2, and
reports both, whatever they show; no other ε enters the report.

1. Primary: the Spearman partial correlation between the regime-shift score and the next 20
   sessions' realised volatility of the equal-weight basket, controlling for the last 20
   sessions' volatility, with a moving-block bootstrap 95% interval (blocks of 20, 2,000
   resamples). It supports the score as a risk signal if the interval lies above zero,
   contradicts it if it lies below, and is inconclusive otherwise.
2. Secondary: the C-FR-17 event study for the regime-shift score. Reported, not scored.

All randomness comes from ``numpy.random.default_rng(20261)``, drawn in a fixed order: the
primary and then the event study at the default ε, then both at ε = 2.
"""

import argparse
import math
import os
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from qs_risk.domain.tda import GRID
from qs_risk.domain.tda.distance import clean_window, correlation_distance
from qs_risk.domain.tda.persistence import rips_diagrams
from qs_risk.domain.tda.scale import at_scale, default_scale
from qs_risk.ports import CorrelationWindow
from studies.tda_validation import (
    BASELINE,
    BLOCK,
    BLOCK_RESAMPLES,
    BLUE,
    DATA,
    EVENTS,
    FIGURES,
    GREY,
    HORIZON,
    RED,
    REPO,
    SEED,
    TEXT,
    Estimate,
    EventStudy,
    Returns,
    Series,
    _ci,
    _dates,
    _f,
    _figure,
    _save,
    _too_short,
    block_indices,
    event_study,
    interval,
    load_returns,
    load_windows,
    realised,
    returns_file,
    shared_sessions,
    spearman_rows,
    windows_file,
)

type Floats = NDArray[np.float64]

REPORT = REPO / "docs" / "report" / "tda-regime-shift.md"
FIGURE = "tda-regime-shift.png"

SUPPORTS = "supports"
CONTRADICTS = "contradicts"
INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, eq=False)
class Diagrams:
    """Each window's H1 diagram, or why it was skipped, in window order."""

    ends: tuple[date, ...]
    h1: list[Floats | None]
    skipped: list[str | None]


def diagrams(windows: Sequence[CorrelationWindow]) -> Diagrams:
    """Clean each window and compute its Rips diagram, as the job does (D3, D4)."""
    h1: list[Floats | None] = []
    skipped: list[str | None] = []
    for w in windows:
        cells = [[None if math.isnan(v) else float(v) for v in row] for row in w.matrix]
        clean = clean_window(cells, list(w.symbols), dict(w.reasons))
        if clean.skipped_reason is not None:
            h1.append(None)
            skipped.append(clean.skipped_reason)
        else:
            h1.append(rips_diagrams(correlation_distance(clean.rho)).h1)
            skipped.append(None)
    return Diagrams(tuple(w.end for w in windows), h1, skipped)


def shift_series(d: Diagrams, step: int, scale: float) -> Series:
    """The regime-shift score and flags of every window at ``scale``, as the signal read gives
    them; the score sits where the study's ``Series`` keeps a score."""
    results = at_scale(d.h1, d.skipped, step, scale, GRID)
    return Series(
        d.ends,
        tuple(r.l1 for r in results),
        tuple(r.shift.value for r in results),
        tuple(r.transition is not None and r.transition.flagged for r in results),
    )


def partial_rows(x: Floats, y: Floats, z: Floats) -> Floats:
    """Spearman partial correlation of x and y given z, row by row: the partial correlation
    formula applied to the three Spearman rhos,
    ``(r_xy - r_xz r_yz) / sqrt((1 - r_xz^2)(1 - r_yz^2))``."""
    rxy = spearman_rows(x, y)
    rxz = spearman_rows(x, z)
    ryz = spearman_rows(y, z)
    with np.errstate(divide="ignore", invalid="ignore"):
        r: Floats = (rxy - rxz * ryz) / np.sqrt((1 - rxz * rxz) * (1 - ryz * ryz))
    return r


@dataclass(frozen=True, eq=False)
class Primary:
    """The primary test at one scale: the paired series and the partial correlation."""

    ends: tuple[date, ...]
    score: Floats
    forward: Floats
    trailing: Floats
    partial: Estimate
    verdict: str


def verdict(e: Estimate) -> str:
    """D11's rule: above zero supports, below zero contradicts, otherwise inconclusive."""
    if math.isfinite(e.low) and e.low > 0:
        return SUPPORTS
    if math.isfinite(e.high) and e.high < 0:
        return CONTRADICTS
    return INCONCLUSIVE


def primary(
    s: Series, returns: Returns, rng: np.random.Generator, block: int, resamples: int
) -> Primary:
    """The windows with a score and 20 sessions on each side, paired with the equal-weight
    basket's realised volatility over the next and the last 20 sessions (as C-FR-17 pairs
    them), and the Spearman partial correlation with its moving-block interval."""
    days, values = shared_sessions(returns)
    basket = values.mean(axis=1)
    at = {d: i for i, d in enumerate(days)}
    ends, score, forward, trailing = [], [], [], []
    for d, v in zip(s.ends, s.scores, strict=True):
        k = at.get(d)
        if v is None or k is None or k + HORIZON >= len(days) or k + 1 < HORIZON:
            continue
        ends.append(d)
        score.append(v)
        forward.append(realised(basket[k + 1 : k + 1 + HORIZON]))
        trailing.append(realised(basket[k + 1 - HORIZON : k + 1]))
    x, f, t = (np.array(v, dtype=np.float64) for v in (score, forward, trailing))
    n = len(x)
    if n < 4:
        e = Estimate(math.nan, math.nan, math.nan, n)
    else:
        value = float(partial_rows(x, f, t))
        index = block_indices(n, rng, block, resamples)
        lo, hi = _too_short(n, block) or interval(partial_rows(x[index], f[index], t[index]))
        e = Estimate(value, lo, hi, n)
    return Primary(tuple(ends), x, f, t, e, verdict(e))


@dataclass(frozen=True, eq=False)
class AtScale:
    label: str
    scale: float
    series: Series
    primary: Primary
    events: EventStudy


@dataclass(frozen=True, eq=False)
class Results:
    windows: int
    skipped: int
    start: date
    end: date
    fetched: str
    default: float
    scales: list[AtScale]
    block: int
    resamples: int
    seconds: float


def study(
    windows: Sequence[CorrelationWindow],
    returns: Returns,
    fetched: str,
    *,
    block: int = BLOCK,
    resamples: int = BLOCK_RESAMPLES,
) -> Results:
    began = time.perf_counter()
    rng = np.random.default_rng(SEED)
    d = diagrams(windows)
    default = default_scale(d.h1)
    _, step = BASELINE
    scales = []
    for label, scale in (("the default ε", default), ("ε = 2", 2.0)):
        s = shift_series(d, step, scale)
        p = primary(s, returns, rng, block, resamples)
        e = event_study(s, returns, rng, block, resamples)
        scales.append(AtScale(label, scale, s, p, e))
    return Results(
        len(windows),
        sum(r is not None for r in d.skipped),
        windows[0].end if windows else date.min,
        windows[-1].end if windows else date.min,
        fetched,
        default,
        scales,
        block,
        resamples,
        time.perf_counter() - began,
    )


def plot(r: Results, path: Path) -> None:
    """The regime-shift score of every window at each scale, flagged windows marked."""
    figure, axes = _figure(6.4, 4.6, rows=len(r.scales))
    for ax, a in zip(axes, r.scales, strict=True):
        ends = _dates(a.series.ends)
        values = np.array([math.nan if v is None else v for v in a.series.scores])
        ax.plot(ends, values, color=BLUE, linewidth=0.9)
        flagged = [i for i, f in enumerate(a.series.flagged) if f]
        ax.scatter(
            ends[flagged], np.full(len(flagged), 102.0), marker="v", s=14, color=RED, zorder=3
        )
        for _, start, end in EVENTS:
            ax.axvspan(_dates([start])[0], _dates([end])[0], color=GREY, alpha=0.15, linewidth=0)
        ax.set_ylim(0, 106)
        ax.set_ylabel("Regime-shift score", fontsize=8, color=TEXT)
        ax.set_title(
            f"At {a.label} ({a.scale:.3f}): triangles are flagged windows, "
            "grey bands the stress periods",
            fontsize=8,
            color=TEXT,
            loc="left",
        )
        ax.xaxis_date()
    _save(figure, path)


def render(r: Results, figure: str) -> str:
    lines = [
        "# The regime-shift score: the pre-registered test (ADR 07 D11)",
        "",
        "Generated by `services/risk/studies/shift_validation.py`; do not edit by hand. C-FR-24.",
        "",
        f"Inputs: the validation study's 40-name basket at 60 / 5, {r.windows} windows ending "
        f"{r.start} to {r.end} ({r.skipped} skipped), fetched from DEV on {r.fetched}. "
        f"The analysis default ε is {r.default:.6f}: the median birth of each window's "
        "most persistent loop.",
        "",
        "The test was written into ADR 07 D11 and committed (`08a4d37`) before any result at a "
        "scale was computed. Its rule: the regime-shift score **supports** being a risk signal if "
        "the 95% interval of its Spearman partial correlation with the next 20 sessions' realised "
        "volatility, controlling for the last 20 sessions', lies above zero; it **contradicts** it "
        "if the interval lies below zero; otherwise the test is **inconclusive**.",
        "",
        "## Primary",
        "",
        "| Scale | Windows paired (n) | Partial Spearman rho [95% interval] | Result |",
        "|---|---|---|---|",
    ]
    for a in r.scales:
        lines.append(
            f"| {a.label} ({a.scale:.3f}) | {a.primary.partial.n} | {_ci(a.primary.partial)} "
            f"| {a.primary.verdict} |"
        )
    lines += [
        "",
        f"Intervals: moving-block bootstrap, blocks of {r.block} windows, {r.resamples:,} "
        "resamples, seeded. For reference, the plain Spearman rho of the score with the next 20 "
        "sessions' volatility, and of the last 20 sessions' volatility with the next 20 "
        "sessions':",
        "",
        "| Scale | Score and next 20 | Last 20 and next 20 | Flagged windows |",
        "|---|---|---|---|",
    ]
    for a in r.scales:
        lines.append(
            f"| {a.label} | {_ci(a.events.score_forward)} | {_ci(a.events.trailing_forward)} "
            f"| {sum(a.series.flagged)} |"
        )
    lines += [
        "",
        "## Secondary: the stress periods (reported, not scored)",
        "",
        "The mean regime-shift score inside each period, and where it falls among every run of "
        "as many consecutive scored windows (its percentile).",
        "",
    ]
    for a in r.scales:
        lines += [
            f"At {a.label}:",
            "",
            "| Period | Windows | Scored | Mean score | Percentile | Peak (window end) | Flagged |",
            "|---|---|---|---|---|---|---|",
        ]
        for e in a.events.rows:
            peak = "-" if e.peak_end is None else f"{_f(e.peak, 1)} ({e.peak_end})"
            lines.append(
                f"| {e.name} | {e.windows} | {e.scored} | {_f(e.mean, 1)} | {_f(e.percentile, 0)} "
                f"| {peak} | {e.flagged} |"
            )
        lines.append("")
    lines += [
        f"![The regime-shift score of every window at both scales]({figure})",
        "",
        f"Computed in {r.seconds / 60:.1f} minutes.",
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, default=DATA, help="the fetched inputs")
    parser.add_argument("--report", type=Path, default=REPORT, help="the Markdown report")
    parser.add_argument("--figures", type=Path, default=FIGURES, help="the folder for the figure")
    parser.add_argument("--block-resamples", type=int, default=BLOCK_RESAMPLES)
    args = parser.parse_args(argv)

    length, step = BASELINE
    windows = load_windows(windows_file(args.data, length, step))
    returns, fetched = load_returns(returns_file(args.data))
    results = study(windows, returns, fetched, resamples=args.block_resamples)
    plot(results, args.figures / FIGURE)
    link = (Path(os.path.relpath(args.figures, args.report.parent)) / FIGURE).as_posix()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(render(results, link), encoding="utf-8", newline="\n")
    for a in results.scales:
        e = a.primary.partial
        line = f"{a.label}: partial rho {_ci(e)}, n {e.n}: {a.primary.verdict}"
        print(line.encode("ascii", "replace").decode("ascii"))
    print(f"report written to {args.report.name} in {results.seconds / 60:.1f} minutes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
