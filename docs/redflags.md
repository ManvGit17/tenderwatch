# Red-flag catalogue (spec)

Every flag TenderWatch implements, with its definition, the DNCP/OCDS fields it reads, how often those fields exist in the 2024 snapshot (`docs/data-profile.md`), its source, and the **innocent explanations** that make it a risk indicator rather than evidence.

Codes `R0xx` are from the OCP 2024 guide *Red Flags in Public Procurement* where TenderWatch's definition matches an indicator that OCP Cardinal implements (verified against Cardinal's docs). Other flags cite their method source; their OCP codes are confirmed against the guide rather than guessed. Thresholds marked *calibrate* are set from the data's distribution (e.g. per procedure type), not invented.

## Per-tender flags

| Id | Flag | Definition | Fields (coverage 2024) | Source | Innocent explanations |
|---|---|---|---|---|---|
| T01 | Single bidder | Competitive procedure completed with exactly one tenderer | `tender.numberOfTenderers`, `tender.tenderers[]` (80.7%) | OCP R018; Fazekas et al. CRI (core outcome) | Niche market; small contract nobody else wanted; remote location |
| T02 | Short submission period | `tenderPeriod` shorter than the legal minimum or the bottom *calibrate* percentile for its procedure type | `tender.tenderPeriod.startDate/endDate` (92.7%) | OCP R003; CRI | Legal urgency procedures; repeat purchase with known suppliers |
| T03 | Non-open procedure | Direct contracting or exception (`Contratación Directa`, `Contratación por Excepción`, `CVE…`) where an open procedure was possible | `tender.procurementMethodDetails` (95.8%) | CRI (procedure type) | Legitimate emergencies; sole-source goods; legally exempt categories |
| T04 | Threshold hugging | Estimated value just below a procedure-type threshold (within *calibrate* %) | `tender.value.amount` (95.1%) + thresholds from Ley 7021/2022 (in daily minimum wages) | Literature on threshold manipulation; OCP guide | Budgets set in round amounts that happen to sit near thresholds |
| T05 | Contract splitting | Same buyer, same category, several below-threshold tenders within a short window whose sum exceeds the threshold | `buyer.id`, `tender.mainProcurementCategory`, `tender.value`, dates | OCP guide | Genuinely separate needs; budget released in tranches |
| T06 | Round-number award | Award value is a round amount (e.g. multiple of 1,000,000 PYG) unlike the item-priced majority | `awards[].value.amount` (83.0%) | Forensic accounting heuristics | Lump-sum services; rental contracts (`Locación de Inmuebles`) |
| T07 | Award far from estimate | Award value / estimate above or below *calibrate* bounds | `tender.value.amount`, `awards[].value.amount` (83.0%) | OCP guide | Poor estimates; market price changes; lot restructuring |
| T08 | Large post-award amendment | Contract amendments raise value by more than *calibrate* % | `contracts[].amendments[].amendsAmount` (21.1% have amendments) | OCP guide | Legitimate scope change; inflation adjustment clauses |
| T09 | Repeat winner for a buyer | Supplier wins an outsized share of one buyer's awards in the year (per-tender view of G01) | `buyer.id`, `awards[].suppliers[]` (83.0%) | OCP guide; HHI | Incumbent with the only qualifying product; framework continuity |
| T10 | Cancelled and relaunched | Tender cancelled, then a related tender by the same buyer for the same object is awarded | `tender.status` (cancelled 5.4%), `relatedProcesses[]` (2.2%), buyer + title similarity | OCP guide | Errors in tender documents; budget changes |
| T11 | Heterogeneous supplier | Supplier wins across unrelated categories | `awards[].suppliers[]`, item/category classification | OCP R048 | Diversified trading firms; general contractors |

### As implemented

`tenderwatch/flags/rules.py`, one pure function per flag; run results in [flags-run.md](flags-run.md), raw-JSON spot-check in [flags-spotcheck.md](flags-spotcheck.md), decisions in [ADR 0006](adr/0006-per-tender-flags.md). Each evaluation is `fired`, `clear` or `na` (not evaluable — never counted as clear).

| Id | Implemented definition | Threshold and source |
|---|---|---|
| T01 | Tender `complete`, competitive procedure (not Excepción/CVE/`direct`), exactly 1 distinct tenderer | definition |
| T02 | Days from `datePublished` to `tenderPeriod.endDate` below the 5th percentile of the same procedure (groups ≥ 30). `tenderPeriod.startDate` is not used: 337 public tenders have a start exactly 1 day before the end | calibrated per procedure; windows under Ley 2051 Art. 21 minimums (20/40 days) are noted, not flagged, since the governing law per call is unknown |
| T03 | Contratación por Excepción, CVE con difusión previa, or `procurementMethod = direct`. **Contratación Directa is not included**: it is a competitive invitation procedure (Ley 2051 Art. 34, at least 3 offers) | definition |
| T04 | PYG estimate in [95%, 100%) of the procedure's ceiling: Directa 2,000, Menor cuantía 5,000, Concurso de Ofertas 10,000 jornales, at the jornal in force at publication (103,091 PYG from 2023-07; 107,627 from 2024-07). Calls before 2023-07 are `na` | Ley 2051 Art. 16; Ley 7021; Decreto 1909/2024; bunching in the data |
| T05 | Same buyer and procedure, normalised titles with token_sort_ratio ≥ 80, published within 30 days, each below the ceiling, together above it | ceilings as T04; similarity and window documented constants |
| T06 | An active PYG award that is a multiple of 10,000,000 (rentals excluded). Base rate is high (~20%); weak signal | heuristic |
| T07 | Sum of active awards in the tender's currency > 110% of the estimate (summed, so multi-lot tenders compare correctly) | ≈ 95th percentile of the 2024 ratio |
| T08 | Largest contract's amendments (sum of `amendsAmount`) > 20% of its value | data knee at 20%; the legal cap is not yet sourced |
| T09 | A winning **resolved entity** holds ≥ 50% of the buyer's awarded tenders, buyer ≥ 10, entity ≥ 3 wins | documented constants |

