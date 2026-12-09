# Screening tenders for bid-rigging risk in open data: red flags, graphs, and what the numbers actually say

*TenderWatch write-up, December 2026. Data: © DNCP Paraguay, CC BY 4.0, transformed by TenderWatch; DNCP does not endorse this project. Every number below comes from a generated report in this repository, linked next to it.*

> Everything here is about **risk indicators for analyst review**. None of it is a finding that any buyer, firm or person did anything wrong.

## Why procurement data is unusually open

Public procurement is one of the few places where a government publishes, tender by tender, who wanted to buy what, who bid, who won and at what price. The Open Contracting Data Standard (OCDS) gives that record one shape across countries. Paraguay's procurement agency, DNCP, publishes its OCDS data under CC BY 4.0. Its data lists every bidder, not only winners, and identifies suppliers by tax ID. That combination is rare, and it is why this project uses it ([ADR 0001](../adr/0001-data-source-dncp.md)).

The 2024 snapshot has 12,470 contracting processes from 340 buyers and 4,644 distinct bidders or suppliers. Half of them (2,324) are natural persons, sole traders who bid under their own names ([data profile](../data-profile.md)). That fact shaped the whole design: those suppliers are never shown by name, anywhere.

## Red flags, each with an innocent explanation

The first layer is nine per-tender red flags taken from the Open Contracting Partnership's 2024 red-flags guide and the corruption-risk literature: a single bidder, a short submission window, a non-open procedure, an estimate just below a legal ceiling, possible split purchases, round-number awards, awards above the estimate, large contract amendments and a repeat winner for a buyer ([definitions](../redflags.md)).

Two design choices mattered more than the flags themselves:

- **Three states, not two.** A flag is *fired*, *clear* or *not evaluable*. Missing data is not evidence of innocence or of risk. Several flags could not be evaluated for a large share of tenders: T04 for 6,108 and T05 for 6,122 of 12,470 ([flag run](../flags-run.md)).
- **Every flag lists its innocent explanations**, next to the definition and on every screen. A single bidder can mean a niche market. A short window can be a legal emergency. Round numbers can come from framework prices.

The single-bidder flag fired on 34.7% of the tenders where it could be evaluated. A flag that fires on a third of everything is a description of the market, not a signal.

## Entity resolution comes first

Graph indicators are only as good as the nodes. If one firm appears under three spellings, it looks like three competitors. If two firms are merged by a fuzzy name match, an innocent firm inherits another's history.

TenderWatch merges suppliers only on independent evidence: the tax ID, or a consortium's member tax IDs read from DNCP's public pages. Name similarity is recorded as a relation for a human to review, never as a merge. All 4,774 supplier keys resolved on tax ID; 13 same-name-different-ID pairs and 8 similar-name pairs were left as relations ([entity resolution](../entity-resolution.md), [ADR 0005](../adr/0005-entity-resolution.md)).

## Graph indicators

Collusion, if it exists, shows up across tenders, not inside one. The co-bidding graph covers 10,786 processes and 5,437 pairs of entities that met in at least three tenders ([graph run](../graph-run.md)). From it come five indicators:

- win concentration per buyer (HHI);
- bid-rotation tests against a permutation null model;
- consistent-loser pairs;
- buyer exclusivity;
- consortia bidding against their own members.

The consistent-loser test shows why chance correction matters. Of 356 pairs where one side never won, 16 pass a 1% chance threshold, but about 3.6 would pass by chance alone. A reviewer needs that sentence next to the list. A planted synthetic ring is detected end to end in the tests, which shows the machinery works. It does not show that real rings were found.

## Pre-registered weights, a sealed holdout

The risk score is a weighted sum of fired flags. The weights come from how rare each flag is and a tier from the literature, never from the labels. Their hash (`28658b6f5bf02394`) was printed before any calibration ran, and the evaluation protocol was written down before the holdout was read ([ADR 0008](../adr/0008-scoring-and-calibration.md), [ADR 0009](../adr/0009-evaluation-protocol.md)).

