# Architecture

```mermaid
flowchart LR
  subgraph Intake["n8n: ingestion"]
    SCH[Schedule] --> ING
    HOOK[Manual / backfill] --> ING[(ingest jobs)]
  end
  ING --> ADP[source adapters<br/>DNCP OCDS yearly files · DNCP API]
  ADP --> NORM[normalise → OCDS-shaped model]
  NORM --> PG[(Postgres<br/>tenders, bids, awards, suppliers)]
  PG --> ER[entity resolution<br/>RUC-first, consortia → members]
  ER --> GRAPH[graph builder<br/>networkx]
  ER --> FLAGS[red-flag engine<br/>per-tender indicators]
  GRAPH --> COLL[collusion flags<br/>HHI, rotation, co-bidding, exclusivity]
  FLAGS --> SCORE[risk score + calibration]
  COLL --> SCORE
  SCORE --> EXPL[LLM explainer<br/>masked ids, evidence only]
  EXPL --> API[FastAPI]
  API --> UI[React: ranked list · tender detail · graph view]
  subgraph Loop["n8n: human + watch"]
    API --> REV[analyst review card<br/>closer look / not a concern / unsure] --> API
    SCORE --> ALERT[new high-risk tender → alert]
  end
  subgraph Eval["eval/ (offline)"]
    GT[DNCP sanctions register<br/>joined on RUC] --> EV[precision@k, PR-AUC, lift]
    SCORE --> EV
  end
  subgraph Ops["Ops (profile: ops)"]
    PR[Prometheus] --> GR[Grafana]
  end
```

## Data model

Defined in `tenderwatch/model/tables.py`, created by Alembic (`migrations/`). OCDS ids are preserved; suppliers are keyed by tax ID (ADR 0004).

```mermaid
erDiagram
  processes ||--|| tenders : "ocid"
  processes ||--o{ lots : "ocid"
  processes ||--o{ tenderers : "ocid"
  processes ||--o{ bids : "ocid"
  processes ||--o{ awards : "ocid"
  processes ||--o{ contracts : "ocid"
  processes ||--o{ complaints : "ocid"
  buyers ||--o{ tenders : "buyer_id"
  suppliers ||--o{ tenderers : "supplier_id"
  bids ||--o{ bid_tenderers : "ocid, bid_id"
  suppliers ||--o{ bid_tenderers : "supplier_id"
  awards ||--o{ award_suppliers : "ocid, award_id"
  suppliers ||--o{ award_suppliers : "supplier_id"
  suppliers ||--o{ supplier_names : "supplier_id"

  processes {
    string ocid PK
    string content_sha256 "canonical JSON + normaliser version"
    string source_key
  }
  suppliers {
    int id PK
    string scheme "PY-RUC or party-id"
    string identifier "tax ID"
    bool is_natural_person "masked in all outputs"
  }
  tenderers {
    string ocid PK
    int supplier_id PK "who bid: the collusion-graph edges"
  }
  award_suppliers {
    string ocid PK
    string award_id PK
    int supplier_id PK "who won"
  }
```

`ingest_jobs` (not shown) records each CLI/API ingest run with its counts and a heartbeat.

## Entities

```mermaid
erDiagram
  suppliers ||--|| entity_suppliers : "supplier_id"
  entities ||--o{ entity_suppliers : "entity_id"
  suppliers ||--o{ supplier_relations : "a / b"
  suppliers ||--o{ consortium_members : "consortium_supplier_id"
  suppliers |o--o{ consortium_members : "member_supplier_id"

  entities {
    int id PK "lowest supplier id: stable across rebuilds"
    string kind "company | consortium | person | foreign"
  }
  entity_suppliers {
    int supplier_id PK
    string rule "R1_tax_id | R2_consortium_members"
    float confidence
  }
  supplier_relations {
    string relation "same_name_different_id | possible_same_foreign_firm | similar_name"
    float score
  }
  consortium_members {
    string member_identifier "RUC only; no names"
  }
```

`make consortia` → `data/raw/dncp_consortium_members.csv` (hash in the manifest) → `make resolve` (`tenderwatch/entities/resolve.py`, one transaction) → `make entities-check` → `docs/entity-resolution.md`.

Ingest path: `adapters/ocds_file.py` (verifies the manifest hash) → `normalise/dncp.py` (one release at a time) → `ingest/loader.py` (hash-skip or replace children, batches of 500) → Postgres. `ingest/reconcile.py` checks the result against an independent recount.

