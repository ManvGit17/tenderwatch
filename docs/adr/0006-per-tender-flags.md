# ADR 0006 — Per-tender flags: tri-state results, sourced or calibrated thresholds

- Status: accepted
- Date: 2026-12-06

## Context

This ADR implements the per-tender red flags from `docs/redflags.md`. Measuring the DNCP 2024 data first changed several definitions:

- **The procedures of two laws are mixed.** Some calls use Ley 2051/2003 procedures (Concurso de Ofertas, Contratación Directa) and some use Ley 7021/2022 procedures (Menor cuantía). Their ceilings are set in jornales mínimos at the date of the call. The data's 99th-percentile estimates match those ceilings: 206M, 536M and 1.03B PYG.
- **Some fields are unreliable.** 337 public tenders have a `tenderPeriod` that starts exactly 1 day before it ends. Per-award ratios mislead on multi-lot processes.
- **Publication dates go back to 2010**, but jornal values are sourced only from July 2023.
- **Grouping by buyer and category is too coarse for split purchases.** It fired on 60% of tenders.

## Decision

- **Tri-state results.** Every flag returns `fired`, `clear` or `na`, with the measured value, the threshold and an evidence string. `na` (missing data or not applicable) is never counted as clear. Scoring must treat it as unknown.
- **Thresholds are either legal or calibrated, and the docs say which.**
  - **Legal thresholds** carry citations in `tenderwatch/flags/legal.py`. Where no source covers a date, the flag is `na` rather than guessed.
  - **Calibrated thresholds** come from the data. They are recorded in `docs/flags-run.md` on every run. Examples: T02 uses the 5th percentile per procedure, and T07 uses 110%, about the 95th percentile.
- **Measures follow the data, not the field names.**
  - The submission window runs from publication to deadline.
  - Awards are summed per process before comparing with the estimate.
  - Split purchases need similar titles (token_sort_ratio ≥ 80), not just the same category. This took T05 from 60% to 2.3%.
- **T03 excludes Contratación Directa,** because it is a competitive procedure under Ley 2051 Art. 34.
- **The legal 20/40-day minimum is noted in the evidence, not flagged.** The data does not record whether a call falls under Ley 2051 or Ley 7021, and Ley 7021's periods are not sourced yet.
- **T09 counts wins per resolved entity** (ADR 0005), so a merged supplier is not counted twice.
- **Leakage.** Complaints and cancellations are never inputs (ADR 0003). T10 is deferred for the same reason.
- **Determinism.** `make flags` rebuilds `tender_flags` in one transaction. Reruns give an identical fingerprint.
- **An independent spot-check** recomputes five flags from the raw JSON without using the engine's fact loader: `make flags-spotcheck`.

## Consequences

- **Scoring inputs.** Flags have very different base rates: T06 fires on about 20% of evaluable tenders, T09 on about 0.5%. Scoring must weight or calibrate them rather than count them.
- **T04 may be too narrow.** Its window is [95%, 100%) of the ceiling, but the 90% bin is also elevated for Menor cuantía. Widening it is left to calibration against labels.
- **Staleness after re-ingest.** `tender_flags` rows survive a re-ingest of their process (the process row is updated, not deleted). Rerun `make resolve && make flags` after any ingest. The n8n workflows chain these steps.
