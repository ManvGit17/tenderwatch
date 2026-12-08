# ADR 0012: Live pipeline, n8n intake, analyst review cards and daily watch

- Status: accepted (the scheduled-run and Telegram results are recorded in "Measured", below)
- Date: 2026-12-07
- Checks: `make ci`, `make fingerprints`, `make live-init`, `make live-status`, `make demo-check`, `make console-privacy`

## Context

The live pipeline has three goals:

1. Pull new DNCP releases on a schedule, with no manual step.
2. Put each tender that newly crosses the risk threshold in front of an analyst, as an actionable card.
3. Send a daily digest of new high-tier tenders, and of new debarments that match a supplier in the graph.

Three constraints shape the design:

- The evaluated 2024 database and its ten fingerprints must never change (ADR 0009).
- Nothing may assert guilt (ethics §1).
- No supplier identifier may leave the machine through an outside service.

The user decided three things before implementation:

- New data goes into a **separate live database**.
- Cards go to a **Telegram bot**.
- Cards carry **tender information only, with no supplier IDs**.

## Decision

1. **A separate live database, `tenderwatch_live`.** It sits in the same Postgres container, and migrations 0001–0008 run on it.
   - **Guard.** Every live entry point calls `require_live` in `tenderwatch/live/guard.py`. This covers the CLI, `scripts/live_init.py` and the live API. The guard refuses any database whose name does not end in `_live`, or that is the database `DATABASE_URL` names.
   - **Migrations.** Alembic's `env.py` picks the live URL when `TW_ENV=live`, so the live container never migrates the eval database.
   - **Pipeline functions.** The internal pipeline functions are unguarded, so the tests can run them on `tenderwatch_test`.
2. **Frozen model.** `score.run.rebuild(mode="live", frozen=…)` scores with fixed parameters instead of refitting them:
   - the 13 pre-registered weights (hash `28658b6f5bf02394`; `from_json` checks it);
   - the 2024 tier cut-offs for tenders and for suppliers (basis = wins);
   - the 2024 `mu_won` and `mu_bid`.

   `make live-freeze` exported these from the eval database into `tenderwatch/live/frozen_model.json`. It holds no identifiers. Live mode writes no anomaly score, because none was ever exposed (ethics §6). A "high" tier therefore means the same thing in 2025 as it did in 2024. Two tests cover it: on the synthetic ring, live mode with the frozen fit (round-tripped through JSON) reproduces the fit exactly, and the default modes are unchanged.
3. **Watched sources** (`tenderwatch/live/sources.py`). The pipeline watches `2025.jsonl.gz` and `2026.jsonl.gz` of OCP Data Registry publication 63, the same publisher and licence as the eval snapshot (CC BY 4.0).
   - **Polling.** Each run sends one `HEAD` per file through `PoliteClient`, at 1 request per second, with a generic User-Agent.
   - **Download.** A file is downloaded only when its ETag or Last-Modified changed, or when it was never ingested.
   - **Unchanged bytes.** If the bytes did not change, the file is not ingested again.
   - **Record.** Each download is recorded with its URL, sha256, size, date and licence in `eval/data/live-manifest.json`, kept apart from the eval manifest. The file itself goes to `data/live/`, which is git-ignored.
   - **Adapter.** `OcdsPathAdapter(key, path, sha256)` verifies the hash before reading.
   - **Backfill.** A manual backfill (`{"year": 2025}`) forces one watched year to be fetched again.
4. **The pipeline job** (`tenderwatch/live/pipeline.py`) runs these steps: check → ingest each new file → resolve → flags → graph → score (frozen) → cards.
   - Each step writes its counts and seconds to `pipeline_jobs` and refreshes a heartbeat. A job whose heartbeat stops for 15 minutes is marked failed.
   - Only one job runs at a time, enforced by a table lock.
   - Resolution uses the consortium members fetched during entity resolution. A new consortium stays a single entity until `make consortia` is run again.
   - **No explanation step.** The API builds the template explanation when it is read, and serves a stored model explanation only if it still validates (ADR 0011 §8), so there is nothing to precompute.
   - **Where it runs.** Jobs run in a thread of the live API (`api-live`), started by n8n with `POST /live/jobs`. The CLI (`make live-run`, `make live-init`) runs the same code.
