"""Compare an ingestion run of the C22 dataset with the stored expected report (C-FR-20).

    cd services/risk
    QS_USERNAME=test.admin QS_PASSWORD=... uv run --frozen python -m studies.c22.compare \\
        --base-url <apiBaseUrl> --run <run id> [--write-expected]

It signs in (QS_USERNAME and QS_PASSWORD; never printed or written, and neither is the base URL),
then fetches ``GET /api/market/ingestion-runs/{id}`` and every page of
``GET /api/market/ingestion-runs/{id}/rejected``.

- With ``--write-expected`` it writes them to ``contracts/fixtures/c22/expected-report.json``,
  without ids, run ids and timestamps, which differ between environments. It refuses a run that
  has not succeeded.
- Otherwise it compares the run with that file field by field, ignoring the same fields, prints
  every difference and exits 1 on any (0 and "0 differences" when they match).

The other fields come from the dataset alone, so the run must be the first ingestion of QSFLT in
its environment: a second one finds the bars already stored (``new_bars`` 0, no new gaps) and
the rejected bars already recorded.
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from typing import Any
from uuid import UUID

import httpx

from studies.c22.make_dataset import OUT, REPO
from studies.fetch_validation_inputs import SignedInClient

EXPECTED = OUT.parent / "expected-report.json"
RUNS = "/api/market/ingestion-runs"
PAGE = 500  # the most /rejected gives per page
TIMEOUT = 60.0
# Different in every environment and every run, so neither stored nor compared
IGNORED = frozenset(
    {
        "id",
        "run_id",
        "instrument_id",
        "instrument_ids",
        "created_at",
        "started_at",
        "finished_at",
        "rejected_at",
    }
)


async def fetch_run(client: SignedInClient, run_id: UUID) -> dict[str, Any]:
    """The run detail and every rejected bar, in the API's order."""
    run = await client.get_json(f"{RUNS}/{run_id}")
    rejected: list[Any] = []
    while True:
        page = await client.get_json(
            f"{RUNS}/{run_id}/rejected", {"limit": PAGE, "offset": len(rejected)}
        )
        rejected += page["items"]
        if not page["items"] or len(rejected) >= page["total"]:
            break
    if len(rejected) != page["total"]:
        raise SystemExit(f"/rejected gave {len(rejected)} bars, not its total {page['total']}")
    return {"run": run, "rejected": rejected}


def stripped(value: Any) -> Any:
    """``value`` without the fields in IGNORED, at any depth."""
    if isinstance(value, dict):
        return {k: stripped(v) for k, v in value.items() if k not in IGNORED}
    if isinstance(value, list):
        return [stripped(v) for v in value]
    return value


def differences(expected: Any, actual: Any, path: str = "") -> list[str]:
    """Every place where ``actual`` differs from ``expected``, as ``path: expected X, got Y``."""
    where = path or "(the whole report)"
    if isinstance(expected, dict) and isinstance(actual, dict):
        found: list[str] = []
        for key in sorted(expected.keys() | actual.keys()):
            here = f"{path}.{key}" if path else key
            if key not in actual:
                found.append(f"{here}: expected {json.dumps(expected[key])}, missing")
            elif key not in expected:
                found.append(f"{here}: not expected, got {json.dumps(actual[key])}")
            else:
                found += differences(expected[key], actual[key], here)
        return found
    if isinstance(expected, list) and isinstance(actual, list):
        found = []
        for i in range(max(len(expected), len(actual))):
            here = f"{path}[{i}]"
            if i >= len(actual):
                found.append(f"{here}: expected {json.dumps(expected[i])}, missing")
            elif i >= len(expected):
                found.append(f"{here}: not expected, got {json.dumps(actual[i])}")
            else:
                found += differences(expected[i], actual[i], here)
        return found
    if expected != actual or type(expected) is not type(actual):
        return [f"{where}: expected {json.dumps(expected)}, got {json.dumps(actual)}"]
    return []


def dump(report: dict[str, Any]) -> bytes:
    return (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8")


async def fetch(
    base_url: str,
    username: str,
    password: str,
    run_id: UUID,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    async with httpx.AsyncClient(
        base_url=base_url.rstrip("/"), timeout=TIMEOUT, transport=transport
    ) as http:
        client = SignedInClient(http, username, password)
        await client.sign_in()
        return await fetch_run(client, run_id)


def main(
    argv: Sequence[str] | None = None, *, transport: httpx.AsyncBaseTransport | None = None
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", required=True, help="the environment's apiBaseUrl")
    parser.add_argument("--run", type=UUID, required=True, help="the ingestion run's id")
    parser.add_argument(
        "--write-expected", action="store_true", help=f"write {EXPECTED.name} from this run"
    )
    args = parser.parse_args(argv)
    username = os.environ.get("QS_USERNAME")
    password = os.environ.get("QS_PASSWORD")
    if not username or not password:
        raise SystemExit("set QS_USERNAME and QS_PASSWORD")

    actual = stripped(asyncio.run(fetch(args.base_url, username, password, args.run, transport)))
    if args.write_expected:
        status = actual["run"]["status"]
        if status != "succeeded":
            print(f"refused: the run is {status}, not succeeded", file=sys.stderr)
            return 1
        EXPECTED.write_bytes(dump(actual))
        shown = EXPECTED.relative_to(REPO) if EXPECTED.is_relative_to(REPO) else EXPECTED
        print(f"wrote {shown.as_posix()}")
        return 0
    if not EXPECTED.is_file():
        raise SystemExit(f"{EXPECTED.name} does not exist yet: run with --write-expected first")
    found = differences(json.loads(EXPECTED.read_bytes()), actual)
    for line in found:
        print(line)
    print(f"{len(found)} difference{'' if len(found) == 1 else 's'}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
