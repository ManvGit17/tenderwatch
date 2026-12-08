# ADR 0008 — Scoring: label-free scores, tiered weights, `na` as unknown, sealed holdout

- Status: accepted
- Date: 2026-12-07
- Numbers: [score-run.md](../score-run.md), [calibration.md](../calibration.md), [score-spotcheck.md](../score-spotcheck.md) (all generated; provenance stamped in each)

## Context

Scoring turns T01–T09 and G01–G05 into two scores per tender and per supplier entity: a transparent weighted-rule score and an unsupervised anomaly score. Four problems had to be settled:

- Flags have very different base rates (single bidder fires on 34.7% of evaluable tenders, repeat winner on 0.5%).
- `na` means unknown (ADR 0006), not clear.
- Calibration needs labels, but labels are evaluation-only (ADR 0003) and the evaluation must use data that calibration never saw.
- No published source I could find gives per-flag weights. The Composite Corruption Risk Index appears as a simple average of normalised flags in the IMF working paper; its earliest version weighted flags by predictive strength, which needs labels.

## Decision

1. **Scoring is label-free by structure.** `tenderwatch/score/` reads only flag, graph, entity and tender tables. It never imports `eval/`, and a test scans for label sources and forbidden feature names. Only `eval/calibrate/` and `eval/labels.py` read labels.
2. **Weights = tier × capped surprisal.**
   - Tier 1–3 is documented prior judgement (`tenderwatch/score/weights.py`); where no source gives a weight the flag is tier 2.
   - Surprisal is −log2(fired rate among evaluable tenders), capped at 6 bits, so a 35% flag does not drown a 0.5% one and a flag that never fired does not get infinite weight.
   - Weights sum to 100 over all flags. They are printed with a hash (pre-registration) and are not tuned on labels.
   - The equal-weight average (`equal_score`) is stored beside the weighted score as the literature-anchored baseline for the evaluation.
3. **`na` adds 0 and lowers coverage.** `coverage` is the share of total weight that could be evaluated. Below 0.4 a tender is `low_coverage`: its score is a lower bound and it stays out of the ranked tiers.
4. **Graph flags per tender** (G02, G03, G04, G05) are derived from the `graph_*` tables into `tender_graph_flags`; `tender_flags` and the flag and graph tables are untouched. G01 is not a per-tender flag because T09 already measures an outsized share for one buyer.
5. **Anomaly model:** scikit-learn IsolationForest (300 trees, fixed seed, `n_jobs=1`), flag outcomes as fired and evaluable columns, continuous facts ranked within procedure type (suppliers: within entity kind). Reasons are occlusion estimates, an approximation. scikit-learn 1.9.1, numpy 2.5.5, scipy 1.18.1, all BSD-3-Clause per their installed metadata.
6. **Supplier roll-up** is by resolved entity: the mean score of tenders it won, shrunk towards the global mean as if it had 5 more typical tenders. Entities with no wins use the tenders they bid on (`basis = bids`), shown but unranked and not calibrated.
7. **Split fixed before any label was read:** entities go to dev (folds 0–3 of 10, sha256 of `TW-P5-SPLIT:<entity id>`) or holdout. A tender takes its winners' split; winners in both splits purge it; tenders without an active award are unlabelled. Holdout labels are sealed (`load_labels(..., unseal=True)` is for the evaluation only). This is a process control, not a technical wall.
8. **Calibration** is a two-parameter logistic map on the score's percentile rank, fitted on dev only. Intervals are cluster bootstraps over winning entities. The reliability curve uses leave-one-fold-out predictions inside dev.
9. **Flags and thresholds are not changed during scoring.** That would be tuning against labels and would change the flag fingerprint. Widening T04 (ADR 0006) stays a reported sensitivity run in the evaluation.

## Findings on the development split (see calibration.md)

- **The weighted-rule score shows no lift.** At tender level the AUC is 0.408 (95% interval 0.334 to 0.472) and the high tier's lift interval lies below 1. At supplier level the AUC is 0.400 (0.313 to 0.495).
- **The anomaly score is at chance for tenders** (AUC 0.492, interval 0.396 to 0.584).
- **The supplier-level anomaly score has AUC 0.705, but the number of won tenders alone has AUC 0.701.** The anomaly signal at supplier level is mostly exposure (busy suppliers are more likely to be debarred and more likely to look unusual). Its high tier's lift interval includes 1.
- A calibrated probability that falls as the rule score rises would be nonsense to show an analyst. The maps are stored for the evaluation, but **no calibrated probability is exposed as a risk measure** until it is shown to rise with the score on the holdout.
- Nothing was retuned after seeing these results. One diagnostic outside the project's scripts compared per-flag firing rates between positives and negatives on dev, only to rule out an inverted label. Nothing was changed because of it.

## Consequences

- The DNCP debarment label is lagging and mostly reflects non-performance or false documents, not collusion (ADR 0003). It may simply not be the outcome these red flags predict. The evaluation reports on the holdout, with the equal-weight and single-bidder baselines, and says so plainly if the result is the same.
- Roughly 10% of awarded tenders are purged from labelled sets because their winners straddle the split; reported in score-run.md.
- About 40 dev positives (winning entities) make every interval wide. They are reported, not hidden.
- Determinism holds for the locked dependencies (`uv.lock`); fingerprints are stated against them.
- `make flags`, `make graph` and `make resolve` must be re-run before `make score` after any re-ingest (the n8n workflows chain them).