5. **Cards** (`tenderwatch/live/cards.py`).
   - **Baseline.** At seeding, every high-tier tender gets a `baseline` card that is never sent.
   - **New cards.** After each job, every high-tier tender without a card gets a `pending` card. A card is created at most once per tender.
   - **Cap.** n8n fetches at most `REVIEW_CARDS_PER_RUN` (5) cards per run, highest score first. The rest wait, and the digest counts them.
   - **Text.** The card text is built in Python, not in n8n. It holds the label, the ocid, the redacted title, the buyer (a public body), the method, value, score and tier, the fired indicators by name, a note that innocent explanations exist for each, and the review link.
   - **Validator.** Before a card is handed over, a validator checks it for:
     - any identifier (`privacy.IDENTIFIER_PATTERN`) outside the ocid;
     - any supplier name of 10 or more characters, other than the buyer's own name;
     - any verdict word (`explain.validate.VERDICT`).

     If the check fails, the card is rebuilt without the title. If it still fails, a minimal card is sent. A test plants a supplier's tax ID, and a title containing the verdict stem "lavado de", and checks that the title is left off.
6. **Review links.** A link has the form `/review/<card id>.<expiry>.<signature>`, where the signature is an HMAC-SHA256 keyed by `REVIEW_SECRET` (in `.env`). It is valid for 14 days.
   - A tampered, expired or unknown token, or a baseline card, returns 404.
   - `GET` changes nothing.
   - `POST {decision, note ≤ 500}` stores the decision. A later decision overwrites the earlier one and its time is kept.
   - **The decision is about the indicators:** "Worth a closer look", "Not a concern" or "Unsure". The page asks whether the indicators deserve a closer look and says this is not a judgement about whether anyone did anything wrong. No "confirm" choice exists.
   - **Labelled set.** `make review-export` writes the private `data/reports/review-labels.csv` (ocid, decision, time, score, tier and flag ids; no note text). It is kept apart from the eval labels and is **never used to tune weights** without a new, pre-registered protocol.
7. **Watch** (`tenderwatch/live/watch.py`).
   - **Parser.** The DNCP sanctions parser moved to `tenderwatch/sources/dncp_sanctions.py`, so production code never imports `eval`. `eval` re-exports it unchanged, and its tests pass.
   - **Fetching.** The site's default order is newest start date first; on 2026-12-07 there were 1,887 INHA results. The watch requests debarments (INHA) only, reads page by page at 1 request per second, and stops at the first page with nothing new, or after 5 pages.
   - **Storage.** Results are stored in `sanction_watch` and matched by RUC to a supplier, and through it to a live entity. They are never written to `data/raw/dncp_sanctions.csv`, the weights or the tiers; a test checks that the eval file is untouched.
   - **Digest.** `POST /live/digest` holds the label, the number of new high-tier tenders since the last digest, the top 5 of them (ocid, redacted title, buyer, method, score, indicators), the number of cards waiting, and the number of new, non-revoked debarment matches. It holds no tax ID. It links to the local `/watch` page, which lists matches by tax ID (persons masked) with the caveat that a debarment is a public administrative record and says nothing about any tender.
8. **API.**
   - **Live mode.** When `TW_ENV=live`, the same image serves the live database and mounts `tenderwatch/api/live.py`:
     - `/live/*`: jobs, the card batch, mark-sent and the digest. These routes are hidden from the schema and refused unless the caller has a loopback or private address.
     - `/v1/review/{token}`: GET and POST.
     - `/v1/watch/debarments`.
   - **Eval mode.** The eval API mounts none of them. A test checks this.
   - **Meta and schema.** `/v1/meta` gains `environment` and `dataset`. `openapi.json` is now exported from the live app, which serves the eval routes plus review and watch. The drift test is unchanged.
   - **Console.** The console adds `/review/:token` (three buttons and a note), `/watch`, and a "LIVE data, rescored with the frozen 2024 model" badge.
9. **n8n** (`n8n/*.json`, `n8n/README.md`). The image is `n8nio/n8n:2.50.8`. It is under the Sustainable Use License (fair-code, not OSI), which allows self-hosted internal use. It is bound to 127.0.0.1:5678 and stores its data in SQLite in the `n8n_data` volume.
   - **Workflows.** `ingest.json` runs on a cron or a backfill webhook. It starts a job, polls every 30 s, and then calls `review.json` (or reports a failure). `review.json` sends at most 5 card texts and marks each one sent. `watch.json` starts the watch job and sends the digest.
   - **No secrets in the JSON.** The workflows hold only `{id, name}` placeholders for the credential "TenderWatch Telegram", no bot token, no chat id, and no URL except `http://api-live:8000`. The chat id comes back from the API, so n8n keeps `N8N_BLOCK_ENV_ACCESS_IN_NODE=true`. `make n8n-import` fills in the credential id (read from `n8n export:credentials`, id only) and the crons from `.env`. `tests/test_n8n_workflows.py` checks all of this.
   - **Telegram settings.** Telegram nodes use HTML parse mode, link previews off and no n8n attribution.
