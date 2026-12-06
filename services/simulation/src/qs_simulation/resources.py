"""How many shard processes a worker may start (B-NFR-14, DL-047).

The pool is sized from the CPUs this process may really use, which in a container is less than
``os.cpu_count()`` (the host's): the smallest of the host's count, the scheduler affinity mask and
the cgroup CPU quota (``cpus:`` in compose). One core (``api_reserved_cores``) is left for the API
and the job loop, and the pool never has fewer than one process.
"""

import math
import os
from pathlib import Path

CGROUP_ROOT = Path("/sys/fs/cgroup")


def cgroup_cpu_limit(root: Path = CGROUP_ROOT) -> float | None:
    """The CPU quota of this cgroup in cores (``cpu.max`` in v2, ``cfs_quota_us`` in v1), or None
    when there is none or it cannot be read."""
    try:
        v2 = root / "cpu.max"
        if v2.is_file():
            quota, _, period = v2.read_text().strip().partition(" ")
            if quota == "max":
                return None
            return int(quota) / int(period or "100000")
        v1 = root / "cpu" / "cpu.cfs_quota_us"
        if v1.is_file():
            quota_us = int(v1.read_text().strip())
            period_us = int((root / "cpu" / "cpu.cfs_period_us").read_text().strip())
            return None if quota_us <= 0 or period_us <= 0 else quota_us / period_us
    except (OSError, ValueError):
        return None
    return None


def available_cpus(root: Path = CGROUP_ROOT) -> int:
    """Whole CPUs this process may use: host count, affinity mask, cgroup quota; at least 1."""
    counts = [os.cpu_count() or 1]
    if hasattr(os, "sched_getaffinity"):
        counts.append(len(os.sched_getaffinity(0)))
    quota = cgroup_cpu_limit(root)
    if quota is not None:
        counts.append(math.floor(quota))
    return max(1, min(counts))


def shard_workers(configured: int, cpus: int | None = None, reserved: int = 1) -> int:
    """Processes that generate shards: the configured number, or the available CPUs less the cores
    reserved for the API (B-NFR-14); never fewer than one."""
    if configured:
        return configured
    usable = available_cpus() if cpus is None else cpus
    return max(1, usable - reserved)
