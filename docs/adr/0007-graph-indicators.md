# ADR 0007 — Graph indicators: entity nodes, chance-corrected tests, bounded groups, masking

- Status: accepted
- Date: 2026-12-06

## Context

The graph stage adds indicators that only show up across tenders, as patterns among bidders. The DNCP 2024 data, measured first:

- **Bidders.** 10,063 processes list bidders. 3,561 have a single bidding entity and 260 have ten or more.
- **Co-bidding.** 32,928 entity pairs co-bid at least once; 2,316 co-bid at least 5 times.
- **Multiple winners.** 1,592 processes have more than one winner (multi-lot). A test that assumes one winner per tender would be wrong.
- **Fixed thresholds over-flag.** 68 pairs with ≥ 5 co-bids have one side that never wins. Many of those are the result of chance in large tenders, not of a pattern.
- **Raw co-bid weights make busy firms look linked to everyone.** The first Louvain run produced communities of up to 178 entities, which were market segments, not groups.

## Decision

- **Nodes are resolved entities** (ADR 0005), not supplier keys. A process's bidders are its `tenderers` plus any active-award winner. Award value in PYG is split equally between an award's co-winners. Complaints and cancellations are never read (ADR 0003).
- **Pair and group signals are tested against chance, not fixed counts.**
  - **G03.** The chance that a bidder loses every contested shared process when winners are drawn at random is ∏(1 − w/k), where k is the number of bidders and w the number of winners. A pair is flagged when −log10 of that chance is ≥ 2 and it has ≥ 5 contested processes. The report states how many pairs were tested, so readers see the expected false positives.
  - **G02.** A null model with 1,000 seeded permutations. Each permutation keeps every process's bidder set and number of winners and redraws the winners. Two statistics are compared with the null:
    - the group's win share on processes where ≥ 2 members bid (p < 0.01);
    - repeat consecutive winners (p < 0.05). This catches turn-taking.

    Both must pass, on ≥ 10 shared processes. "Evenness" of wins was tried and dropped: a cover firm that never wins makes a real ring look uneven.
- **Groups are consistent co-bidders, bounded in size.**
  - An edge needs ≥ 3 shared processes and an overlap coefficient ≥ 0.5 (shared processes ÷ the smaller firm's number of bids).
  - Louvain runs with seed 20261206.
  - A community larger than 12 is split by doubling the edge-weight threshold inside it and re-running Louvain.
  - Raising Louvain's resolution was tried and rejected. A ring that is the dense core of its market breaks into single firms instead of separating from its periphery.
  - Firms that only ever bid beside a group join it. The data cannot tell them apart from members.
- **Ranking is explainable.** The key is:
  1. G02 flag;
  2. G03 pairs inside the group;
  3. G05 overlaps;
  4. win-share p;
  5. awarded PYG.

  Every number in the key is stored in `graph_clusters`.
- **Natural persons are masked.** `tenderwatch/privacy.py` produces `PF-` plus 8 hex characters of an HMAC-SHA256 of the RUC, keyed by `MASK_SALT` from `.env`. It refuses to run with an empty key. Reports and queries show companies and consortia by RUC and persons only masked, never by name.
- **Determinism and verification.**
  - `make graph` rebuilds the `graph_*` tables in one transaction, and reruns give identical fingerprints.
  - `make graph-verify` compares the co-bidder query with an independent SQL query.
  - `tests/db/test_graph_ring.py` plants a ring and checks it end to end.
- **Deferred.** T11 (activity in unrelated categories) needs item classifications, which are not loaded.

## Consequences

- **No rotation groups in 2024.** On DNCP 2024, 0 groups pass G02. 77 were tested, and about 0.8 would pass the win-share test by chance alone. The top-ranked groups are therefore ordered by G03 pairs. Their members are often a frequent winner plus small firms that never win: a cover-bidding pattern, but also what ordinary weak competition looks like.
- **Two report versions.** Entity-level results stay out of the repo. `docs/graph-run.md` and `docs/graph-cobidders-check.md` are aggregate and show only entity kinds; the versions with tax IDs go to the git-ignored `data/reports/` (docs/ethics.md §1).
- **Masking key.** Rotating `MASK_SALT` changes every masked id in the generated docs.
- **Neo4j stays optional.** It is not needed: the full graph builds in networkx in about 20 seconds.