10. **Compose.** Under `--profile n8n`:
    - **`api-live`** on 127.0.0.1:8011, with a 1.5 GB cap. 8001 was taken by another project's container on 2026-12-07.
    - **`n8n`**, with a 1 GB cap and `NODE_OPTIONS=--max-old-space-size=640`. Under the planned 512 MB cap, n8n 2.50.8 ran out of JavaScript heap at start-up: Node had sized it at about 256 MB.

    The default `make up` still starts only Postgres and the eval API.

## Measured (2026-12-07)

- **Seeding** (`make live-init`, host process): the 2024 snapshot was ingested, resolved, flagged, graphed and scored with the frozen model in 116 s, with a peak of 383 MiB. An earlier run on the same machine took 81 s.
- **Tiers:** 12,470 tenders; 547 high, 1,911 elevated, 2,080 low coverage and 7,932 other, all marked as baseline. The live scores and tiers equal the eval database's: **0 of 12,470 differ**.
- **Graph in the live database:** 10,786 processes, 4,733 entities, 38,082 co-bid edges, 5,437 pairs, 34 G05 consortia and 0 G02 clusters, the same as the eval database.
- **Idle memory** (`docker stats`): n8n 606 MiB of 1 GiB; `api-live` 152 MiB of 1.5 GiB; eval API 83 MiB; Postgres 218 MiB.
- **Eval fingerprints** (`make fingerprints`) after `api-live` and n8n started: all ten unchanged, and the weights hash is `28658b6f5bf02394`.

## Measured (2026-12-07/08): scheduled run, cards, decision, watch

- **Scheduled ingest** (job 2, started by the n8n schedule with no manual step, 6 min 5 s):
  - check: 217.7 s; new files 2025 and 2026;
  - ingest: 2025 had 10,876 processes inserted in 64.1 s, and 2026 had 5,382 in 40.2 s, with 0 failed;
  - resolve: 7,461 entities in 1.9 s;
  - flags: 258,552 rows in 12.9 s;
  - graph: 25,492 processes, 7,352 entities, 78,711 edges, 16,350 pairs, 91 G03 pairs, 453 G04 entities, 40 G05 consortia and 0 G02 clusters, in 18.2 s;
  - score: 1,230 high, 4,709 elevated, 3,961 low coverage and 18,828 other, in 10.5 s;
  - cards: 761 new.
  
  `api-live` peaked at 511 MiB of its 1.5 GiB cap.
- **Next scheduled run** (job 3): two HEAD requests, no new files, 1.5 s. It sent the 5 highest-scoring cards to Telegram and marked them sent; 756 wait.
- **Decision (Checkpoint B):** a card's link opened the review page on this PC, and one decision, "Worth a closer look", was stored and exported (`make review-export`: 1 decision). A link opened on a phone cannot reach 127.0.0.1, so it records nothing; this is the localhost-only security model working as intended.
- **Watch** (job 4, started by the schedule): 5 pages, the cap on a first run when nothing has been seen yet; 50 new debarments, of which 20 match a supplier in the live graph; 6.5 s. Digest (job 5): 761 new high-tier tenders, 756 cards waiting, 20 matched debarments; sent to Telegram.
- **n8n operating notes:**
  - Import a called sub-workflow before its caller, or publishing the caller fails.
  - Give each import a fresh `versionId`, or n8n keeps the old version.
  - Remove the root-owned import folder before copying.
  - `n8n execute` cannot start a schedule-triggered workflow, so test runs use a temporary 5-minute cron.
  - Never restart n8n while an execution is in flight: a restart during the first run dropped its review step, and that run's cards went out with the next run.
  - A schedule tick while a job is running gets 409 "busy" and shows as a failed execution in n8n. That is expected.

## Consequences

- A new registry release is fetched, ingested and rescored on a schedule, and only tenders that newly reach the high tier produce cards: at most 5 per run, each tender-only and validated.
- **Limitations:**
  - Flag thresholds that are calibrated on the data recalibrate in the live database as new years arrive: T02's percentiles by procedure type, and T05 and T09's buyer history. Only the weights, the cut-offs and the mus are frozen.
  - New consortia are not resolved until `make consortia` runs.
  - The security model is localhost only: the review link is the only credential. A public deployment needs real authentication.
- Telegram, an outside service, receives public, tender-level data only.
- The source-tree hash changes with the live pipeline. `make eval` was not run.
