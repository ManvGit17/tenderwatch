# ADR 0005 — Entity resolution: merge only on independent evidence

- Status: accepted
- Date: 2026-12-06

## Context

Suppliers are already keyed by tax ID (ADR 0004), and in DNCP 2024 almost every key appears under a single name. The remaining identity problems are:

- **Consortia.** A consortium can bid first under a DNCP provisional id (`DNCP-00xxxx`) and later under its own RUC. Generic consortium names are also reused by *different* consortia: the two "CONSORCIO PORA" keys in the data have disjoint member sets.
- **Foreign firms** without a Paraguayan tax ID are keyed by party id, and related companies have near-identical names (a parent and a subsidiary are still two legal entities).
- **Natural persons** are half of all bidders. Equal names do not mean the same person.

Consortium membership is not in the OCDS feed (`parties[].memberOf` only links procuring units to their institution), and the DNCP API needs a registered token. Each consortium's public DNCP page lists its member RUCs.

## Decision

- A wrong merge invents co-bidding that never happened, so the resolver is **conservative**. Every supplier key belongs to exactly one entity, and only two rules decide entity membership:
  - **R1, tax ID:** one key is one entity (confidence 1.0).
  - **R2, consortium:** a provisional-id consortium merges into a RUC consortium only when both have the same normalised name **and** the same non-empty set of member RUCs, and exactly one RUC consortium matches (confidence 0.95).
- Weaker evidence becomes a **relation** between distinct entities (`supplier_relations`), never a merge:
  - `same_name_different_id`: equal normalised names under different keys. For consortia, the evidence says whether the member sets differ.
  - `possible_same_foreign_firm`: as above, where one side has no tax ID.
  - `similar_name`: companies (not consortia or co-insurance groupings, whose names list their members) whose names reach rapidfuzz `token_set_ratio` ≥ 92. Pairs are blocked by first significant token, and both names need at least two tokens.
  - Relations are review prompts and later risk features (possible common control). They are not identity.
- **Natural persons are excluded from every name rule.**
- **Name normalisation** uses only the standard library (`unicodedata` NFKD; no GPL `unidecode`):
  - uppercase, strip dots, map punctuation to spaces;
  - join runs of initials ("S A" → "SA");
  - strip trailing legal forms;
  - keep the word CONSORCIO.
- **Membership storage:** member RUCs are fetched from DNCP's public consortium pages at 1 request/second and stored as RUCs only, in `data/raw/dncp_consortium_members.csv` (hash in the manifest), then loaded into `consortium_members`. Members that also bid in the data are linked to their `suppliers` row, which the graph indicators need: a firm bidding alone and inside a consortium in the same tender.
- **Deterministic rebuild:** `make resolve` rebuilds the four tables in one transaction. An entity's id is its lowest supplier id, so re-running on the same inputs yields identical rows.

## Consequences

- Precision over recall. A genuine re-registration with different tax IDs stays split and surfaces as a relation for an analyst.
- Graph nodes are entities. Consortium edges can be expanded to members.
- `eval/entities/labelled_pairs.csv` (30 pairs, identifiers only) plus `make entities-check` measures merge decisions, with results in `docs/entity-resolution.md`.
- Tests guard against over-merging:
  - same-name consortia with different, unknown or ambiguous members;
  - two RUC consortia with identical members;
  - same-name companies with different RUCs;
  - related foreign firms;
  - natural persons with identical names.
