# ADR 0002 — Slimmed default stack

- Status: accepted
- Date: 2026-12-06

## Context

The dev machine is a Windows 11 laptop (Intel Core Ultra 7 155H, 15.6 GB RAM). Docker Desktop's VM has about 5.8 GB and is shared with other projects' containers. The original plan ran Postgres, Neo4j, n8n, Prometheus, Grafana, the API and a 7–8B local LLM at once, which does not fit.

## Decision

1. **Graph analysis in-process with networkx**, not Neo4j. The collusion indicators (HHI, co-bidding, rotation, exclusivity) are graph algorithms over at most a few hundred thousand edges per year of data, well within networkx on CPU. Neo4j is an optional Compose profile (`--profile neo4j`), added only if Cypher queries or a persisted graph prove necessary.
2. **Compose profiles.** `make up` runs Postgres (and the API once it exists). n8n (`--profile n8n`, live pipeline) and Prometheus + Grafana (`--profile ops`, planned) are opt-in. Postgres is capped at 512 MB.
3. **Postgres on host port 5433**, bound to 127.0.0.1, because 5432 is taken by another project.
4. **LLM explainer on a 3–4B local model** via Ollama (host, not Docker), with a hosted model via LiteLLM as an optional `.env` setting.
5. **GNU Make with POSIX-only recipes** (run from Git Bash on Windows); Python always through `uv run` (system Python is 3.10).

## Consequences

- The graph is rebuilt from Postgres on each run instead of being queried live; fine at this scale.
- The resume line says networkx; Neo4j appears only if the stretch goal is done.
- Memory budget table lives in `docs/architecture.md` and is updated when a service is added.
