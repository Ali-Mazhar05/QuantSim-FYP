"""What the TDA job needs from outside the service: rolling correlation windows (ADR 07 D2).

The job depends on the :class:`CorrelationSource` port, not on HTTP. The deployed service reads
the market service's correlation API (C4) through ``adapters.market_correlations``; tests and
offline runs read a recorded or generated file through ``adapters.file_correlations``.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol
from uuid import UUID

import numpy as np
from numpy.typing import NDArray


class PermanentCorrelationError(Exception):
    """The market service refused the request for good (an unknown instrument, a basket without
    returns, every chunk too large). Retrying cannot help: the analysis fails with this reason."""


class CorrelationChanged(Exception):
    """The market data changed between two chunks of one fetch: the repeated window came back
    with another fingerprint. Transient: the job is retried and fetches again from the start."""


@dataclass(frozen=True, eq=False)
class CorrelationWindow:
    """One rolling window as the market service computed it.

    ``matrix`` is in the order of ``symbols``, with NaN where the market sent null.
    ``reasons`` maps a symbol with undefined cells to the market's reason for them.
    """

    start: date
    end: date
    n_obs: int
    fingerprint: str
    symbols: tuple[str, ...]
    matrix: NDArray[np.float64]
    reasons: Mapping[str, str]

    def cells(self) -> list[list[float | None]]:
        """The matrix as the cleaning step takes it: floats, and None for undefined cells."""
        return [[None if math.isnan(v) else float(v) for v in row] for row in self.matrix]


class CorrelationSource(Protocol):
    async def windows(
        self, instrument_ids: Sequence[UUID], start: date, end: date, length: int, step: int
    ) -> list[CorrelationWindow]:
        """Every rolling window of ``length`` sessions, ``step`` sessions apart, between ``start``
        and ``end``, in order. Raises :class:`PermanentCorrelationError` when the request can never
        succeed; anything else it raises is transient."""
        ...


def symbol_reasons(unavailable: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """The reason for each symbol named in the market's ``unavailable`` list (ADR 07 D2): the
    reason of its ``(s, s)`` entry when there is one, otherwise of the first entry naming it."""
    first: dict[str, str] = {}
    diagonal: dict[str, str] = {}
    for entry in unavailable:
        row, column, reason = str(entry["row"]), str(entry["column"]), str(entry["reason"])
        for symbol in (row, column):
            first.setdefault(symbol, reason)
        if row == column:
            diagonal.setdefault(row, reason)
    return first | diagonal


def parse_window(window: Mapping[str, Any]) -> CorrelationWindow:
    """One window of the market's correlation response (C4). Cells are 8-decimal strings or
    null, so each is converted with ``float()`` and null becomes NaN."""
    matrix = np.array(
        [[math.nan if cell is None else float(cell) for cell in row] for row in window["matrix"]],
        dtype=np.float64,
    )
    symbols = tuple(str(s) for s in window["symbols"])
    return CorrelationWindow(
        start=date.fromisoformat(str(window["start"])),
        end=date.fromisoformat(str(window["end"])),
        n_obs=int(window["n_obs"]),
        fingerprint=str(window["fingerprint"]),
        symbols=symbols,
        matrix=matrix.reshape(len(symbols), len(symbols)),
        reasons=symbol_reasons(window.get("unavailable", [])),
    )
