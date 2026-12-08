"""Response bodies of the TDA read API (the published contract, ADR 07). Every number that comes
from the maths is a JSON float: these are measurements, not money."""

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EXAMPLE_ANALYSIS = "3b0c8f9e-5d6a-4c1b-9f3e-2a7d4e6b8c10"
EXAMPLE_WINDOW = "7e1d2c3b-4a5f-4e6d-8c7b-9a0f1e2d3c4b"


def _example(value: dict[str, Any]) -> ConfigDict:
    """The model's example in the OpenAPI document."""
    return ConfigDict(json_schema_extra={"example": value})


class AnalysisCounts(BaseModel):
    """How many windows the analysis has stored, skipped and flagged so far."""

    model_config = _example({"windows": 566, "skipped": 0, "flagged": 3})

    windows: int = Field(description="Windows stored")
    skipped: int = Field(description="Windows skipped for having fewer than 8 assets")
    flagged: int = Field(description="Windows flagged as a regime transition")


class AnalysisOut(BaseModel):
    """One TDA analysis: its parameters, progress, versions and outcome."""

    model_config = _example(
        {
            "id": EXAMPLE_ANALYSIS,
            "owner_id": "5f0c1d2e-3a4b-4c5d-8e6f-7a8b9c0d1e2f",
            "status": "succeeded",
            "failure_reason": None,
            "instrument_ids": ["8f1d3c2e-0000-4000-8000-000000000001"],
            "symbols": ["AAPL", "MSFT"],
            "start": "2015-01-02",
            "end": "2026-06-30",
            "window_length": 60,
            "step": 5,
            "grid_points": 200,
            "grid_max": 2.0,
            "qs_quant_version": "0.2.0",
            "tda_code_version": "1",
            "job_id": "9a2e4c6b-1f3d-4e5a-8b7c-0d9e1f2a3b4c",
            "windows_total": 566,
            "windows_done": 566,
            "counts": {"windows": 566, "skipped": 0, "flagged": 3},
            "created_at": "2026-12-04T10:00:00Z",
            "finished_at": "2026-12-04T10:02:41Z",
        }
    )

    id: uuid.UUID
    owner_id: uuid.UUID = Field(description="The user who started it")
    status: Literal["queued", "running", "succeeded", "failed"]
    failure_reason: str | None = Field(description="Why it failed; null unless failed")
    instrument_ids: list[uuid.UUID] = Field(description="The basket as requested")
    symbols: list[str] | None = Field(
        description="The basket's symbols in the market's order; null until the first fetch"
    )
    start: date
    end: date
    window_length: int = Field(description="Sessions per window")
    step: int = Field(description="Sessions between window starts")
    grid_points: int = Field(description="Points of the filtration grid")
    grid_max: float = Field(description="Largest value of the filtration grid")
    qs_quant_version: str
    tda_code_version: str
    job_id: uuid.UUID | None
    windows_total: int | None = Field(description="Windows to analyse; null until fetched")
    windows_done: int = Field(description="Windows stored so far")
    counts: AnalysisCounts
    created_at: datetime
    finished_at: datetime | None


class AnalysisPage(BaseModel):
    """Analyses, newest first."""

    model_config = _example({"items": [], "next_cursor": None})

    items: list[AnalysisOut]
    next_cursor: str | None = Field(
        description="Pass as cursor for the next page; null on the last"
    )


class DroppedOut(BaseModel):
    """An asset left out of a window, with the market's reason."""

    model_config = _example({"symbol": "TSLA", "reason": "constant_series"})

    symbol: str
    reason: str


