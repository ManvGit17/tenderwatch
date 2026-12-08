# ADR 0004 — Relational model and idempotent ingest

- Status: accepted
- Date: 2026-12-06

## Decision

- **Model:** one row per OCDS process (`processes`, keyed by `ocid`) with child tables for tender, lots, tenderers (bid participation), bids, awards, contracts and complaints, all keyed by the publisher's own ids. Suppliers are keyed by (scheme, identifier): tax ID (`PY-RUC`) when present, otherwise the party id. References to a `PY-RUC-…` party id that is missing from `parties[]` resolve to the tax ID, so one firm is one row.
- **Idempotence:** each process stores a sha256 of its canonical JSON plus the normaliser version. Equal hash → nothing is written. Changed hash → upsert buyers/suppliers and the process, then delete and re-insert all its children in one transaction. Bumping `NORMALISER_VERSION` reprocesses everything.
- **Memory:** releases are normalised one at a time as they stream; only compact bundles are batched (raw releases reach ~17 MB of JSON). Peak RSS fell from 1.46 GB to ~0.21 GB at batch size 500.
- **Jobs:** API and CLI share one loader and record jobs in `ingest_jobs` with a heartbeat; jobs without a heartbeat for 5 minutes are marked failed ("interrupted").
- **Names:** natural-person names are stored (public record; needed for entity resolution) but never returned by the API.

## Consequences

`make reconcile` recounts the source independently of the normaliser; all 13 counts match for DNCP 2024 (`docs/ingest-reconciliation.md`). Re-ingesting changes no rows.
