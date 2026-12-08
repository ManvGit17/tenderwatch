# TenderWatch

**Corruption-risk indicators for public procurement, built on open contracting data.**

TenderWatch ingests tenders, bids and awards published in the [Open Contracting Data Standard](https://standard.open-contracting.org/) (OCDS), builds a buyer–supplier graph, runs published procurement red flags and graph-based collusion indicators over it, and ranks tenders and suppliers for analyst review — with the evidence behind every score.

> **A red flag is a reason to look, not a verdict.** TenderWatch ranks tenders and suppliers by risk indicators for human review. It never asserts that any person or firm is corrupt, and it never shows natural-person suppliers by name. See [docs/ethics.md](docs/ethics.md).

## What it does

- **Ingestion and data model:** DNCP 2024 loads into Postgres, counts match the source, and re-ingesting changes nothing ([ADR 0004](docs/adr/0004-relational-model-and-idempotent-ingest.md)).
- **Entity resolution:** suppliers resolve into entities conservatively. A merge needs independent evidence (tax ID, or a consortium's member RUCs); name similarity is recorded as a relation for review, never a merge ([ADR 0005](docs/adr/0005-entity-resolution.md), [results](docs/entity-resolution.md)).
- **Per-tender red flags:** nine flags (T01–T09) mark every tender as fired, clear or not evaluable, with legal thresholds sourced from Paraguayan law and the rest calibrated on the data ([ADR 0006](docs/adr/0006-per-tender-flags.md), [run summary](docs/flags-run.md), [raw-JSON spot-check](docs/flags-spotcheck.md)).
- **Graph and collusion indicators:** a co-bidding graph over resolved entities gives win concentration per buyer (G01), bid-rotation tests against a 1,000-permutation null model (G02), consistent-loser pairs scored by their chance probability (G03), buyer exclusivity (G04) and consortium-vs-member bidding (G05). Groups are ranked with the numbers behind each rank, a planted synthetic ring is detected end to end, and the co-bidder query matches an independent SQL query ([ADR 0007](docs/adr/0007-graph-indicators.md), [run summary](docs/graph-run.md), [query check](docs/graph-cobidders-check.md)). Natural persons appear only as masked ids.
- **Scoring, evaluation and explanations:** a risk score with calibration, an evaluation on a sealed holdout, and an LLM explainer whose every output is validated against the evidence (ADRs [0008](docs/adr/0008-scoring-and-calibration.md)–[0010](docs/adr/0010-llm-explainer.md), [evaluation report](eval/reports/report.md)).
- **Console:** a read-only `/v1` API with keyset pagination and a React console. You pick a buyer, see its riskiest tenders, open one to see all 13 indicators, the bidders and a re-validated explanation, then open a supplier and its graph of buyers and co-bidders. Every screen says these are risk indicators, not findings of wrongdoing. Firms are shown by tax ID only, persons and foreign suppliers are masked, and names in titles are withheld ([ADR 0011](docs/adr/0011-console.md)).
- **Live pipeline:** new DNCP releases go into a separate database, scored with the frozen 2024 model, with n8n workflows for ingestion, analyst review cards and a daily watch ([ADR 0012](docs/adr/0012-live-pipeline.md), [n8n/](n8n/README.md)).

Design decisions are recorded in [docs/adr/](docs/adr/); the architecture is in [docs/architecture.md](docs/architecture.md).

## Data

Primary dataset: public procurement data of Paraguay's **Dirección Nacional de Contrataciones Públicas (DNCP)**, published as OCDS and licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Source: <https://www.contrataciones.gov.py/datos>, retrieved via the [OCP Data Registry](https://data.open-contracting.org/en/publication/63). TenderWatch transforms this data (normalisation, entity resolution, derived indicators); DNCP does not endorse this project.

Why Paraguay: it is openly licensed, lists every bidder (not only winners) and identifies suppliers by tax ID — see [ADR 0001](docs/adr/0001-data-source-dncp.md). Indian sources (OCDS feeds for Assam and Himachal Pradesh, GeM, CPPP) currently lack bidder-level open data and are listed as future adapters.

Raw data is never committed. `eval/data/manifest.json` records each download's URL and sha256.

## Quick start

Needs Docker, [uv](https://docs.astral.sh/uv/), Node 24 (for the console) and GNU Make (on Windows, run `make` from Git Bash).

```sh
cp .env.example .env   # then set POSTGRES_PASSWORD and the matching password in the URLs
make sync        # install the pinned Python environment
make sample      # download the DNCP 2024 snapshot and record its hash
make up          # Postgres on 127.0.0.1:5433 + API on 127.0.0.1:8000
make migrate     # create the schema (alembic upgrade head)
make ingest      # load the snapshot (~1.5 min); re-running it changes nothing
make reconcile   # check DB counts against an independent recount (docs/ingest-reconciliation.md)
make test-db     # create tenderwatch_test for the DB tests
make consortia   # consortium member RUCs from DNCP's public pages (~25 min, 1 req/s)
make resolve     # rebuild entities + relations (deterministic)
make entities-check  # score against eval/entities/labelled_pairs.csv
make flags       # per-tender red flags into tender_flags
make flags-report    # docs/flags-run.md
make flags-spotcheck # recompute sampled flags from raw JSON
make graph       # co-bidding graph + indicators G01-G05 into graph_* tables (~20 s)
make graph-report    # docs/graph-run.md (aggregate) + data/reports/graph-run.md (analyst, not committed)
make graph-verify    # co-bidder query vs SQL (docs/ + data/reports/ versions)
make cobidders ENTITY=<id>  # one entity's co-bidders (persons masked)
make demo        # rebuild the stack, print the 3-minute walkthrough, open the console
make demo-check  # request every demo link (HTTP 200 + label)
make console-dev # Vite dev server on 127.0.0.1:5173 (needs the API on :8000)
make ci          # ruff + mypy + pytest + console typecheck, vitest and build
```

Evaluation data:

```sh
make profile     # docs/data-profile.md
make groundtruth # sanctions register (~30 min) + complaints + coverage
make coverage    # re-run only the label join (docs/groundtruth-coverage.md)
```

The console is at <http://127.0.0.1:8000/> and the API's interactive docs at <http://127.0.0.1:8000/docs>; `make ingest-api` starts the same ingest over HTTP.

Live pipeline (optional, about 1.7 GB more memory; Telegram setup in [n8n/README.md](n8n/README.md)):

```sh
make live-init     # create tenderwatch_live, seed it with 2024, score with the frozen model
make live-up       # api-live on 127.0.0.1:8011 + n8n on 127.0.0.1:5678 (--profile n8n)
make n8n-import    # import and publish the three workflows (no credentials in the JSON)
make live-status   # last jobs, sources and card counts
make review-export # analyst decisions to data/reports/review-labels.csv (private)
```

## Licence

Code: [Apache-2.0](LICENSE). Data: © DNCP Paraguay, CC BY 4.0.
