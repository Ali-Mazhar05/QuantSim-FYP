# Job states (K1)

The states of a background job in the platform kit's queue, drawn from
`libs/qs_template/src/qs_template/jobs.py` on `develop` at `2913c4b`, checked against `4ad53db`
on 6 Dec 2026.

Every long-running piece of work is a row in its service's `job` table:

- an engine run (`engine.run`) and an ensemble backtest (`engine.ensemble`);
- a calibration (`calibrate`);
- a Monte Carlo run (`monte_carlo`) and a stressed run (`stress_run`);
- a TDA analysis (`tda.analysis`).

The database allows four statuses (CHECK `job_status`): `queued`, `running`, `succeeded` and
`failed`. Its CHECK `job_attempts` requires `attempts >= 0` and `max_attempts >= 1`.

```mermaid
stateDiagram-v2
    [*] --> queued : submit with a new idempotency key
    note left of queued
        The same key again returns the existing job
        and creates no new row.
        The same key for another kind is refused.
    end note

    queued --> running : claim, if attempts below max_attempts<br/>(FOR UPDATE SKIP LOCKED, attempts + 1, lease set)
    running --> running : heartbeat by the lease holder<br/>(lease extended, progress recorded)
    running --> running : lease expired, claimed again by another worker<br/>if attempts below max_attempts (attempts + 1)
    running --> succeeded : complete by the lease holder
    running --> queued : fail with retry, attempts below max_attempts
    running --> failed : fail with retry, attempts at max_attempts
    running --> failed : fail without retry (a permanent error)
    running --> failed : lease expired on the last allowed attempt<br/>(marked at the next claim)
    succeeded --> [*]
    failed --> [*]
```

## Rules behind the arrows

- **Single claim.** A claim takes the oldest job that is `queued`, or `running` with an expired
  lease, while `attempts < max_attempts`. `FOR UPDATE SKIP LOCKED` means two workers never take
  the same job and never wait for each other.
- **Lease and reclaim.** A claim sets `lease_owner` and `lease_expires_at`. While its handler runs,
  the worker renews the lease every third of the lease period. When a worker dies its lease runs
  out, and the next claim takes the job again. Before claiming, the claim marks failed any job
  whose lease ran out on its last allowed attempt, with the error "the lease expired on the last
  allowed attempt".
- **Fencing.** `heartbeat`, `complete` and `fail` only change a job that is `running` under the
  caller's lease. A worker that lost the lease gets `False` or `None` back, and its handler is
  cancelled. Its outcome is dropped, so it cannot overwrite the new owner's work.
- **Failure.** When a handler raises, the worker calls `fail` with retry. The job goes back to
  `queued` while attempts remain, otherwise to `failed`, and `finished_at` is set. The defaults
  are a 60 s lease and 3 attempts. Each service sets its own through its settings.

## How each service ends a job that cannot succeed

| Service | Permanent failure | Transient failure |
|---|---|---|
| Trading (`engine.run`, `engine.ensemble`) | The handler calls `fail(retry=False)` itself, so the job is `failed` at once. Examples: no portfolio, a refused spec, a changed fingerprint, a feed that refuses the environment | Raised: retried up to `max_attempts` (a feed that is down, a timeout, a chain conflict) |
| Simulation (`calibrate`, `monte_carlo`, `stress_run`) | The handler returns the refusal (code and reason) as the job's result, so the K1 job ends `succeeded`; a Monte Carlo or stressed run is also marked `failed` on its own row. Examples: an instrument the market does not have, a refused configuration, a fit that is not available | Raised: retried. A calibration whose job K1 failed reads as failed; a Monte Carlo or stressed run is first marked failed on the last attempt |
| Risk (`tda.analysis`) | The handler marks the **analysis** `failed` with the market's reason and returns, so the K1 job ends `succeeded` (ADR 07 D10) | Raised: retried. On the last attempt the analysis is first marked failed with the reason. A read of an analysis whose job K1 failed reports it failed |