class WindowOut(BaseModel):
    """One rolling window, as the job stored it, with its score."""

    model_config = _example(
        {
            "id": EXAMPLE_WINDOW,
            "seq": 0,
            "start": "2015-01-02",
            "end": "2015-03-30",
            "n_obs": 60,
            "fingerprint": "9c1fe07a",
            "symbols": ["AAPL", "MSFT"],
            "dropped": [],
            "skipped_reason": None,
            "score": None,
            "score_reason": "insufficient history",
        }
    )

    id: uuid.UUID
    seq: int = Field(description="Position in the analysis, from 0")
    start: date
    end: date
    n_obs: int = Field(description="Sessions every asset has inside the window")
    fingerprint: str = Field(description="The market's fingerprint of the window's input")
    symbols: list[str] = Field(description="The assets kept, in the market's order")
    dropped: list[DroppedOut]
    skipped_reason: str | None = Field(description="Why the window was skipped; null if analysed")
    score: float | None = Field(description="The topological risk score, 0 to 100")
    score_reason: str | None = Field(description="Why there is no score; null when there is one")


class WindowPage(BaseModel):
    """Windows in order."""

    model_config = _example({"items": [], "next_cursor": None})

    items: list[WindowOut]
    next_cursor: str | None = Field(
        description="Pass as cursor for the next page; null on the last"
    )


class DistanceOut(BaseModel):
    """A window's distance matrix, rebuilt from its stored upper triangle."""

    model_config = _example(
        {
            "window_id": EXAMPLE_WINDOW,
            "symbols": ["AAPL", "MSFT"],
            "distance": [[0.0, 0.8], [0.8, 0.0]],
            "correlation": [[1.0, 0.68], [0.68, 1.0]],
        }
    )

    window_id: uuid.UUID
    symbols: list[str]
    distance: list[list[float]] = Field(description="D = sqrt(2 (1 - rho)), n x n")
    correlation: list[list[float]] = Field(
        description="Derived from the stored distance: rho = 1 - D^2 / 2"
    )


class DiagramOut(BaseModel):
    """A window's persistence pairs: finite pairs only, with death after birth."""

    model_config = _example(
        {
            "window_id": EXAMPLE_WINDOW,
            "h0": [[0.0, 0.41]],
            "h1": [[0.62, 0.71]],
            "h0_essential": 1,
        }
    )

    window_id: uuid.UUID
    h0: list[list[float]] = Field(description="Connected components as [birth, death] pairs")
    h1: list[list[float]] = Field(description="Loops as [birth, death] pairs")
    h0_essential: int = Field(description="Components that never die: always 1")


class BettiOut(BaseModel):
    """A window's Betti curves on the filtration grid."""

    model_config = _example(
        {"window_id": EXAMPLE_WINDOW, "grid": [0.0, 0.01], "beta0": [2, 2], "beta1": [0, 0]}
    )

    window_id: uuid.UUID
    grid: list[float]
    beta0: list[int] = Field(description="Connected components at each grid value")
    beta1: list[int] = Field(description="Loops at each grid value")


class LandscapeOut(BaseModel):
    """A window's persistence landscape (from H1) and its norms."""

    model_config = _example(
        {
            "window_id": EXAMPLE_WINDOW,
            "grid": [0.0, 0.01],
            "levels": [[0.0, 0.0]] * 5,
            "l1": 0.0123,
            "l2": 0.0456,
        }
    )

    window_id: uuid.UUID
    grid: list[float]
    levels: list[list[float]] = Field(description="lambda_1 to lambda_5 on the grid")
    l1: float = Field(description="L1 norm of the landscape")
    l2: float = Field(description="L2 norm of the landscape")


class LoopOut(BaseModel):
    """An H1 feature alive at the chosen scale and one cycle of assets that represents it."""

    birth: float = Field(description="Length of the edge whose entry created the loop")
    death: float = Field(description="Length of the edge whose entry closed it")
    cycle: list[int] = Field(
        description="Indices into symbols, in order round the loop, starting with the edge "
        "that created it; empty if no cycle could be traced"
    )


