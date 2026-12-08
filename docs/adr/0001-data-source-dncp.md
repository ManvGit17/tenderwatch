# ADR 0001 — Primary data source: Paraguay DNCP (OCDS)

- Status: accepted
- Date: 2026-12-06

## Context

TenderWatch needs procurement data that is (a) openly licensed, (b) bid-level — who bid, not only who won — because the collusion indicators are built from co-bidding, and (c) joinable to a ground-truth label. Candidates were checked against the OCP Data Registry (data.open-contracting.org) and their own portals on 2026-12-05/06.

| Candidate | Licence | Bidder data | Size / period | Verdict |
|---|---|---|---|---|
| **Paraguay — DNCP** (registry publication 63) | **CC BY 4.0** | `tender.tenderers` on 80.7% of 2024 processes; `bids`, `auctions`, **`complaints`** extensions | ~247k tenders, Jan 2011 – Aug 2026, hourly updates; yearly `.jsonl.gz` files | **Chosen** |
| Ukraine — Prozorro (publication 154) | **None declared** ("you cannot assume permission to reuse") | Very rich bids | Hundreds of GB, 2015–2025 | Rejected: breaks the open-licence rule |
| India — Assam Finance Dept (publication 131) | — | 0 tenderers, 0 awards (tender notices only) | 34k tenders, 2022 | Rejected: no bidder or award data |
| India — Himachal Pradesh / CivicDataLab (publication 77) | CC BY 4.0 | 0 tenderers | 3.8k tenders, Aug 2020 only; no longer updated | Rejected: no bidder data, one month |
| India — GeM / CPPP portals | Unclear terms | No open bulk export or API found | — | Future work only |

## Decision

Use DNCP's OCDS compiled releases, one year at a time, from the registry's yearly files. The evaluated snapshot is **2024** (12,470 contracting processes, 185.5 MB; sha256 in `eval/data/manifest.json`; profile in `docs/data-profile.md`). More years from the same publication can be added later.

Key facts from the profile that shape the design:
- Suppliers are identified by **tax ID (`PY-RUC`)** on 99.8% of tenderer/supplier entries → identity is mostly exact; entity resolution handles the remainder (consortia, foreign suppliers, name variants for the same RUC).
- **50% of distinct bidders are natural persons** (`legalEntityTypeDetail` = "Persona Física…") → masking is a hard requirement (docs/ethics.md).
- Losing-bid prices are rare (`bids.details` 7.6%, `auctions` 7.2%), so price-comparison flags apply to a subset only.
- Data is in Spanish; category labels and complaint event types need translation tables.

## Consequences

- **Attribution duty (CC BY 4.0):** README, console footer and every report credit "© DNCP Paraguay, CC BY 4.0" and state that the data was transformed. No suggestion that DNCP endorses TenderWatch.
- The headline result is about **Paraguay's national procurement**, not India. The India angle moves to "future adapters" in README.
- Raw files stay in `data/` (git-ignored); only manifests are versioned.
