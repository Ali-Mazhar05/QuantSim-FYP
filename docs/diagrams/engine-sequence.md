# Engine sequence: from submit to projections

One backtest run in the trading service, drawn from the code on `develop` at `2913c4b` and
checked against `4ad53db` (after A20) on 6 Dec 2026. A quant
submits a run; a worker claims the job and runs the engine over the portfolio's market
environment one session at a time. Each session's events, projections, state and outbox rows
commit in one transaction. The relay then publishes the events.

Sources:

- `services/trading/src/qs_trading/api_runs.py` and `api_store.py`: the submit.
- `services/trading/src/qs_trading/jobs.py`: the `engine.run` handler and failures.
- `services/trading/src/qs_trading/engine/runner.py`: activation, ticks, resume and the loop.
- `services/trading/src/qs_trading/engine/core.py`: the pure session step.
- `services/trading/src/qs_trading/engine/store.py`: one transaction per session.
- `services/trading/src/qs_trading/pacing.py` and `adapters/http_session_clock.py`: the wait
  for a replay session's clock in a paced run (A20).
- `libs/qs_template/src/qs_template/jobs.py`: claim, heartbeat, complete and fail.
- `libs/qs_template/src/qs_template/messaging.py`: the outbox relay.

```mermaid
sequenceDiagram
    autonumber
    actor Q as Quant (Trading pages)
    participant API as Trading API (serve)
    participant DB as trading_db
    participant W as Worker (K1) and engine.run handler
    participant R as Engine runner and core
    participant ENV as MarketEnvironment port<br/>(market replay or simulation path, over K3)
    participant CLK as Replay session clock<br/>(HttpSessionClock, paced runs only)
    participant RL as Outbox relay
    participant K as Kafka

    Q->>API: POST /api/trading/portfolios/{id}/runs (Idempotency-Key)
    API->>DB: lock the portfolio row (SELECT ... FOR UPDATE)
    alt unknown portfolio
        API-->>Q: 404
    else a paced run on a portfolio that is not on a replay
        API-->>Q: 409 not-a-replay
    else the key was used before (with no Idempotency-Key the key is<br/>engine.run:{portfolio_id}, so a repeat returns the portfolio's old job, even a finished one)
        API-->>Q: 202 with the existing job id
    else another run of the portfolio is queued or running
        API-->>Q: 409 run-in-progress naming its job id
    else
        API->>DB: insert job engine.run (status queued), commit
        API-->>Q: 202 with the job id and Location
    end

    W->>DB: claim the oldest claimable job (FOR UPDATE SKIP LOCKED):<br/>status running, attempts + 1, lease set
    W->>DB: load the run spec (portfolio, strategy, costs, environment)
    W->>R: run_portfolio(spec, environment, store)
    R->>ENV: activate()
    ENV-->>R: source fingerprint (frozen)
    R->>DB: bind the fingerprint to the portfolio<br/>(bound earlier to a different one: FingerprintChanged)
    loop every page of ticks
        R->>ENV: ticks(after_seq, limit)
        ENV-->>R: page (must carry the frozen fingerprint)
    end
    R->>DB: read the committed head (last_seq, last_hash)
    Note over R: replay sessions up to last_seq in memory, writing nothing,<br/>the recomputed hash must equal last_hash (resume, A-FR-13)

    loop each remaining session
        opt a paced run (submitted with replay_session_id, A20)
            R->>CLK: GET /api/market/replay-sessions/{id} (K3): read once, no wait if the clock<br/>already stands at this session or later, else polled every 1 s
            R->>W: progress while waiting (every 10 s)
            Note over R,CLK: a clock on another environment, or one that does not move<br/>for an hour, stops the run (permanent error)
        end
        R->>ENV: fingerprint()
        Note over R,ENV: a changed fingerprint stops the run (FingerprintChanged)
        Note over R: pure step: RUN_STARTED (first session), TICK, fills of open orders<br/>(ORDER_FILLED, ORDER_EXPIRED, or ORDER_REJECTED at fill time),<br/>strategy on history up to t, ORDER_PLACED or ORDER_REJECTED,<br/>VALUED, RUN_COMPLETED (last session)
        R->>DB: BEGIN
        R->>DB: lock portfolio_state_current (FOR UPDATE), check the chain head<br/>(another writer gives ChainConflict)
        R->>DB: insert trade_event rows (seq, prev_hash, hash)
        R->>DB: fold into orders, fills, holding_history, portfolio_value
        R->>DB: update portfolio_state_current
        opt last session of a job's run
            R->>DB: insert portfolio_metrics (K6)
        end
        R->>DB: insert outbox rows: fill.executed, portfolio.updated, run.completed
        R->>DB: COMMIT
        R->>W: progress (sessions done / total)
        W->>DB: heartbeat: extend the lease, record progress
    end
    R-->>W: final seq, hash and value

    alt the run finished
        W->>DB: complete: status succeeded, result (lease holder only)
    else a permanent error (spec, data, fingerprint, feed refusal)
        W->>DB: fail(retry=False): status failed
    else any other error
        W->>DB: fail: queued again while attempts remain, else failed
    end

    loop the relay
        RL->>DB: claim unpublished outbox rows (FOR UPDATE SKIP LOCKED)
        RL->>K: publish on quantsim.trading.portfolio, keyed by portfolio id
        RL->>DB: set published_at
    end

    Q->>API: GET /api/trading/portfolios/{id}/runs/{job_id} (polling)
    API->>DB: read the job
    API-->>Q: status and progress
```

## Notes

- **Heartbeats.** The worker also renews the lease every third of the lease period while the
  handler runs. If the lease is lost, the handler is cancelled and its outcome dropped
  (`docs/diagrams/job-states.md`).
- **The relay.** On DEV it runs inside the API process (embedded mode). Elsewhere it runs in its
  own container.
- **Event ids.** An outbox event's id is derived from (portfolio id, seq, event type), so a
  redelivery cannot create a second event.
- **Rebuild.** `rebuild` folds the whole log with the same `fold` the store uses, so live and
  rebuilt projections cannot drift apart (A-FR-11).
- **Pacing.** A paced run waits before a session, never inside one, so a session's transaction is
  unchanged and the paced log hashes equal the unpaced ones (A20, I2-49).
- **Ensembles.** An `engine.ensemble` job (A20, I2-48) runs the same pure engine over paths 0 to
  K-1 of a simulation run in memory. It writes no `trade_event` rows and no outbox events; each
  path's outcome goes to `ensemble_path` in its own transaction, then the summary to `ensemble`.
- **Tracing.** Where `QS_OTEL_ENDPOINT` is set, the submit's server span, the worker's job span
  and each K3 call above share one trace (A20, I2-68).