**Deferred:** T10 (cancelled and relaunched) — `relatedProcesses` (2.2%) is not loaded and the flag sits close to the cancellation label (ADR 0003). T11 (heterogeneous supplier) — a supplier-level indicator needing item classifications; moved to the graph indicators. Auction price flags (R024/R028/R058) — auction data is not loaded.

### Flags that DNCP data mostly cannot support

| Id | Flag | Why limited |
|---|---|---|
| R024 / R028 / R058 | Price close to winning bid, identical bid prices, heavily discounted bid | Losing-bid prices exist only for ~7% of processes (`bids.details` values 0.3%, `auctions` 7.2%). Implemented for the auction subset only, reported separately. |
| R035 / R036 / R038 | Disqualification-based flags | `bids.details[].status` is present on 7.6% of processes and only shows `valid` in 2024 — no disqualification signal. Not implemented unless another year carries it. |
| R030 | Late bid won | No bid submission timestamps. Not implemented. |

### Complaints: flag or label?

`complaints[]` (9.9% of processes) and `tender.status = cancelled` are plausible risk signals but also candidate labels. **Decided in ADR 0003: they are secondary evaluation labels, so they are not used as risk features.** T10 therefore uses only the *relaunch* (a related awarded tender), not the cancellation itself, and is reviewed for leakage.

## Graph flags

Built on the buyer–supplier–tender graph from `tender.tenderers[]` (80.7%) and `awards[].suppliers[]` (83.0%).

| Id | Flag | Definition | Source | Innocent explanations |
|---|---|---|---|---|
| G01 | Win concentration | Herfindahl–Hirschman Index of award value per buyer; supplier's share of a high-HHI buyer | Standard market-concentration measure; OCP guide | Small buyers with few purchases; specialised markets |
| G02 | Bid rotation | A stable set of firms co-bid repeatedly and the winner rotates among them more regularly than chance | OECD bid-rigging guidelines | Small regional markets with few qualified firms |
| G03 | Persistent co-bidding with a consistent loser | Pairs that co-bid often where one side almost never wins (possible cover bidding) | OECD bid-rigging guidelines | A weaker firm that keeps trying; related firms bidding openly |
| G04 | Buyer–supplier exclusivity | Supplier wins only from one buyer, across several awards | OCP guide | Local supplier for a local authority |
| G05 | Member bids against its own consortium | A consortium and one of its member firms both bid on one process | OECD bid-rigging guidelines (related bidders) | Consortium formed for one lot, member bidding alone on another lot |

All graph flags need entity resolution first: consortia (225 in 2024) and members (`parties[].memberOf`, 20.5%) must be linked to their member firms, or one firm can look like several.

### As implemented

Decisions: [ADR 0007](adr/0007-graph-indicators.md). Results on the current data: [graph-run.md](graph-run.md) (`make graph && make graph-report`). Nodes are resolved entities; a process's bidders are its tenderers plus its active-award winners.

| Id | As implemented | Threshold |
|---|---|---|
| G01 | HHI (0–10,000) of PYG award value by entity, per buyer, plus the top entity and its share | Buyers with ≥ 10 awarded processes; 2,500 marks "highly concentrated" in the report |
| G02 | Groups of 2–12 consistent co-bidders (edges: ≥ 3 shared processes and overlap coefficient ≥ 0.5; seeded Louvain; groups over 12 split by doubling the edge threshold). On processes where ≥ 2 members bid, group win share and repeat consecutive winners are compared with 1,000 permutations that keep each process's bidders and number of winners | Flagged when win share p < 0.01 **and** repeat-winner p < 0.05, on ≥ 10 shared processes |
| G03 | Pair where one side never wins the contested shared processes and the other wins some; score = −log10 ∏(1 − w/k), the chance of losing them all with random winners; the loser's win rate on processes without the other firm is shown as context | ≥ 5 contested shared processes and score ≥ 2 (chance < 1%) |
| G04 | Entity whose wins all come from one buyer, with its share of that buyer's awarded processes | ≥ 3 winning processes |
| G05 | A consortium and one of its own member firms bid on the same process (members from the consortium register) | Any overlap |

T11 (supplier active in unrelated categories) stays deferred: it needs item classifications, which are not loaded.

## Scoring

Decisions: [ADR 0008](adr/0008-scoring-and-calibration.md). Weights, base rates and tiers are in the generated table in [score-run.md](score-run.md) (`make score && make score-report`).

- The rule score sums the weights of fired flags: weight = tier × surprisal (capped), scaled to 100. Tiers are TenderWatch's documented judgement; I found no published per-flag weights. The literature-anchored baseline, an equal-weight average, is stored as `equal_score`.
- `na` adds nothing and lowers coverage; it is never read as clear.
- G02–G05 enter per tender through `tender_graph_flags`; G01 is context only, because T09 measures the same outsized share per tender.
- Complaints, cancellations and sanctions are never score inputs (ADR 0003).