The label is DNCP's own debarment register, joined to suppliers on tax ID, so no fuzzy matching is involved. A supplier counts as positive if a debarment started after its award. Suppliers are split into development and holdout sets, and every read of the holdout is logged.

## The result, honestly

**On the pre-registered metric, the result is null.** On the holdout (2,047 suppliers with wins, 61 later debarred), the weighted-rule score did not rank later-debarred suppliers above chance. Lift in the top 10% was 0.65 (95% interval 0.00 to 1.29), and AUC was 0.42 ([evaluation report](../../eval/reports/report.md), [summary](../evaluation.md)).

Three more findings make that easier to read:

- **The flags point the other way for this label.** Tenders won by later-debarred suppliers had a single bidder *less* often than other tenders, with a risk ratio of 0.31 (0.20 to 0.46). Suppliers who later fail to deliver seem to win in more competitive tenders.
- **The anomaly score's lift is mostly volume.** An isolation forest reached a top-10% lift of 2.28 (1.30 to 3.43). But simply counting how many tenders a supplier won reaches 2.63 (1.53 to 3.69), and the paired difference is −0.34 (−1.60 to 1.01). That comparison was added after the unseal and is marked post hoc in the report.
- **Nothing was retuned.** The unseal log shows the scores, weights and protocol are unchanged since the first read.

## Why debarment is a weak label

Debarment lags, and it covers only what DNCP caught and sanctioned. Most debarments in this register concern non-performance or false documents, not collusion. The red flags describe competition and procedure risk, which this label barely measures ([ADR 0003](../adr/0003-ground-truth.md)).

So the honest reading is narrow. These flags do not predict *debarment* in Paraguay in 2024. That is not evidence that they detect nothing. A fair test needs a label closer to what the flags describe, such as annulments for irregularity, audit findings or competition-authority cases. I would rather publish a null result with its reasons than tune the weights until the holdout looks good.

## An explainer that cannot invent

Each high-tier tender gets a plain-language explanation of which indicators fired and what innocent explanations exist. The model, a local 4B-parameter model on CPU, receives an evidence packet built in code. The packet has no ocid, tax ID, name, title or anomaly output, so the model cannot repeat what it was never given. Every evidence field in the output schema is an enum of that packet's item ids. A deterministic validator rejects:

- verdict words and certainty words;
- numbers that are not in the cited evidence;
- flags that did not fire;
- summaries without a hedge.

A rejected answer gets one retry. If it fails again, a template is stored instead ([ADR 0010](../adr/0010-llm-explainer.md)).

On the top 60 units, 59 passed on the first attempt and 60 after one retry ([explainer run](../explain-run.md)). The validator is lexical, so a hand-check measured what it misses. All 20 sampled explanations cited correctly and were hedged, but only 15 of 20 were faithful: some added interpretations the evidence does not support ([hand-check](../explain-check.md)). A validator narrows the failure space. It does not close it.

## The human in the loop

The system is built so that a person, not the pipeline, decides what happens next:

- New data arrives on a schedule into a separate live database, scored with the frozen 2024 model, so "high risk" means the same thing next year.
- Only tenders that *newly* reach the high tier become review cards, at most five a day.
- A card carries tender information only, never a supplier identifier.
- It asks one question: *do these indicators deserve a closer look by an analyst?* The answer options are "worth a closer look", "not a concern" and "unsure". There is no "confirm corruption" button, and there never should be ([ADR 0012](../adr/0012-live-pipeline.md)).

The first scheduled run ingested two new years of data (16,258 processes) with no manual step. Those decisions are kept apart from the evaluation, and they cannot tune the weights without a new pre-registered protocol.

## What I would do next

- Find a better label: irregularity annulments or audit findings, joined on the same exact identifiers.
- Freeze the data-calibrated flag thresholds as well as the weights for the live database.
- Add a second publisher through the same adapter interface, to test whether the indicators generalise.
- Put real authentication in front of anything that is not on localhost.

The code, the reports and the decision records are all in this repository. The README's numbers table is generated from the evaluation results, so it cannot drift from them.
