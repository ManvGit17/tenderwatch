# Evaluation

The full, generated report is [eval/reports/report.md](../eval/reports/report.md) (`make eval`); every number below is copied from it. The protocol was fixed before the holdout was read: [ADR 0009](adr/0009-evaluation-protocol.md).

> Scores are risk indicators for analyst review, not findings of wrongdoing.

## Result

**Null on the pre-registered metric.** On the sealed holdout (2,047 suppliers with wins, 61 debarred after their awards), TenderWatch's weighted-rule score did not rank later-debarred suppliers above chance. Lift in the top 10% was 0.65 (95% interval 0.00 to 1.29). AUC was 0.42 (0.35 to 0.48). Its PR-AUC advantage over the single-bidder baseline was 0.004 (−0.001 to 0.011).

What else the holdout shows:

- **Most red flags point the other way for this label.** Tenders won by later-debarred suppliers had a single bidder *less* often than other tenders: risk ratio 0.31 (0.20 to 0.46). Only threshold hugging (T04, 2.20, interval 0.83 to 3.72) and split purchases (T05, 2.87, interval 0.00 to 6.06) lean the expected way, and neither interval excludes 1.
- **The anomaly score's supplier-level lift is volume.** It reaches a lift of 2.28 (1.30 to 3.43), but the won-tender count alone reaches 2.63 (1.53 to 3.69). The difference is −0.34 (−1.60 to 1.01). The exposure baseline was added after the unseal and is marked post hoc.
- **Sensitivity runs do not change the picture.** Removing suppliers sanctioned before 2024 (271), removing the one positive that rests only on a reinstated debarment, widening T04 to 90%, and combining dev and holdout all leave the rule score at or below chance.
- **Secondary labels:**
  - Complaints: no lift.
  - Warnings: no lift.
  - Cancellations: the anomaly score's high AUC (0.80) is mechanical. Its features include whether a tender has an award and whether each flag could be evaluated.

## What it means

- The DNCP debarment label mostly records non-performance and false documents. Suppliers who fail to deliver seem to win in *more* competitive tenders, not single-bidder ones. These red flags describe competition and procedure risk, which this label does not measure. The result says the flags do not predict *debarment*, not that they detect nothing.
- A better test needs a label closer to what the flags describe: annulments for irregularity, audit findings, or collusion cases. That is future work, recorded in the report rather than tuned around.
- Nothing was retuned after the unseal. The unseal log (`eval/reports/unseal-log.json`) shows that the scores, weights and protocol are unchanged since the first read.

## Caveats

- 61 positives: every interval is wide.
- Debarment lags and covers only what DNCP caught (ADR 0003).
- About 10% of awarded tenders are purged from labelled sets because their winners straddle the split (ADR 0008).
