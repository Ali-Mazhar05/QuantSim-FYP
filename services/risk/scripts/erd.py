"""Regenerate the risk_db entity-relationship diagram from the table definitions.

    uv run python scripts/erd.py            # rewrite docs/diagrams/risk_db.{mmd,md}
    uv run python scripts/erd.py --check    # exit 1 if the committed files are stale

The diagram comes from the same tables the migrations are tested against, and
tests/test_erd.py fails whenever the committed files differ from a fresh generation, so
the ERD in the repository always matches the real schema.
"""

import argparse
import sys
from pathlib import Path

from qs_risk.models import metadata
from qs_template.erd import mermaid_erd
from qs_template.messaging import messaging_metadata

REPO_ROOT = Path(__file__).resolve().parents[3]
DIAGRAMS = REPO_ROOT / "docs" / "diagrams"

INTRO = """\
# risk_db: entity-relationship diagram

Database of the Risk service (Lane C), PostgreSQL 17 with TimescaleDB.

**Generated, do not edit by hand.** Run `uv run python scripts/erd.py` in
`services/risk` after any schema change; `tests/test_erd.py` fails while this file is out
of date. The source is the table definitions in `services/risk/src/qs_risk/models.py`
(checked against the migrations by `tests/test_schema.py`) plus the job queue, outbox and
processed-events tables from `libs/qs_template`.

How to read it:
- `PK` primary key, `FK` foreign key, `UK` unique.
- `"optional"` columns may be empty; every other column is required.
- `array` columns hold PostgreSQL arrays: the basket's instrument ids and symbols, the
  condensed distance matrix, the 200 Betti counts and the 5 x 200 landscape levels.
- A TDA analysis has one `tda_window` per rolling window. A window that is not skipped has
  every stage of the pipeline: its distance matrix, persistence pairs, Betti curves and
  landscape. Every window has a score, or the reason it has none, and a window whose
  previous window was also analysed has a regime transition.
- `topological_risk_score` is a TimescaleDB hypertable partitioned by `window_end`.
- Deleting an analysis deletes its windows and everything that hangs on them.
"""


def diagram() -> str:
    return mermaid_erd(metadata, messaging_metadata, title="risk_db")


def markdown(mermaid: str) -> str:
    return f"{INTRO}\n```mermaid\n{mermaid}```\n"


def expected_files() -> dict[Path, str]:
    mermaid = diagram()
    return {
        DIAGRAMS / "risk_db.mmd": mermaid,
        DIAGRAMS / "risk_db.md": markdown(mermaid),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="fail if the files are stale")
    args = parser.parse_args()
    stale = []
    for path, content in expected_files().items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == content:
            continue
        if args.check:
            stale.append(path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
            print(f"wrote {path.relative_to(REPO_ROOT)}")
    if stale:
        names = ", ".join(str(p.relative_to(REPO_ROOT)) for p in stale)
        sys.exit(f"stale: {names}; run uv run python scripts/erd.py")


if __name__ == "__main__":
    main()
