# data/

Raw downloads and derived samples live here and are **git-ignored**. Nothing in this folder is committed except this note.
What was downloaded, from where, and its sha256 is recorded in `eval/data/manifest.json`. Recreate everything with `make sample groundtruth`.

`data/reports/` holds the analyst versions of generated reports (entity-level rows with tax IDs, natural persons masked). They are for review, not publication; the aggregate versions in `docs/` are the public ones (docs/ethics.md §1). Recreate them with `make graph-report graph-verify`.

`data/reports/explain-run.md` has every high-tier tender and supplier with its rendered explanation (`make explain-report`); `data/reports/explain-handcheck.md` shows the evidence and text behind each key in `eval/explain/handcheck.csv` (`make explain-sample`). Both are for analyst review only.

`data/live/` (ADR 0012) holds the newer DNCP release files that the live pipeline downloads from the OCP Data Registry (`dncp-ocds-2025.jsonl.gz`, `dncp-ocds-2026.jsonl.gz`). Each download is recorded with its URL, sha256, size, date and licence (CC BY 4.0) in `eval/data/live-manifest.json`, kept apart from the eval manifest. These files feed only the `tenderwatch_live` database, never the evaluated one. `data/reports/review-labels.csv` (`make review-export`) holds the analysts' review decisions. It is private and never used to tune weights.
