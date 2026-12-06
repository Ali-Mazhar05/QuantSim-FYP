"""The shard pool is sized from the CPUs the process may really use and leaves the API a core
(B-NFR-14, DL-047): cgroup quota, affinity mask and host count, the smallest; never below one."""

import os
from pathlib import Path

import pytest

from qs_simulation import resources
from qs_simulation.composition import build_handlers
from qs_simulation.resources import available_cpus, cgroup_cpu_limit, shard_workers
from qs_simulation.settings import SimulationSettings


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_a_cgroup_v2_quota_is_read_in_cores(tmp_path: Path) -> None:
    write(tmp_path / "cpu.max", "250000 100000\n")
    assert cgroup_cpu_limit(tmp_path) == 2.5


def test_a_cgroup_v2_without_a_quota_is_no_limit(tmp_path: Path) -> None:
    write(tmp_path / "cpu.max", "max 100000\n")
    assert cgroup_cpu_limit(tmp_path) is None


def test_a_cgroup_v1_quota_is_read_and_minus_one_is_no_limit(tmp_path: Path) -> None:
    write(tmp_path / "cpu" / "cpu.cfs_quota_us", "300000\n")
    write(tmp_path / "cpu" / "cpu.cfs_period_us", "100000\n")
    assert cgroup_cpu_limit(tmp_path) == 3.0
    write(tmp_path / "cpu" / "cpu.cfs_quota_us", "-1\n")
    assert cgroup_cpu_limit(tmp_path) is None


def test_no_cgroup_or_an_unreadable_one_is_no_limit(tmp_path: Path) -> None:
    assert cgroup_cpu_limit(tmp_path) is None
    write(tmp_path / "cpu.max", "garbage\n")
    assert cgroup_cpu_limit(tmp_path) is None


def test_the_quota_caps_the_cpus_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    if hasattr(os, "sched_getaffinity"):
        monkeypatch.setattr(os, "sched_getaffinity", lambda _: set(range(16)))
    write(tmp_path / "cpu.max", "250000 100000\n")  # cpus: 2.5 in compose
    assert available_cpus(tmp_path) == 2  # whole cores only
    write(tmp_path / "cpu.max", "50000 100000\n")  # half a core
    assert available_cpus(tmp_path) == 1


def test_the_affinity_mask_caps_the_cpus_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    monkeypatch.setattr(os, "sched_getaffinity", lambda _: {0, 1, 2}, raising=False)
    assert available_cpus(tmp_path) == 3


def test_the_pool_leaves_the_reserved_cores_and_never_has_fewer_than_one() -> None:
    assert shard_workers(0, cpus=8) == 7
    assert shard_workers(0, cpus=8, reserved=2) == 6
    assert shard_workers(0, cpus=8, reserved=0) == 8
    assert shard_workers(0, cpus=1) == 1
    assert shard_workers(0, cpus=2, reserved=4) == 1
    assert shard_workers(5, cpus=2) == 5  # an explicit setting wins


def test_with_no_explicit_size_the_pool_follows_the_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(resources, "available_cpus", lambda: 4)
    assert shard_workers(0) == 3


def test_the_worker_builds_its_handlers_with_the_reserved_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[int, int]] = []

    def spy(configured: int, cpus: int | None = None, reserved: int = 1) -> int:
        seen.append((configured, reserved))
        return 1

    monkeypatch.setattr("qs_simulation.composition.shard_workers", spy)
    settings = SimulationSettings.model_construct(
        shard_workers=0, api_reserved_cores=2, job_max_attempts=3
    )
    deps = type("Deps", (), {"risk": object(), "price_source": None, "calibrator": None})()
    build_handlers(settings, database=object(), deps=deps)  # type: ignore[arg-type]
    assert seen == [(0, 2)]


def test_the_reserved_core_is_a_setting_with_a_default_of_one() -> None:
    field = SimulationSettings.model_fields["api_reserved_cores"]
    assert field.default == 1


COMPOSE = Path(__file__).resolve().parents[3] / "deploy" / "compose" / "docker-compose.yml"


def service_block(name: str) -> str:
    """The lines of one compose service, up to the next service at the same indent."""
    lines = COMPOSE.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"  {name}:")
    end = next(
        (
            i
            for i in range(start + 1, len(lines))
            if lines[i].startswith("  ") and not lines[i].startswith("   ") and lines[i].strip()
        ),
        len(lines),
    )
    return "\n".join(lines[start:end])


@pytest.mark.parametrize(
    ("service", "reserved"), [("simulation", '"0.5"'), ("simulation-worker", '"1"')]
)
def test_compose_caps_cpu_and_memory_and_reserves_cpu(service: str, reserved: str) -> None:
    block = service_block(service)
    limits = block.split("limits:", 1)[1].split("reservations:", 1)
    assert "memory:" in limits[0] and "cpus:" in limits[0], block
    assert f"cpus: {reserved}" in limits[1], block


def test_compose_runs_numpy_single_threaded() -> None:
    assert 'OMP_NUM_THREADS: "1"' in service_block("simulation")  # shared by the worker's anchor
    assert "environment: *simulation-env" in service_block("simulation-worker")