class ComplexOut(BaseModel):
    """A window's Vietoris-Rips complex at one scale, computed from its stored distance matrix
    (C-FR-23)."""

    model_config = _example(
        {
            "window_id": EXAMPLE_WINDOW,
            "scale": 1.2,
            "symbols": ["AAPL", "MSFT", "JPM", "XOM"],
            "edges": [[0, 1], [0, 3], [1, 2], [2, 3]],
            "triangles": [],
            "components": 1,
            "loops": [{"birth": 1.0, "death": 1.414, "cycle": [0, 1, 2, 3]}],
        }
    )

    window_id: uuid.UUID
    scale: float = Field(description="The filtration scale epsilon, a distance in [0, 2]")
    symbols: list[str]
    edges: list[list[int]] = Field(description="Pairs of symbol indices with D <= scale")
    triangles: list[list[int]] = Field(
        description="Triples of symbol indices whose three distances are all <= scale"
    )
    components: int = Field(description="Connected components at the scale (Betti 0)")
    loops: list[LoopOut] = Field(
        description="H1 features alive at the scale (birth <= scale < death): Betti 1"
    )


class WindowSignalOut(BaseModel):
    """One window's results at the analysis's scale ε (ADR 07 D11)."""

    window_id: uuid.UUID
    window_end: date
    l1: float | None = Field(description="L1 norm of the landscape at ε; null if skipped")
    loops: int | None = Field(description="Loops (H1 pairs) born by ε; null if skipped")
    persistence: float | None = Field(
        description="Total persistence of those loops in the diagram cut at ε; null if skipped"
    )
    complexity: float | None = Field(
        description="Topological complexity, 0 to 100: the D6 score of the L1 norm at ε"
    )
    complexity_reason: str | None = Field(description="Why there is no complexity score")
    landscape_distance: float | None = Field(
        description="Distance at ε from the window before; null without an analysed window before"
    )
    threshold: float | None = Field(description="Flag threshold; null until 52 earlier distances")
    flagged: bool = Field(description="A regime transition at ε (D7)")
    shift: float | None = Field(
        description="Regime-shift score, 0 to 100: the distance z-scored against the trailing year"
    )
    shift_reason: str | None = Field(description="Why there is no regime-shift score")


class SignalOut(BaseModel):
    """Every window's scores and flag at one scale ε, computed from the stored diagrams cut at
    ε (C-FR-24). At ε = 2 they equal the stored scores and transitions."""

    model_config = _example(
        {
            "analysis_id": EXAMPLE_ANALYSIS,
            "scale": 1.21,
            "default_scale": 1.21,
            "exploratory": False,
            "windows": [
                {
                    "window_id": EXAMPLE_WINDOW,
                    "window_end": "2020-03-31",
                    "l1": 0.0021,
                    "loops": 3,
                    "persistence": 0.084,
                    "complexity": 31.4,
                    "complexity_reason": None,
                    "landscape_distance": 0.0042,
                    "threshold": 0.0031,
                    "flagged": True,
                    "shift": 88.0,
                    "shift_reason": None,
                }
            ],
        }
    )

    analysis_id: uuid.UUID
    scale: float = Field(description="The filtration scale ε the results are computed at")
    default_scale: float = Field(
        description="The analysis's default ε: the median birth of each window's most "
        "persistent loop (2 if none has a loop)"
    )
    exploratory: bool = Field(
        description="True when ε is neither the default nor 2, the two scales the study tests"
    )
    windows: list[WindowSignalOut] = Field(description="Every stored window, in order")


class ScoreOut(BaseModel):
    """One window's score, or the reason it has none."""

    model_config = _example(
        {"window_id": EXAMPLE_WINDOW, "window_end": "2020-03-31", "score": 91.2, "reason": None}
    )

    window_id: uuid.UUID
    window_end: date
    score: float | None
    reason: str | None


class TransitionOut(BaseModel):
    """One window's landscape distance from the window before, and whether it is flagged."""

    model_config = _example(
        {
            "window_id": EXAMPLE_WINDOW,
            "window_end": "2020-03-31",
            "landscape_distance": 0.31,
            "threshold": 0.12,
            "flagged": True,
        }
    )

    window_id: uuid.UUID
    window_end: date
    landscape_distance: float
    threshold: float | None = Field(description="null until 52 earlier distances exist")
    flagged: bool
