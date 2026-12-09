# TenderWatch. POSIX-only recipes: on Windows run `make` from Git Bash.
SHELL := sh
.DEFAULT_GOAL := help
UV ?= uv
RUN := $(UV) run
SOURCE ?= dncp-ocds-2024
LIMIT_T ?= 40
LIMIT_E ?= 20
MODEL ?=
UNLOAD ?=
NPM ?= npm
CONSOLE := console

.PHONY: help sync lint typecheck test ci up down bootstrap sample profile groundtruth coverage \
	migrate ingest ingest-api reconcile test-db consortia resolve entities-sample entities-check \
	flags flags-report flags-spotcheck graph graph-report graph-verify cobidders \
	score score-rules score-anomaly calibrate score-report score-spotcheck eval backup \
	explain explain-template explain-report explain-sample explain-check ollama-check fingerprints \
	live-freeze live-init live-run live-status live-up n8n-import review-export \
	console-install console-types console-dev console-build console-check demo demo-check \
	console-privacy redaction-stats readme-gif readme-numbers grafana-shot

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

sync: ## Install the pinned Python environment
	$(UV) sync

lint: ## ruff lint + format check
	$(RUN) ruff check .
	$(RUN) ruff format --check .

typecheck: ## mypy --strict
	$(RUN) mypy

test: ## pytest
	$(RUN) pytest

ci: lint typecheck test console-check ## Everything CI runs (Python + console)

up: ## Start the default stack (Postgres on localhost:$$POSTGRES_PORT)
	docker compose up -d --wait

down: ## Stop the stack (data volume kept)
	docker compose down

bootstrap: sync up ## Fresh clone to a demo database: data, pipeline, fingerprint check (ADR 0013)
	PYTHONIOENCODING=utf-8 $(RUN) python -m scripts.bootstrap $(if $(FORCE),--force,)

sample: ## Download the DNCP OCDS snapshot and record its hash
	$(RUN) python -m eval.data.fetch_dncp

profile: ## Profile the snapshot into docs/data-profile.md
	$(RUN) python -m eval.data.profile_dncp

groundtruth: ## Fetch sanctions (~30 min) + complaints, then measure coverage
	$(RUN) python -m eval.groundtruth.dncp_sanctions
	$(RUN) python -m eval.groundtruth.fetch_complaints
	$(MAKE) coverage

coverage: ## Re-measure label coverage from already-fetched files (docs/groundtruth-coverage.md)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.groundtruth.coverage

migrate: ## Apply database migrations (alembic upgrade head)
	$(RUN) alembic upgrade head

ingest: ## Load a source into Postgres (SOURCE=dncp-ocds-2024); idempotent
	$(RUN) python -m tenderwatch.ingest --source $(SOURCE)

ingest-api: ## Start the same ingest through the API (the path n8n uses)
	$(RUN) python scripts/ingest_api.py --source $(SOURCE)

reconcile: ## Compare DB counts with an independent recount of the source
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.ingest.reconcile --source $(SOURCE)

test-db: ## Create the tenderwatch_test database used by DB tests (no-op if it exists)
	$(RUN) python scripts/create_test_db.py

consortia: ## Fetch consortium member RUCs from DNCP's public pages (~25 min, 1 req/s)
	$(RUN) python -m tenderwatch.entities.consortia

resolve: ## Rebuild entities, relations and consortium members (deterministic)
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.entities.resolve

entities-sample: ## Redraw the 30 candidate pairs to label (keeps existing labels)
	$(RUN) python -m eval.entities.check --sample

entities-check: ## Score resolution against the labelled pairs (docs/entity-resolution.md)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.entities.check

flags: ## Evaluate per-tender red flags T01-T09 into tender_flags (run make resolve first)
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.flags.run

flags-report: ## Summarise the flag run (docs/flags-run.md)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.flags.report > /dev/null

flags-spotcheck: ## Recheck sampled flags against the raw JSON (docs/flags-spotcheck.md)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.flags.spotcheck

graph: ## Build the bidding graph and indicators G01-G05 into graph_* tables (run make resolve first)
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.graph.run

graph-report: ## Summarise the graph run (docs/ aggregate + data/reports/ analyst version)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.graph.report > /dev/null

graph-verify: ## Check the co-bidder query against SQL (docs/ + data/reports/ versions)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.graph.verify_cobidders

cobidders: ## Co-bidders of one entity: make cobidders ENTITY=<entity id>
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.graph.query $(ENTITY)

score-rules: ## Weighted-rule score for every tender and supplier (run make flags graph first)
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.score.run --mode rules

score-anomaly: ## Isolation-forest anomaly score (needs make score-rules once)
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.score.run --mode anomaly

score: ## Both score modes, rebuilt together
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.score.run --mode all

calibrate: ## Fit calibration maps on the dev split only (docs/calibration.md)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.calibrate.run

score-report: ## Summarise the score run (docs/ aggregate + data/reports/ analyst version)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.score.report

score-spotcheck: ## Recompute 100 rule scores in plain SQL (docs/score-spotcheck.md)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.score.spotcheck

