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

```mermaid
---
title: risk_db
---
erDiagram
    tda_analysis ||--o{ tda_window : "analysis_id"
    tda_analysis ||--o{ topological_risk_score : "analysis_id"
    tda_window ||--o{ betti_sequence : "window_id"
    tda_window ||--o{ distance_matrix : "window_id"
    tda_window ||--o{ persistence_diagram : "window_id"
    tda_window ||--o{ persistence_landscape : "window_id"
    tda_window ||--o{ regime_transition : "previous_window_id"
    tda_window ||--o{ regime_transition : "window_id"
    tda_window ||--o{ topological_risk_score : "window_id"
    betti_sequence {
        uuid window_id PK, FK
        int dim PK
        array counts
    }
    distance_matrix {
        uuid window_id PK, FK
        array condensed
    }
    job {
        uuid id PK
        text kind
        text idempotency_key UK
        jsonb payload
        text status
        float8 progress
        int attempts
        int max_attempts
        text lease_owner "optional"
        timestamptz lease_expires_at "optional"
        jsonb result "optional"
        text error "optional"
        timestamptz created_at
        timestamptz started_at "optional"
        timestamptz finished_at "optional"
        timestamptz updated_at
    }
    outbox {
        bigint id PK
        uuid event_id UK
        text topic
        text message_key
        text event_type
        jsonb payload
        timestamptz created_at
        timestamptz published_at "optional"
        int attempts
        text last_error "optional"
    }
    persistence_diagram {
        uuid window_id PK, FK
        int dim PK
        int idx PK
        float8 birth
        float8 death
    }
    persistence_landscape {
        uuid window_id PK, FK
        array levels
        float8 l1
        float8 l2
    }
    processed_events {
        text consumer_group PK
        uuid event_id PK
        text event_type
        timestamptz processed_at
    }
    regime_transition {
        uuid window_id PK, FK
        uuid previous_window_id FK
        float8 landscape_distance
        float8 threshold "optional"
        bool flagged
    }
    tda_analysis {
        uuid id PK
        uuid owner_id
        text status
        text failure_reason "optional"
        array instrument_ids
        array symbols "optional"
        date start_date
        date end_date
        int window_length
        int step
        int grid_points
        float8 grid_max
        text qs_quant_version
        text tda_code_version
        text idempotency_key
        uuid job_id "optional"
        int windows_total "optional"
        int windows_done
        timestamptz created_at
        timestamptz finished_at "optional"
    }
    tda_window {
        uuid id PK
        uuid analysis_id FK
        int seq
        date start_date
        date end_date
        int n_obs
        text source_fingerprint
        array symbols
        jsonb dropped
        text skipped_reason "optional"
    }
    topological_risk_score {
        uuid window_id PK, FK
        date window_end PK
        uuid analysis_id FK
        float8 score "optional"
        text reason "optional"
    }
```
