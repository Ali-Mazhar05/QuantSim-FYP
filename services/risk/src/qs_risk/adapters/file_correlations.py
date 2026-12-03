"""Rolling correlation windows from a JSON file in the market service's response shape (C4), for
tests and offline runs. The recorded fixture ``contracts/fixtures/correlation_rolling_60_5.json``
has this shape, and so do the files ``tests/support/correlations.py`` generates."""

import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID

from qs_risk.ports import CorrelationWindow, PermanentCorrelationError, parse_window


class FileCorrelationSource:
    """The windows of one file. The file says which rolling schedule it holds
    (``meta.request.rolling``); a request for another length or step is refused.

    The file names its instruments by symbol, so the instrument ids of a request are not used:
    an analysis read from a file covers the file's basket.
    """

    def __init__(self, path: Path) -> None:
        document: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
        rolling = document.get("meta", {}).get("request", {}).get("rolling")
        if not isinstance(rolling, dict) or "length" not in rolling or "step" not in rolling:
            raise ValueError(f"{path} has no meta.request.rolling: its schedule is unknown")
        self.length = int(rolling["length"])
        self.step = int(rolling["step"])
        self._windows = [parse_window(w) for w in document["windows"]]

    async def windows(
        self, instrument_ids: Sequence[UUID], start: date, end: date, length: int, step: int
    ) -> list[CorrelationWindow]:
        if (length, step) != (self.length, self.step):
            raise PermanentCorrelationError(
                f"the correlation file holds windows of {self.length} sessions every "
                f"{self.step}, not {length} every {step}"
            )
        return [w for w in self._windows if w.start >= start and w.end <= end]
