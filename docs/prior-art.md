# Prior art

What already exists for detecting corruption risk in procurement data, and what TenderWatch adds. Links checked 2026-12-06; the Cardinal row and "What TenderWatch adds" were corrected 2026-12-08 to match what was built.

## Red-flag methods and catalogues

| Work | What it is | Relevance |
|---|---|---|
| **Open Contracting Partnership — *Red Flags in Public Procurement: A guide to using data to detect and mitigate risks*** (2024) — [page](https://www.open-contracting.org/resources/red-flags-in-public-procurement-a-guide-to-using-data-to-detect-and-mitigate-risks/), [PDF](https://www.open-contracting.org/wp-content/uploads/2024/12/OCP2024-RedFlagProcurement-1.pdf) | Catalogue of procurement red flags mapped to OCDS fields, numbered R001… | **The source of TenderWatch's flag definitions and codes** (`docs/redflags.md` cites them). |
| OCP — *Red flags for integrity: Giving the green light to open data solutions* (2016) — [page](https://www.open-contracting.org/resources/red-flags-integrity-giving-green-light-open-data-solutions/) | Earlier OCP red-flag list by procurement stage | Background; superseded by the 2024 guide. |
| Fazekas, Tóth & King (2016), *An Objective Corruption Risk Index Using Public Procurement Data*, European Journal on Criminal Policy and Research — [doi:10.1007/s10610-016-9308-z](https://doi.org/10.1007/s10610-016-9308-z) | The Corruption Risk Index (CRI): single bidding as the core outcome, plus process flags (short advertisement, procedure type, call for tender not published…) validated by regression | **Method reference** for weighting per-tender flags and for treating single bidding as an outcome, not only a flag. |
| Government Transparency Institute — [govtransparency.eu](https://www.govtransparency.eu/) | Research group behind CRI work and DIGIWHIST data | Background for indicator validity. |
| opentender.eu / DIGIWHIST (EU Horizon 2020) — [opentender.eu](https://opentender.eu/) | Portal with EU tender data and integrity, transparency and administrative-capacity indicators | Shows indicators at scale for the EU; blocks scripted access (HTTP 403), so used as a read-only reference. |
| Bid-rigging screens literature, e.g. Imhof, Karagök & Rutz (2018), *Screening for bid rigging — does it work?*, Journal of Competition Law & Economics — [doi:10.1093/joclec/nhy006](https://doi.org/10.1093/joclec/nhy006) | Statistical screens on bid distributions (coefficient of variation, relative distance between lowest bids) | Reference for price-based collusion screens; limited here because losing-bid prices exist for only ~7% of DNCP processes. |
| OECD, *Guidelines for Fighting Bid Rigging in Public Procurement* | Patterns of cover bidding, bid rotation, market allocation | Defines the collusion patterns the graph indicators target (rotation, cover bids). |

## Tools

| Tool | What it does | Relation to TenderWatch |
|---|---|---|
| **OCP Cardinal** — [github.com/open-contracting/cardinal-rs](https://github.com/open-contracting/cardinal-rs), [docs](https://cardinal.readthedocs.io/en/latest/), PyPI `ocdscardinal` 0.0.9 | Rust CLI/library that computes red flags directly on OCDS data. Implements R003 short submission period, R018 single bid, R024 price close to winning bid, R025 excessive unsuccessful bids, R028 identical bid prices, R030 late bid won, R035 all except winning bid disqualified, R036 lowest bid disqualified, R038 excessive disqualified bids, R048 heterogeneous supplier, R058 heavily discounted bid | **Closest prior art.** TenderWatch's per-tender flag codes follow the same OCP guide where definitions match (`docs/redflags.md`). A Cardinal run on the same snapshot was planned as an evaluation baseline but was **not done**; the evaluation's baselines are single bidder only, equal-weight flags (CRI-style), tier-only, won-tender count and random (`eval/reports/report.md`). |
| OCDS Kit, Flatten Tool, Kingfisher (OCP) | OCDS processing, flattening, collection | Infrastructure; the registry's files come from Kingfisher Collect. |

## What TenderWatch adds

1. **Graph-based collusion indicators** across tenders — win concentration (HHI per buyer), bid rotation, persistent co-bidding with a consistent loser, buyer–supplier exclusivity. Per-tender flags (and Cardinal) cannot see these patterns.
2. **A measured, pre-registered evaluation against an exact-match label**: DNCP's own sanctions register joins to the OCDS data on tax ID, so results do not depend on fuzzy name matching. Reported as AUC, PR-AUC, precision, recall and lift at fixed cut-offs, with cluster-bootstrap intervals, against single-bidder, equal-weight, tier-only, exposure and random baselines. The result was negative for the rule score (`eval/reports/report.md`).
3. **End-to-end and operational**: scheduled ingestion, analyst review cards with a "worth a closer look / not a concern / unsure" decision, and a daily digest (n8n), plus a console with an evidence-grounded explanation per tender.
4. **Privacy by design** for a dataset where half the bidders are natural persons.

What TenderWatch does **not** claim: a new red-flag theory, or proof of corruption.
