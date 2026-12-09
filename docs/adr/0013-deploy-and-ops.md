# ADR 0013: Deploy, one-command bootstrap, metrics and Grafana, README media

- Status: accepted, 2026-12-08
- Phase: 10 (deploy, docs, polish)

## Context

PLAN.md asks for four things:
- the whole stack in Compose, with one documented command to a working demo from a seeded dataset snapshot;
- a README with a GIF, the architecture diagram, a numbers table, prior art, ethics and "run in 5 commands";
- a blog post;
- Prometheus and Grafana behind `--profile ops`.

**Constraints:**
- Public documents are aggregate only.
- The ten recorded fingerprints and the weights hash must not change, and `make eval` is not run again.
- Raw data is not committed.
- The default `make up` stays small.

## Decision

1. **`make bootstrap` rebuilds from public inputs and proves it.** `scripts/bootstrap.py` runs these steps in order:
   - creates the target database if missing;
   - migrates;
   - verifies or downloads the 2024 snapshot, refusing a file whose sha256 differs from `eval/data/manifest.json`;
   - ingests;
   - reuses or politely fetches the consortium member tax IDs (also hash-checked);
   - runs resolve, flags, graph, both score modes and the template explanations;
   - runs `scripts/fingerprints.py`.

   **Guards:**
   - It refuses any `_live` database.
   - It refuses a database that already holds scores, unless `--force`, so it cannot overwrite the evaluated database by accident.
   - No "seeded snapshot" is distributed. The snapshot *is* the public registry file plus its hash, and the database is rebuilt from it. A database dump would redistribute natural persons' names, which the project never shows.

   **Why it can reproduce the fingerprints:** the weights depend only on flag fire rates (`score/weights.py`), the anomaly model is seeded, and nothing reads a label. Explanations fall back to templates, so no LLM is needed.
2. **`/metrics` on both APIs**, through `prometheus-client` 0.26.0.
   - **Label policy:** requests are labelled by the matched **route template** (`/v1/review/{token}`), never the raw path. The SPA catch-all is `console`, anything unmatched is `unmatched`, and `/metrics` itself is not counted.
   - Database gauges are aggregate counts read at scrape time: tenders by tier and, in live mode, cards by status, decisions, and the latest job's status, finish time and step seconds. Source keys are folded into their step, so the label set stays small.
   - `/metrics` uses the same local-only rule as `/live` (`api/access.py`): loopback and private networks only.
3. **`--profile ops`:**
   - **Prometheus** `v3.16.0`: 15 s scrape of `api` and `api-live`, 7-day or 256 MB retention.
   - **Grafana** `13.3.3`: admin password from `.env`, anonymous access, sign-up, analytics and the news feed off.
   - Both bind to 127.0.0.1. The datasource and the one dashboard (11 panels) are provisioned from `ops/`, read-only. `tests/test_ops_config.py` checks that `ops/` holds no credential and that both images are pinned, profiled and bound to localhost.
4. **README GIF by scripted capture** (`make readme-gif`, `scripts/readme_gif.py`).
   - **Tooling:** Playwright 1.65.3 and Pillow 13.0.0 in a dev-only dependency group, `media`. They are not in the API image or CI's environment; mypy treats them as `Any` everywhere, so local and CI results agree.
   - **The path:** the same demo path as `make demo`.
   - **Redaction:** the console shows firms by tax ID and persons by masked ids, for analysts. The README is public, so the capture browser rewrites every `/v1` response and the page's text to blank those labels. Response rewriting is needed because the graph labels are drawn on a canvas and the DOM pass alone cannot reach them.
   - **Checks before writing:** every frame's text and every rewritten response is checked for every known supplier name, every natural-person RUC and `IDENTIFIER_PATTERN`, and every frame must carry the risk label. One hit aborts.
5. **README numbers are generated.** `scripts/readme_numbers.py` renders the block between `<!-- numbers:start/end -->` from `eval/reports/results.json`, reusing `eval/report.py`'s headline and interval formatting. `tests/test_readme_numbers.py` fails if the README differs. Reading `results.json` is not a holdout read. The README is now inside `tests/test_public_docs.py`'s identifier scan.
6. **Blog post** at `docs/blog/`: aggregate only, every number linked to its generated report.
   - The PLAN's working title began "Finding rigged tenders"; it was changed to "Screening tenders for bid-rigging risk", because ethics §1 bars "rigged" as a verdict.
7. **Stretch goals skipped** (the user's decision): a Neo4j export and a second publisher adapter. Both are listed as future work in the README.
8. **Correction:** `docs/prior-art.md` said the evaluation used a Cardinal baseline. No Cardinal run exists, so the table and "What TenderWatch adds" now say so, and list the baselines actually used.

## Measured (2026-12-08, dev box)

- **Fresh bootstrap** into a throwaway database (`tenderwatch_repro`, dropped afterwards), with the snapshot and consortium file already on disk: **151 s**, and **all ten fingerprints and the weights hash matched**.

  | Step | Seconds |
  |---|---|
  | ingest | 83.4 |
  | resolve | 3.6 |
  | flags | 10.8 |
  | graph | 9.9 |
  | score | 20.8 |
  | template explanations | 12.1 |
- **Forced rerun** on the same database: 104 s, all matched. Peak private memory of the largest process, by step, measured with a Windows job object over the whole process tree (the venv's `python.exe` is a launcher):

  | Step | Peak private memory |
  |---|---|
  | ingest | 274 MiB |
  | flags | 134 MiB |
  | graph | 112 MiB |
  | score | **1,640 MiB** (isolation forest; host process, not a container) |
- **Idle memory** (`docker stats`):

  | Service | Memory | Cap |
  |---|---|---|
  | Prometheus | 39 MiB | 256 MiB |
  | Grafana | 278 MiB | 384 MiB |
  | eval API with `/metrics` | 92 MiB | 384 MiB |
  | `api-live` | 153 MiB | 1.5 GiB |

  Grafana sat at 243 MiB under a 256 MiB cap, so the cap was raised to 384 MiB.
- **Prometheus** reported `api`, `api-live` and itself as up. Grafana's provisioned dashboard loaded, and its tier, request-rate and step-time queries returned data.
- **Grafana screenshot** for the README (`make grafana-shot`, `scripts/grafana_shot.py`): a visible browser window waits for the user to sign in, so neither the script nor the assistant handles the password. It checks the page text against `IDENTIFIER_PATTERN` and saves a full-page PNG (168 KiB). Grafana's sign-in moves on by client-side routing, so the script polls the location instead of waiting for a page load.
- **README GIF:** 6 frames, 0.45 MiB. The checks found 0 supplier names, 0 person tax IDs, and 0 identifiers left after redaction across the frames and 10 rewritten API responses; the risk label was on every frame.
- **Eval database:** `make fingerprints` all match; `make demo-check` and `make console-privacy` pass. `make eval` was not run.

## Consequences

- A fresh clone gets to a working console with `cp .env.example .env`, `make bootstrap` and `make demo`, and the bootstrap itself shows whether the rebuild matches the recorded results.
- If the registry ever republishes the 2024 file with different bytes, bootstrap stops with a clear message instead of producing different numbers silently.
- The score step's 1.6 GiB peak is a host-side cost. It does not affect the Docker memory budget, but a small machine needs that much free memory.
- `/metrics`, like `/live`, relies on network position for access. A public deployment needs real authentication in front of both.