## Per-tender flags

`make flags` → `tenderwatch/flags/facts.py` (one record per process from the ingested tables and `entity_suppliers`) → `rules.py` (T01–T09, pure functions over the facts plus a cross-tender context) → `tender_flags (ocid, flag_id, status fired|clear|na, value, threshold, evidence)`. Legal ceilings live in `flags/legal.py` with their sources. `make flags-report` → `docs/flags-run.md`; `make flags-spotcheck` → `docs/flags-spotcheck.md`.

## Graph indicators

`make graph` → `tenderwatch/graph/build.py` (`load_graph`: processes with bidders = tenderers ∪ active winners, entity nodes from `entity_suppliers`, PYG split between co-winners, consortium members) → networkx co-bid projection → `indicators.py` (G01–G05, groups by seeded Louvain on consistent co-bid edges, null-model tests) → `run.py` writes `graph_buyers`, `graph_pairs`, `graph_entities`, `graph_clusters`, `graph_cluster_members` in one transaction. `graph/query.py` answers "who bids with this entity"; `make graph-verify` checks it against SQL; `make graph-report` → `docs/graph-run.md` (aggregate, public) and `data/reports/graph-run.md` (tax IDs, persons masked; git-ignored), both through `privacy.write_reports`, which rejects identifiers in the public version. `tenderwatch/privacy.py` masks natural persons (HMAC keyed by `MASK_SALT`).

## Data flow for the evaluation snapshot

`make sample` → `data/raw/dncp-2024.jsonl.gz` (hash in `eval/data/manifest.json`) → `make profile` → `docs/data-profile.md`.
`make groundtruth` → `data/raw/dncp_sanctions.csv` + `data/raw/dncp-complaints-2024.zip` → `docs/groundtruth-coverage.md`.

## Memory budget

Docker VM ≈ 5.8 GB, shared with other projects (ADR 0002).

| Service | Used by | Started by | Approx. RAM |
|---|---|---|---|
| Postgres 17 | everything | `make up` (default) | ≤ 0.5 GB (capped) |
| FastAPI + console | API and console | `make up` (default) | ≤ 0.38 GB (capped; ~0.23 GB during ingest; 87.5 MiB during `make demo-check`). The console is static files served by the API: no extra container. Image 778 MB, of which the console build is about 0.7 MB |
| n8n 2.50.8 | live pipeline | `--profile n8n` (`make live-up`) | ≤ 1 GB (capped; JS heap 640 MB). 606 MiB idle (`docker stats`, 2026-12-07). Under a 512 MB cap it ran out of heap at start-up |
| Live API (`api-live`, same image, `TW_ENV=live`) | live pipeline | `--profile n8n` | ≤ 1.5 GB (capped); 152 MiB idle, 511 MiB peak while ingesting and rescoring 2024–2026 (28,728 processes, 2026-12-07). Runs the live pipeline jobs in a thread; the cap keeps about 3× headroom for later years |
| Neo4j | not built (stretch goal, future work) | — | ~1.5 GB |
| Prometheus v3.16.0 | metrics | `--profile ops` | ≤ 256 MB (capped); 39 MiB idle (`docker stats`, 2026-12-08); 7-day or 256 MB retention |
| Grafana 13.3.3 | dashboard | `--profile ops` | ≤ 384 MB (capped); 278 MiB idle (2026-12-08). It sat at 243 MiB under a 256 MB cap, so the cap was raised |
| `make bootstrap` pipeline | fresh-clone rebuild | host processes | 151 s from downloaded files to a fingerprint-checked database; score step peaks at 1,640 MiB private memory (isolation forest), ingest 274 MiB (ADR 0013) |
| Ollama 3–4B model | explainer | host process (Windows Ollama, not in the Docker VM) | qwen3:4b-instruct-2507-q4_K_M (2.50 GB download): 3.19 GB loaded with num_ctx 4096, CPU only (`make ollama-check` during the 2026-12-07 batch); loaded only during `make explain`, unloaded at the end |

## Ports

| Service | Host port |
|---|---|
| Postgres | 127.0.0.1:5433 (5432 is used by another project) |
| API + built console | 127.0.0.1:8000 (console at `/`, API at `/v1`, docs at `/docs`) |
| Console dev server (Vite, `make console-dev`) | 127.0.0.1:5173, proxies `/v1` to :8000 |
| Live API + console (`--profile n8n`) | 127.0.0.1:8011 (8001 is used by another project) |
| n8n (`--profile n8n`) | 127.0.0.1:5678 |
| Prometheus (`--profile ops`) | 127.0.0.1:9090 |
| Grafana (`--profile ops`) | 127.0.0.1:3000 |

