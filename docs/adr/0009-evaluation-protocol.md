# ADR 0009 — Evaluation protocol: pre-registered primary metric, one recorded unseal

- Status: accepted
- Date: 2026-12-07
- Written **before** any holdout label was read, at source-tree `133d9f25f4df80d4`. The sha256 of this file is recorded in every unseal-log entry, so a later edit is visible. Results: `eval/reports/report.md` (`make eval`).

## Context

Scoring split entities into dev (40%) and a sealed holdout (60%) before reading any label, and fitted only a calibration map on dev (ADR 0008). On dev, the weighted-rule score showed no lift. The evaluation must produce the headline number on the holdout without choosing, after the fact, whichever metric looks best.

## Decision

1. **Primary metric, fixed here:** supplier level (resolved entities with `basis = wins`), holdout split, weighted-rule score (`entity_scores.rule_score`), primary label as in ADR 0003 §1.
   - **Lift at the top 10%:** the share of positives ranked in the top 10%, divided by 0.10.
   - **PR-AUC difference** against the single-bidder-only baseline (the share of an entity's won tenders where T01 fired, rolled up with the same shrinkage).
   - Both with 95% cluster-bootstrap intervals (1,000 draws, seed 20261210).
2. **Secondary, reported in full but not headlined:** tender level (label: a winner debarred after the award, ADR 0003 §1); the anomaly score; the equal-weight and tier-only baselines; k = 1%, 5% and 10%; ROC-AUC.
3. **Ties count fractionally.** At a cutoff that splits a block of tied scores, each tied unit counts as included with probability (slots left ÷ block size). This is the expected value of a random tie-break.
4. **Unseal log.** Every holdout read appends the time, source-tree hash, weights hash and score-table fingerprints to `eval/reports/unseal-log.json`. The report quotes the first entry. If the scores or weights differ from it, the report says in bold that the holdout is no longer clean for them.
5. **No tuning after unsealing.** Weights, tiers, flags, roll-up and the anomaly model stay as in ADR 0008. Anything tried after the first unseal is labelled post-hoc.
6. **Sensitivity runs, reported beside the primary result:**
   - prior sanctions (ADR 0003 §4): drop entities with a non-revoked debarment or warning that started before 2024-01-01;
   - reinstated suppliers (ADR 0003 §5): drop positives that rest only on a debarment with status "Habilitación del proveedor";
   - T04 widened to [90%, 100%) of the ceiling (ADR 0006), weights recomputed by the same rule;
   - dev and holdout combined;
   - secondary labels: warnings starting ≥ 2024 (supplier), complaints and cancellations (tender, all tenders).
7. **The headline sentence is generated from the numbers.** It uses the PLAN template only if the lift interval lies above 1; otherwise it says the score did not rank later-debarred suppliers above chance.

## Consequences

- A null result is reported as the headline if that is what the holdout shows.
- With roughly 60 holdout positives, intervals will be wide; the report states the count next to every number.
- Re-running `make eval` is allowed (it is deterministic). Changing a score after the first unseal is visible in the report.
