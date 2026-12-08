"""The TDA read API (C-FR-15, C-FR-16): every artifact equals what the job stored, unknown ids are
404, an artifact of a skipped window is 409, paging walks every row exactly once, and a job that
K1 failed shows its analysis as failed."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from pydantic import SecretStr
from sqlalchemy import text, update

from qs_risk.adapters.file_correlations import FileCorrelationSource
from qs_risk.domain.tda import GRID
from qs_risk.domain.tda.filtration import complex_at
from qs_risk.domain.tda.landscape import landscapes, norms
from qs_risk.domain.tda.scale import cut, default_scale
from qs_risk.models import job, tda_analysis
from qs_risk.settings import RiskSettings
from qs_template import Database
from qs_template.auth import Role
from tests.support.analyses import analysed, queued_analysis
from tests.support.auth import API, bearer, make_token, risk_app
from tests.support.correlations import blank_assets, fingerprints, make_correlation_file

pytestmark = pytest.mark.db

N_ASSETS, N_WINDOWS = 10, 60
DROPPED_AT, SKIPPED_AT = 2, 4
SKIPPED = "7 assets with a defined correlation, at least 8 needed"
VIEWER = bearer(make_token(Role.VIEWER))


@dataclass
class Reads:
    http: httpx.AsyncClient
    database: Database
    settings: RiskSettings
    path: Path
    analysis_id: uuid.UUID

    @property
    def base(self) -> str:
        return f"{API}/tda/analyses/{self.analysis_id}"

    async def get(self, url: str, **params: Any) -> httpx.Response:
        return await self.http.get(url, headers=VIEWER, params=params)

    async def ok(self, url: str, **params: Any) -> Any:
        response = await self.get(url, **params)
        assert response.status_code == 200, response.text
        return response.json()

    async def rows(self, query: str, **params: Any) -> list[Any]:
        async with self.database.transaction() as session:
            return list((await session.execute(text(query), params)).all())

    async def windows(self) -> list[dict[str, Any]]:
        page = await self.ok(f"{self.base}/windows", limit=1000)
        items: list[dict[str, Any]] = page["items"]
        return items


@pytest.fixture
async def reads(migrated_database_url: str, tmp_path: Path) -> AsyncIterator[Reads]:
    settings = RiskSettings(
        database_url=SecretStr(migrated_database_url),
        redis_url=SecretStr("redis://127.0.0.1:1/0"),
        auth_jwks_url="http://127.0.0.1:1/jwks.json",
        content_hash="test-hash",
    )
    path = make_correlation_file(tmp_path / "windows.json", N_ASSETS, N_WINDOWS, seed=21)
    blank_assets(path, DROPPED_AT, ["S05"], "constant_series")
    blank_assets(path, SKIPPED_AT, ["S01", "S02", "S03"], "insufficient_observations")
    database = Database(settings)
    analysis_id = await analysed(database, settings, path)
    app = risk_app(settings, database, FileCorrelationSource(path))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://risk"
    ) as http:
        yield Reads(http, database, settings, path, analysis_id)
    await database.close()


async def test_the_analysis_shows_its_progress_parameters_versions_and_counts(reads: Reads) -> None:
    found = await reads.ok(reads.base)
    assert found["id"] == str(reads.analysis_id)
    assert (found["status"], found["failure_reason"]) == ("succeeded", None)
    assert (found["windows_total"], found["windows_done"]) == (N_WINDOWS, N_WINDOWS)
    assert (found["window_length"], found["step"], found["grid_points"], found["grid_max"]) == (
        60,
        5,
        200,
        2.0,
    )
    assert found["symbols"] == [f"S{i:02d}" for i in range(1, N_ASSETS + 1)]
    assert found["tda_code_version"] == "1" and found["qs_quant_version"]
    flagged = await reads.rows(
        "SELECT count(*) AS n FROM regime_transition t JOIN tda_window w ON w.id = t.window_id"
        " WHERE w.analysis_id = :a AND t.flagged",
        a=reads.analysis_id,
    )
    assert found["counts"] == {"windows": N_WINDOWS, "skipped": 1, "flagged": flagged[0].n}
    assert found["finished_at"] is not None


async def test_the_windows_are_what_the_job_stored(reads: Reads) -> None:
    windows = await reads.windows()
    assert [w["seq"] for w in windows] == list(range(N_WINDOWS))
    assert [w["fingerprint"] for w in windows] == fingerprints(reads.path)
    assert windows[DROPPED_AT]["dropped"] == [{"symbol": "S05", "reason": "constant_series"}]
    assert "S05" not in windows[DROPPED_AT]["symbols"]
    skipped = windows[SKIPPED_AT]
    assert (skipped["skipped_reason"], skipped["score"], skipped["score_reason"]) == (
        SKIPPED,
        None,
        SKIPPED,
    )
    stored = await reads.rows(
        "SELECT w.seq, s.score, s.reason FROM tda_window w JOIN topological_risk_score s"
        " ON s.window_id = w.id WHERE w.analysis_id = :a ORDER BY w.seq",
        a=reads.analysis_id,
    )
    assert [(w["score"], w["score_reason"]) for w in windows] == [
        (r.score, r.reason) for r in stored
    ]


async def test_each_artifact_equals_what_the_job_stored(reads: Reads) -> None:
    window = (await reads.windows())[DROPPED_AT]
    url = f"{reads.base}/windows/{window['id']}"
    stored_distance = await reads.rows(
        "SELECT condensed FROM distance_matrix WHERE window_id = :w", w=window["id"]
    )
    stored_pairs = await reads.rows(
        "SELECT dim, birth, death FROM persistence_diagram WHERE window_id = :w ORDER BY dim, idx",
        w=window["id"],
    )
    stored_betti = await reads.rows(
        "SELECT dim, counts FROM betti_sequence WHERE window_id = :w ORDER BY dim", w=window["id"]
    )
    stored_landscape = await reads.rows(
        "SELECT levels, l1, l2 FROM persistence_landscape WHERE window_id = :w", w=window["id"]
    )

    distance = await reads.ok(f"{url}/distance")
    n = len(window["symbols"])
    assert n == N_ASSETS - 1 and distance["symbols"] == window["symbols"]
    matrix = np.array(distance["distance"])
    assert matrix.shape == (n, n) and np.array_equal(matrix, matrix.T)
    assert np.all(np.diag(matrix) == 0.0)
    assert matrix[np.triu_indices(n, k=1)].tolist() == list(stored_distance[0].condensed)
    assert np.allclose(np.array(distance["correlation"]), 1.0 - matrix**2 / 2.0, atol=0, rtol=0)

    diagram = await reads.ok(f"{url}/diagram")
    assert diagram["h0_essential"] == 1
    assert diagram["h0"] == [[r.birth, r.death] for r in stored_pairs if r.dim == 0]
    assert diagram["h1"] == [[r.birth, r.death] for r in stored_pairs if r.dim == 1]
    assert len(diagram["h0"]) == n - 1

    betti = await reads.ok(f"{url}/betti")
    assert betti["grid"] == GRID.tolist()
    assert [betti["beta0"], betti["beta1"]] == [list(r.counts) for r in stored_betti]

    landscape = await reads.ok(f"{url}/landscape")
    assert landscape["grid"] == GRID.tolist()
    assert landscape["levels"] == [list(level) for level in stored_landscape[0].levels]
    assert (landscape["l1"], landscape["l2"]) == (stored_landscape[0].l1, stored_landscape[0].l2)


async def test_the_complex_is_computed_from_the_stored_distance_matrix(reads: Reads) -> None:
    window = (await reads.windows())[DROPPED_AT]
    url = f"{reads.base}/windows/{window['id']}"
    matrix = np.array((await reads.ok(f"{url}/distance"))["distance"])
    stored_h1 = (await reads.ok(f"{url}/diagram"))["h1"]
    for scale in (0.0, 0.7, 1.0, 1.3, 2.0):
        got = await reads.ok(f"{url}/complex", scale=scale)
        expected = complex_at(matrix, scale)
        assert got["symbols"] == window["symbols"] and got["scale"] == scale
        assert got["edges"] == [list(e) for e in expected.edges]
        assert got["triangles"] == [list(t) for t in expected.triangles]
        assert got["components"] == expected.components
        assert got["loops"] == [
            {"birth": lp.birth, "death": lp.death, "cycle": list(lp.cycle)} for lp in expected.loops
        ]
        # the loops are the stored diagram's H1 pairs alive at the scale, exactly
        alive = sorted(p for p in stored_h1 if p[0] <= scale < p[1])
        assert sorted([lp["birth"], lp["death"]] for lp in got["loops"]) == alive
    assert (await reads.ok(f"{url}/complex", scale=2.0))["components"] == 1
    # the page starts the slider at a stored birth: its loop is alive there and its edge drawn
    for birth, death in stored_h1:
        at_birth = await reads.ok(f"{url}/complex", scale=birth)
        [loop] = [lp for lp in at_birth["loops"] if [lp["birth"], lp["death"]] == [birth, death]]
        assert sorted(loop["cycle"][:2]) in at_birth["edges"]


async def test_a_scale_outside_0_to_2_or_missing_is_422(reads: Reads) -> None:
    window = (await reads.windows())[DROPPED_AT]["id"]
    url = f"{reads.base}/windows/{window}/complex"
    for params in ({"scale": -0.1}, {"scale": 2.5}, {"scale": "x"}, {}):
        response = await reads.get(url, **params)
        assert response.status_code == 422, params


async def test_the_signal_at_2_is_the_stored_scores_and_transitions(reads: Reads) -> None:
    # every correlation distance is at most 2, so cutting there changes nothing (ADR 07 D11)
    signal = await reads.ok(f"{reads.base}/signal", scale=2.0)
    stored = {s["window_id"]: s for s in await reads.ok(f"{reads.base}/scores")}
    flags = {t["window_id"]: t for t in await reads.ok(f"{reads.base}/transitions")}
    assert [w["window_id"] for w in signal["windows"]] == [w["id"] for w in await reads.windows()]
    assert signal["scale"] == 2.0 and signal["exploratory"] is False
    for w in signal["windows"]:
        score = stored[w["window_id"]]
        if score["score"] is None:
            assert w["complexity"] is None and w["complexity_reason"] == score["reason"]
        else:
            assert w["complexity"] == pytest.approx(score["score"])
        flag = flags.get(w["window_id"])
        if flag is None:
            assert w["landscape_distance"] is None and w["flagged"] is False
        else:
            assert w["landscape_distance"] == pytest.approx(flag["landscape_distance"])
            assert w["flagged"] == flag["flagged"]
            assert (w["threshold"] is None) == (flag["threshold"] is None)


async def test_the_signal_defaults_to_the_median_birth_of_the_most_persistent_loops(
    reads: Reads,
) -> None:
    windows = await reads.windows()
    diagrams = [
        None
        if w["skipped_reason"]
        else np.asarray(
            (await reads.ok(f"{reads.base}/windows/{w['id']}/diagram"))["h1"], dtype=np.float64
        ).reshape(-1, 2)
        for w in windows
    ]
    signal = await reads.ok(f"{reads.base}/signal")
    assert signal["default_scale"] == pytest.approx(default_scale(diagrams))
    assert signal["scale"] == signal["default_scale"] and signal["exploratory"] is False
    # the H1 structure behind the signal: the loops of each diagram cut at the scale
    for row, h1 in zip(signal["windows"], diagrams, strict=True):
        if h1 is None:
            assert row["loops"] is None and row["persistence"] is None
        else:
            kept = cut(h1, signal["scale"])
            assert row["loops"] == kept.shape[0]
            assert row["persistence"] == pytest.approx(float(np.sum(kept[:, 1] - kept[:, 0])))
    skipped = signal["windows"][SKIPPED_AT]
    assert skipped["l1"] is None and skipped["shift_reason"] == SKIPPED
    assert signal["windows"][SKIPPED_AT + 1]["shift_reason"] == "the window before was skipped"
    elsewhere = 1.0 if abs(signal["default_scale"] - 1.0) > 1e-6 else 1.1
    assert (await reads.ok(f"{reads.base}/signal", scale=elsewhere))["exploratory"] is True


async def test_the_landscape_at_a_scale_is_the_stored_diagram_cut_there(reads: Reads) -> None:
    window = (await reads.windows())[DROPPED_AT]
    url = f"{reads.base}/windows/{window['id']}"
    h1 = np.asarray((await reads.ok(f"{url}/diagram"))["h1"], dtype=np.float64).reshape(-1, 2)
    stored = await reads.ok(f"{url}/landscape")
    assert await reads.ok(f"{url}/landscape", scale=2.0) == pytest.approx(stored)
    for scale in (0.0, 0.9, 1.2):
        got = await reads.ok(f"{url}/landscape", scale=scale)
        levels = landscapes(cut(h1, scale), GRID)
        assert np.allclose(got["levels"], levels)
        assert (got["l1"], got["l2"]) == pytest.approx(norms(levels, GRID))


async def test_a_signal_or_landscape_scale_outside_0_to_2_is_422(reads: Reads) -> None:
    window = (await reads.windows())[DROPPED_AT]["id"]
    for url in (f"{reads.base}/signal", f"{reads.base}/windows/{window}/landscape"):
        for scale in (-0.1, 2.5):
            assert (await reads.get(url, scale=scale)).status_code == 422, (url, scale)
    assert (await reads.get(f"{API}/tda/analyses/{uuid.uuid4()}/signal")).status_code == 404


async def test_scores_and_transitions_are_in_time_order(reads: Reads) -> None:
    scores = await reads.ok(f"{reads.base}/scores")
    windows = await reads.windows()
    assert [s["window_id"] for s in scores] == [w["id"] for w in windows]
    assert [s["window_end"] for s in scores] == sorted(s["window_end"] for s in scores)
    assert all(
        (s["score"] is None) != (s["reason"] is None) for s in scores
    )  # a score or a reason, never both

    transitions = await reads.ok(f"{reads.base}/transitions")
    stored = await reads.rows(
        "SELECT t.window_id, w.end_date, t.landscape_distance, t.threshold, t.flagged"
        " FROM regime_transition t JOIN tda_window w ON w.id = t.window_id"
        " WHERE w.analysis_id = :a ORDER BY w.end_date",
        a=reads.analysis_id,
    )
    assert transitions == [
        {
            "window_id": str(r.window_id),
            "window_end": r.end_date.isoformat(),
            "landscape_distance": r.landscape_distance,
            "threshold": r.threshold,
            "flagged": r.flagged,
        }
        for r in stored
    ]
    # every window but the first, the skipped one and the one after it
    assert len(transitions) == N_WINDOWS - 3


async def test_unknown_analyses_and_windows_are_404(reads: Reads) -> None:
    unknown = uuid.uuid4()
    window = (await reads.windows())[0]["id"]
    other = await analysed(reads.database, reads.settings, reads.path)
    no_scale: dict[str, float] = {}
    urls = [
        (f"{API}/tda/analyses/{unknown}", no_scale),
        (f"{API}/tda/analyses/{unknown}/windows", no_scale),
        (f"{API}/tda/analyses/{unknown}/scores", no_scale),
        (f"{API}/tda/analyses/{unknown}/transitions", no_scale),
        (f"{reads.base}/windows/{unknown}/distance", no_scale),
        (f"{reads.base}/windows/{unknown}/complex", {"scale": 1.0}),
        # a real window, asked for under another analysis
        (f"{API}/tda/analyses/{other}/windows/{window}/diagram", no_scale),
    ]
    for url, params in urls:
        response = await reads.get(url, **params)
        assert response.status_code == 404, url
        assert response.json()["type"] == "urn:quantsim:problem:not-found"


async def test_an_artifact_of_a_skipped_window_is_409(reads: Reads) -> None:
    skipped = (await reads.windows())[SKIPPED_AT]["id"]
    for artifact in ("distance", "diagram", "betti", "landscape", "complex"):
        params = {"scale": 1.0} if artifact == "complex" else {}
        response = await reads.get(f"{reads.base}/windows/{skipped}/{artifact}", **params)
        assert response.status_code == 409, artifact
        problem = response.json()
        assert problem["type"] == "urn:quantsim:problem:analysis-not-ready"
        assert SKIPPED in problem["detail"]


async def test_paging_walks_every_window_exactly_once(reads: Reads) -> None:
    seen: list[int] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, Any] = {"limit": 7} | ({"cursor": cursor} if cursor else {})
        page = await reads.ok(f"{reads.base}/windows", **params)
        seen += [w["seq"] for w in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == list(range(N_WINDOWS))
    assert pages == -(-N_WINDOWS // 7)


async def test_paging_walks_every_analysis_newest_first(reads: Reads) -> None:
    owner = uuid.uuid4()
    mine = [
        (await queued_analysis(reads.database, reads.settings, owner_id=owner))[0] for _ in range(5)
    ]
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        page = await reads.ok(f"{API}/tda/analyses", **params)
        seen += [a["id"] for a in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(set(seen))  # no analysis twice
    in_order = [i for i in seen if uuid.UUID(i) in mine]
    assert in_order == [str(i) for i in reversed(mine)]  # newest first
    created = await reads.rows("SELECT count(*) AS n FROM tda_analysis")
    assert len(seen) == created[0].n


async def test_a_bad_cursor_and_a_page_too_large_are_422(reads: Reads) -> None:
    for url, params in (
        (f"{reads.base}/windows", {"cursor": "not-a-cursor"}),
        (f"{API}/tda/analyses", {"cursor": "not-a-cursor"}),
        (f"{reads.base}/windows", {"limit": 1001}),
        (f"{API}/tda/analyses", {"limit": 201}),
    ):
        response = await reads.get(url, **params)
        assert response.status_code == 422, (url, params)


async def test_reads_show_an_analysis_whose_job_k1_failed_as_failed(reads: Reads) -> None:
    analysis_id, job_id = await queued_analysis(reads.database, reads.settings)
    async with reads.database.transaction() as session:
        await session.execute(
            update(tda_analysis).where(tda_analysis.c.id == analysis_id).values(status="running")
        )
        await session.execute(
            update(job).where(job.c.id == job_id).values(status="failed", error="worker died")
        )

    found = await reads.ok(f"{API}/tda/analyses/{analysis_id}")
    assert (found["status"], found["failure_reason"]) == ("failed", "worker died")
    listed = await reads.ok(f"{API}/tda/analyses", limit=200)
    assert next(a for a in listed["items"] if a["id"] == str(analysis_id))["status"] == "failed"