## Console

Decisions: [ADR 0011](adr/0011-console.md). React + TypeScript + Vite in `console/`, built in a `node:24-alpine` Docker stage and served by FastAPI from `console/dist`. There is one origin, so no CORS. API types are generated from the app's OpenAPI schema (`make console-types`).

| Endpoint | Returns |
|---|---|
| `GET /v1/meta` | label, caveat, attribution, graph caption, tier counts, flag names, dataset and source-tree hashes |
| `GET /v1/buyers?q=&cursor=&limit=` | buyers by high-tier tender count; accent-insensitive name search |
| `GET /v1/tenders?buyer_id=&supplier_id=&tier=&cursor=&limit=` | tenders by rule score: redacted title, buyer, method, value, tier, top reasons, explanation source |
| `GET /v1/tenders/{ocid}` | tender facts, all 13 flags with status and evidence, bidders and awards by tax ID, explanation (re-validated) |
| `GET /v1/suppliers?tier=&cursor=&limit=` | suppliers with wins by rule score, by tax ID |
| `GET /v1/suppliers/{entity_id}` | score, reasons, graph facts (G02–G05), explanation, link to won tenders |
| `GET /v1/suppliers/{entity_id}/graph` | ego graph from SQL: focus, ≤ 15 buyers, ≤ 25 co-bidders (≤ 41 nodes) |

Lists use keyset cursors (`{items, next_cursor}`, limit ≤ 100). Read-only: `make fingerprints` is unchanged after the API runs.

## Live pipeline, review and watch

Decisions: [ADR 0012](adr/0012-live-pipeline.md). The evaluated database stays frozen. New DNCP releases flow into a separate `tenderwatch_live` database, which is rescored with the frozen 2024 model (`tenderwatch/live/frozen_model.json`).

```
n8n (cron / backfill webhook) ──POST /live/jobs──▶ api-live (TW_ENV=live) ──▶ tenderwatch_live
   │                                                  check (HEAD registry) → ingest → resolve
   │                                                  → flags → graph → score (frozen) → cards
   ├─ poll GET /live/jobs/{id}
   ├─ GET /live/cards/batch (≤ 5, text built and validated in Python) ──▶ Telegram ──▶ analyst
   │                                                  analyst opens 127.0.0.1:8011/review/<token>
   │                                                  POST /v1/review/<token> → reviews
   └─ daily: POST /live/jobs {watch} → POST /live/digest ──▶ Telegram
```

| Table (migration 0008, written only in live) | Holds |
|---|---|
| `live_sources` | watched registry files: ETag, Last-Modified, sha256, local path, checked/ingested times |
| `pipeline_jobs` | jobs (check, backfill, seed, watch) and digests: step, per-step counts and seconds, error, heartbeat |
| `review_cards` | one card per tender that reached the high tier: `baseline` (seeded, never sent), `pending`, `sent` |
| `reviews` | the analyst's decision (closer_look, not_concern, unsure), optional note, time |
| `sanction_watch` | debarments seen by the watch, the matched live entity, digested time |

Make targets: `live-freeze`, `live-init`, `live-run [YEAR=]`, `live-status`, `live-up`, `n8n-import`, `review-export`.

## Deploy and observability

Decisions: [ADR 0013](adr/0013-deploy-and-ops.md).

- `make bootstrap` (`scripts/bootstrap.py`) goes from a fresh clone to a demo database: hash-checked snapshot, migrations, ingest, consortium members, resolve, flags, graph, scores and template explanations. It ends with `scripts/fingerprints.py`, so a rebuild either matches the recorded results or says which table differs. It refuses `_live` databases and databases that already hold scores (unless `FORCE=1`).
- Both APIs expose `/metrics` (local and private callers only). Request metrics are labelled by route template, never the raw path. Database gauges are aggregate counts: tenders by tier and, in live mode, cards, decisions and the latest job per kind.
- `--profile ops` adds Prometheus (scraping `api` and `api-live`) and Grafana, with a provisioned datasource and the "TenderWatch" dashboard from `ops/`.
- `make readme-gif` captures `docs/media/demo.gif` with Playwright (dependency group `media`), with supplier identifiers blanked. `make readme-numbers` regenerates the README's numbers from `eval/reports/results.json`.