eval: ## Evaluation on the sealed holdout (eval/reports/report.md); logs every unseal
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.run
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.report

explain-template: ## Template explanation for every high-tier tender and supplier (no model)
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.explain.run --template

explain: ## LLM explanations for the top LIMIT_T tenders and LIMIT_E suppliers (0 = all; MODEL=...)
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.explain.run --limit-t $(LIMIT_T) --limit-e $(LIMIT_E) $(if $(MODEL),--model $(MODEL),)

explain-report: ## Summarise the explanation run (docs/explain-run.md + data/reports/ version)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.explain.report

explain-sample: ## Draw 20 validated explanations to hand-check (eval/explain/handcheck.csv)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.explain.check --sample

explain-check: ## Score the hand-check labels (docs/explain-check.md)
	PYTHONIOENCODING=utf-8 $(RUN) python -m eval.explain.check

ollama-check: ## Ollama version, pulled and loaded models (UNLOAD=1 unloads them)
	PYTHONIOENCODING=utf-8 $(RUN) python scripts/ollama_check.py $(if $(UNLOAD),--unload,)

fingerprints: ## Check the recorded flag, graph and score fingerprints are unchanged
	PYTHONIOENCODING=utf-8 $(RUN) python scripts/fingerprints.py

backup: ## Dated zip of the project, written outside it ($$BACKUP_DIR)
	$(RUN) python scripts/backup.py

# ---------------------------------------------------------------- live pipeline (ADR 0012)
live-freeze: ## Export the frozen 2024 model (weights, tier cut-offs) from the eval database
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.live.frozen

live-init: ## Create, migrate and seed tenderwatch_live from the 2024 snapshot (never the eval DB)
	PYTHONIOENCODING=utf-8 $(RUN) python -m scripts.live_init

live-run: ## Check the registry now and process any new release (YEAR=2025 forces a backfill)
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.live.pipeline run $(if $(YEAR),--year $(YEAR),)

live-status: ## Live sources, recent jobs, card and review counts
	PYTHONIOENCODING=utf-8 $(RUN) python -m tenderwatch.live.pipeline status

live-up: ## Start the live API (127.0.0.1:8001) and n8n (127.0.0.1:5678): --profile n8n
	[ -f eval/data/live-manifest.json ] || echo '{"entries": []}' > eval/data/live-manifest.json
	mkdir -p data/live
	docker compose --profile n8n up -d --build --wait

n8n-import: ## Import the n8n workflows (fills the Telegram credential id and crons from .env)
	PYTHONIOENCODING=utf-8 $(RUN) python -m scripts.n8n_import

review-export: ## Write analyst decisions to data/reports/review-labels.csv (private)
	PYTHONIOENCODING=utf-8 $(RUN) python -m scripts.review_export

# ---------------------------------------------------------------- console (ADR 0011)

console-install: ## Install the console's pinned npm packages (npm ci)
	$(NPM) --prefix $(CONSOLE) ci --no-audit --no-fund

console-types: ## Regenerate openapi.json and the console's TypeScript types from the API
	$(RUN) python -m scripts.export_openapi
	$(NPM) --prefix $(CONSOLE) run gen:api

console-dev: ## Vite dev server on 127.0.0.1:5173, proxying /v1 to the API on :8000
	$(NPM) --prefix $(CONSOLE) run dev

console-build: ## Build the console into console/dist (served by the API at /)
	$(NPM) --prefix $(CONSOLE) run build

console-check: ## Console typecheck, vitest and build
	[ -d $(CONSOLE)/node_modules ] || $(NPM) --prefix $(CONSOLE) ci --no-audit --no-fund
	$(NPM) --prefix $(CONSOLE) run check

demo: ## Rebuild and start the stack, then print the 3-minute console walkthrough
	docker compose up -d --build --wait
	PYTHONIOENCODING=utf-8 $(RUN) python -m scripts.demo

demo-check: ## Request every demo deep link from the running stack; all must be 200 with the label
	PYTHONIOENCODING=utf-8 $(RUN) python -m scripts.demo --check

console-privacy: ## Scan the running API's responses for supplier names and person tax IDs
	PYTHONIOENCODING=utf-8 $(RUN) python -m scripts.console_privacy_scan

redaction-stats: ## Count titles changed by the console's name redaction (aggregate only)
	PYTHONIOENCODING=utf-8 $(RUN) python -m scripts.redaction_stats

# ---------------------------------------------------------------- docs and media (ADR 0013)
readme-numbers: ## Rewrite the README numbers block from eval/reports/results.json (no holdout read)
	PYTHONIOENCODING=utf-8 $(RUN) python -m scripts.readme_numbers

readme-gif: ## Capture docs/media/demo.gif from the running console (needs: uv run --group media playwright install chromium)
	PYTHONIOENCODING=utf-8 $(UV) run --group media python -m scripts.readme_gif

grafana-shot: ## Screenshot the Grafana dashboard to docs/media/ (opens a window; you sign in)
	PYTHONIOENCODING=utf-8 $(UV) run --group media python -m scripts.grafana_shot
