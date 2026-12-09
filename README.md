# TenderWatch

**Corruption-risk indicators for public procurement, built on open contracting data.**

TenderWatch ingests tenders, bids and awards published in the [Open Contracting Data Standard](https://standard.open-contracting.org/) (OCDS), builds a buyer–supplier graph, runs published procurement red flags and graph-based collusion indicators over it, and ranks tenders and suppliers for analyst review — with the evidence behind every score.

> **A red flag is a reason to look, not a verdict.** TenderWatch ranks tenders and suppliers by risk indicators for human review. It never asserts that any person or firm is corrupt, and it never shows natural-person suppliers by name. See [docs/ethics.md](docs/ethics.md).

![Console walkthrough: buyers, a buyer's riskiest tenders, one tender's indicators and bidders, then the winning supplier's graph of buyers and co-bidders](docs/media/demo.gif)

*The console flow: buyer → ranked tenders → tender → supplier graph. Supplier identifiers are blanked in this public GIF; the console itself shows firms by tax ID and persons only as masked ids. Recorded with `make readme-gif`.*

## What it does

- **Ingestion and data model:** DNCP 2024 loads into Postgres, counts match the source, and re-ingesting changes nothing ([ADR 0004](docs/adr/0004-relational-model-and-idempotent-ingest.md)).
- **Entity resolution:** suppliers resolve into entities conservatively. A merge needs independent evidence (tax ID, or a consortium's member RUCs); name similarity is recorded as a relation for review, never a merge ([ADR 0005](docs/adr/0005-entity-resolution.md), [results](docs/entity-resolution.md)).
- **Per-tender red flags:** nine flags (T01–T09) mark every tender as fired, clear or not evaluable, with legal thresholds sourced from Paraguayan law and the rest calibrated on the data ([ADR 0006](docs/adr/0006-per-tender-flags.md), [run summary](docs/flags-run.md), [raw-JSON spot-check](docs/flags-spotcheck.md)).
- **Graph and collusion indicators:** a co-bidding graph over resolved entities gives win concentration per buyer (G01), bid-rotation tests against a 1,000-permutation null model (G02), consistent-loser pairs scored by their chance probability (G03), buyer exclusivity (G04) and consortium-vs-member bidding (G05). Groups are ranked with the numbers behind each rank, a planted synthetic ring is detected end to end, and the co-bidder query matches an independent SQL query ([ADR 0007](docs/adr/0007-graph-indicators.md), [run summary](docs/graph-run.md), [query check](docs/graph-cobidders-check.md)). Natural persons appear only as masked ids.
- **Scoring, evaluation and explanations:** a risk score with calibration, an evaluation on a sealed holdout, and an LLM explainer whose every output is validated against the evidence (ADRs [0008](docs/adr/0008-scoring-and-calibration.md)–[0010](docs/adr/0010-llm-explainer.md), [evaluation report](eval/reports/report.md)).
- **Console:** a read-only `/v1` API with keyset pagination and a React console. You pick a buyer, see its riskiest tenders, open one to see all 13 indicators, the bidders and a re-validated explanation, then open a supplier and its graph of buyers and co-bidders. Every screen says these are risk indicators, not findings of wrongdoing. Firms are shown by tax ID only, persons and foreign suppliers are masked, and names in titles are withheld ([ADR 0011](docs/adr/0011-console.md)).
- **Live pipeline:** new DNCP releases go into a separate database, scored with the frozen 2024 model, with n8n workflows for ingestion, analyst review cards and a daily watch ([ADR 0012](docs/adr/0012-live-pipeline.md), [n8n/](n8n/README.md)).
- **Deploy and ops:** `make bootstrap` goes from a fresh clone to a demo database and checks that it reproduces the recorded fingerprints; Prometheus and Grafana run behind `--profile ops` ([ADR 0013](docs/adr/0013-deploy-and-ops.md)).

## Architecture

```mermaid
flowchart LR
  REG[OCP Data Registry<br/>DNCP OCDS, CC BY 4.0] --> ING[ingest<br/>idempotent, hash-checked]
  ING --> PG[(Postgres)]
  PG --> ER[entity resolution<br/>tax ID first, consortia]
  ER --> FL[per-tender flags<br/>T01–T09]
  ER --> GR[graph indicators<br/>G01–G05, networkx]
  FL --> SC[risk score<br/>pre-registered weights, tiers]
  GR --> SC
  SC --> EX[explainer<br/>template or local LLM, validated]
  SC --> API[FastAPI /v1]
  EX --> API
  API --> UI[React console]
  SC -.-> EV[evaluation<br/>sealed holdout vs debarments]
  subgraph live["--profile n8n"]
    N8N[n8n schedules] --> LIVE[live API<br/>frozen 2024 model]
    LIVE --> TG[review cards and digest<br/>Telegram]
  end
  subgraph ops["--profile ops"]
    PROM[Prometheus] --> GF[Grafana]
  end
  API -.-> PROM
  LIVE -.-> PROM
```

More detail, including the data model and memory budget: [docs/architecture.md](docs/architecture.md).

## The numbers

<!-- numbers:start -->
**Headline.** On DNCP Paraguay 2024 (sealed holdout: 2,047 suppliers with wins, 61 debarred later), TenderWatch's weighted-rule risk score did not rank later-debarred suppliers above chance: lift in the top 10% was 0.65 (95% interval 0.00 to 1.29; 1.00 = chance).

Suppliers with wins on the sealed holdout (2,047 units, 61 later debarred, base rate 0.030); 95% cluster-bootstrap intervals:

| Score | AUC | PR-AUC | Lift, top 10% | Recall, top 10% |
|---|---|---|---|---|
| Weighted rules (TenderWatch) | 0.42 (0.35 to 0.48) | 0.025 (0.018 to 0.035) | 0.65 (0.00 to 1.29) | 0.07 (0.00 to 0.13) |
| Anomaly (isolation forest) | 0.70 (0.63 to 0.75) | 0.102 (0.049 to 0.173) | 2.28 (1.30 to 3.43) | 0.23 (0.13 to 0.34) |
| Won-tender count (exposure baseline, post hoc) | 0.70 (0.63 to 0.76) | 0.059 (0.041 to 0.090) | 2.63 (1.53 to 3.69) | 0.26 (0.15 to 0.37) |
| Equal-weight flags (CRI-style baseline) | 0.40 (0.33 to 0.47) | 0.024 (0.018 to 0.033) | 1.08 (0.36 to 1.85) | 0.11 (0.04 to 0.19) |
| Single bidder only (baseline) | 0.31 (0.24 to 0.39) | 0.020 (0.016 to 0.028) | 0.49 (0.00 to 1.14) | 0.05 (0.00 to 0.11) |
| Random | 0.50 | 0.030 | 1.00 | 0.10 |

What this says:

- The pre-registered weighted-rule score did **not** beat chance against later debarment, and neither did the single-bidder and equal-weight baselines.
- The isolation-forest anomaly score did rank debarred suppliers higher, but so does simply counting how many tenders a supplier won; the paired difference between the two is -0.34 (-1.60 to 1.01) in top-10% lift, an interval that includes 0, so the anomaly score's lift cannot be told apart from exposure.
- On tenders (5,447 on the holdout, 328 positive), the rule score's top-10% lift was 0.67 (0.35 to 0.99).
- Debarment is a lagging, incomplete label that mostly records non-performance or false documents, not collusion, so these numbers bound what the label can show; they do not measure whether flagged tenders deserved review.

Source: [eval/reports/report.md](eval/reports/report.md) (`make eval`, protocol [ADR 0009](docs/adr/0009-evaluation-protocol.md)); weights `28658b6f5bf02394`, source tree `f9ca57baa76419e8`, 1,000 bootstrap draws.
<!-- numbers:end -->

## Prior art

| Work | What it does | How TenderWatch relates |
|---|---|---|
| OCP, *Red Flags in Public Procurement* (2024) | A catalogue of red flags mapped to OCDS fields | Flag definitions and codes follow it where they match ([docs/redflags.md](docs/redflags.md)) |
| Fazekas, Tóth & King (2016), Corruption Risk Index | Single bidding as the outcome, process flags validated by regression | The equal-weight "CRI-style" baseline in the evaluation |
| OCP Cardinal | Computes 11 OCP red flags on OCDS data | Closest tool; a Cardinal baseline was planned but not run |
| opentender.eu / DIGIWHIST | EU-wide tender data with integrity indicators | Reference for indicators at scale |
| Bid-rigging screens (e.g. Imhof et al. 2018) | Statistical screens on bid price distributions | Limited here: losing-bid prices exist for only ~7% of processes |

What TenderWatch adds: graph-based collusion indicators across tenders, a pre-registered evaluation against an exact-match label (DNCP debarments joined on tax ID), an operational review loop, and privacy by design for a market where half the bidders are natural persons. Full comparison: [docs/prior-art.md](docs/prior-art.md).

## Ethics

TenderWatch flags risk, never guilt. Every screen, report, card and explanation says these are risk indicators for analyst review, not findings of wrongdoing, and lists innocent explanations for each indicator. Published documents are aggregate only. Natural-person suppliers are never shown by name. The LLM explainer receives no identifiers, names or titles, and every output it produces is validated before it is stored. Analyst decisions answer "do these indicators deserve a closer look?", never "is this corrupt?". The full statement, including data licences and what is stored, is [docs/ethics.md](docs/ethics.md).

## Run it in 5 commands

Needs Docker, [uv](https://docs.astral.sh/uv/), Node 24 and GNU Make (on Windows, run `make` from Git Bash).

```sh
cp .env.example .env   # 1. then set POSTGRES_PASSWORD (and the same password in the URLs) and MASK_SALT
make bootstrap         # 2. data, migrations, pipeline, fingerprint check
make demo              # 3. build and start the stack, print the 3-minute walkthrough
open http://127.0.0.1:8000/   # 4. the console (Windows: start, Linux: xdg-open)
make demo-check        # 5. every demo link answers 200 with the risk label
```

`make bootstrap` downloads the DNCP 2024 snapshot (185 MB) and refuses it unless its sha256 matches [eval/data/manifest.json](eval/data/manifest.json). It then fetches consortium member tax IDs from DNCP's public pages at 1 request per second if they are not already present. The pipeline runs and the ten recorded fingerprints are checked. On the dev box, rebuilding a fresh database from the downloaded files took 151 s, and all ten fingerprints and the weights hash matched (ADR 0013). It needs no labels and no LLM: explanations fall back to templates.

<details>
<summary>All the steps, one by one</summary>

```sh
make sync        # install the pinned Python environment
make up          # Postgres on 127.0.0.1:5433 + API on 127.0.0.1:8000
make migrate     # create the schema (alembic upgrade head)
make sample      # download the DNCP 2024 snapshot and record its hash
make ingest      # load the snapshot; re-running it changes nothing
make reconcile   # check DB counts against an independent recount
make consortia   # consortium member RUCs from DNCP's public pages (1 req/s)
make resolve     # entities + relations (deterministic)
make flags       # per-tender red flags
make graph       # co-bidding graph + indicators G01–G05
make score       # rule and anomaly scores
make explain-template  # template explanations for every high-tier unit
make fingerprints      # the ten recorded fingerprints and the weights hash
make ci          # ruff + mypy + pytest + console typecheck, vitest and build
```

Evaluation data and reports: `make groundtruth` (sanctions register and complaints), `make profile`, `make flags-report`, `make graph-report`, `make score-report`. `make eval` reads the sealed holdout and logs every read in `eval/reports/unseal-log.json`.

</details>

### Live pipeline (optional, `--profile n8n`)

About 1.7 GB more memory; Telegram setup in [n8n/README.md](n8n/README.md).

```sh
make live-init     # create tenderwatch_live, seed it with 2024, score with the frozen model
make live-up       # api-live on 127.0.0.1:8011 + n8n on 127.0.0.1:5678
make n8n-import    # import and publish the three workflows (no credentials in the JSON)
make live-status   # last jobs, sources and card counts
make review-export # analyst decisions to data/reports/review-labels.csv (private)
```

### Observability (optional, `--profile ops`)

```sh
docker compose --profile ops up -d --wait   # Prometheus on 127.0.0.1:9090, Grafana on 127.0.0.1:3000
```

Grafana's admin password comes from `GRAFANA_ADMIN_PASSWORD` in `.env`. The provisioned "TenderWatch" dashboard shows request rates and latency by route, tenders by risk tier, and, when the live profile runs, cards, decisions and pipeline step times. Metrics are labelled by route template, so no token, ocid or tax ID becomes a label.

![Grafana dashboard: scrape targets and database up, tenders by risk tier for the eval and live databases, request rate and p95 latency by route, no 5xx responses, live review cards (547 baseline, 756 pending, 5 sent), one analyst decision, and seconds per step of the latest live jobs](docs/media/grafana-dashboard.png)

*The provisioned dashboard on the dev box, 2026-12-08: aggregate counts and route templates only. Captured with `make grafana-shot`, which opens a window for you to sign in and never handles the password.*

## Design decisions

| ADR | Decision |
|---|---|
| [0001](docs/adr/0001-data-source-dncp.md) | Primary data source: Paraguay DNCP (OCDS) |
| [0002](docs/adr/0002-slimmed-stack.md) | Slimmed default stack |
| [0003](docs/adr/0003-ground-truth.md) | Ground truth: DNCP debarments, joined on RUC |
| [0004](docs/adr/0004-relational-model-and-idempotent-ingest.md) | Relational model and idempotent ingest |
| [0005](docs/adr/0005-entity-resolution.md) | Entity resolution: merge only on independent evidence |
| [0006](docs/adr/0006-per-tender-flags.md) | Per-tender flags: tri-state results, sourced or calibrated thresholds |
| [0007](docs/adr/0007-graph-indicators.md) | Graph indicators: entity nodes, chance-corrected tests, bounded groups, masking |
| [0008](docs/adr/0008-scoring-and-calibration.md) | Scoring: label-free scores, tiered weights, sealed holdout |
| [0009](docs/adr/0009-evaluation-protocol.md) | Evaluation protocol: pre-registered primary metric, one recorded unseal |
| [0010](docs/adr/0010-llm-explainer.md) | LLM explainer: identifier-free evidence, constrained output, deterministic validator |
| [0011](docs/adr/0011-console.md) | Console: read-only `/v1` API, tax-ID-only display, one origin |
| [0012](docs/adr/0012-live-pipeline.md) | Live pipeline, n8n intake, analyst review cards and daily watch |
| [0013](docs/adr/0013-deploy-and-ops.md) | Deploy, one-command bootstrap, metrics and Grafana, README media |

The write-up: [Screening tenders for bid-rigging risk in open data](docs/blog/screening-tenders-for-bid-rigging-risk.md).

## Data

Primary dataset: public procurement data of Paraguay's **Dirección Nacional de Contrataciones Públicas (DNCP)**, published as OCDS and licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Source: <https://www.contrataciones.gov.py/datos>, retrieved via the [OCP Data Registry](https://data.open-contracting.org/en/publication/63). TenderWatch transforms this data (normalisation, entity resolution, derived indicators); DNCP does not endorse this project.

Why Paraguay: it is openly licensed, lists every bidder (not only winners) and identifies suppliers by tax ID; see [ADR 0001](docs/adr/0001-data-source-dncp.md). Indian sources (OCDS feeds for Assam and Himachal Pradesh, GeM, CPPP) currently lack bidder-level open data and are listed as future adapters, along with a Neo4j export.

Raw data is never committed. `eval/data/manifest.json` records each download's URL, sha256 and licence.

## Licence

Code: [Apache-2.0](LICENSE). Data: © DNCP Paraguay, CC BY 4.0.
