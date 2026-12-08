"""Explain high-tier tenders and suppliers; store results in `explanations` (make explain).

`python -m tenderwatch.explain.run [--template] [--limit-t N] [--limit-e N] [--force]`

Units: high-tier tenders by rule score then ocid; high-tier suppliers (basis = wins) by rule score
then entity id. Score, flag and graph tables are only read. One transaction per unit. A unit with a
validated, fallback or template row for the same model, prompt and evidence is skipped (cache);
`failed` rows are retried; `--force` regenerates. With a local Ollama model the run checks the
model is pulled, records its digest, and unloads it when done.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter

from sqlalchemy import Connection, Engine, delete, insert, select

from tenderwatch.db import get_engine
from tenderwatch.explain import client as cl
from tenderwatch.explain.generate import Result, generate, template_result
from tenderwatch.explain.prompt import prompt_hash
from tenderwatch.explain.template import TEMPLATE_VERSION
from tenderwatch.explain.units import (
    TEMPLATE_MODEL,
    Unit,
    supplier_units,
    template_hash,
    tender_units,
)
from tenderwatch.model.tables import ExplanationRow
from tenderwatch.settings import get_settings

__all__ = [
    "TEMPLATE_MODEL",
    "Unit",
    "explain_units",
    "supplier_units",
    "template_hash",
    "tender_units",
]

CACHED = ("validated", "fallback", "template")


def _existing_status(conn: Connection, key: dict[str, str]) -> str | None:
    t = ExplanationRow
    row = conn.execute(
        select(t.status).where(
            t.unit_kind == key["unit_kind"],
            t.unit_id == key["unit_id"],
            t.model == key["model"],
            t.prompt_hash == key["prompt_hash"],
            t.evidence_hash == key["evidence_hash"],
        )
    ).first()
    return str(row[0]) if row else None


def store(conn: Connection, key: dict[str, str], res: Result, engine_version: str) -> None:
    t = ExplanationRow
    conn.execute(
        delete(t).where(
            t.unit_kind == key["unit_kind"],
            t.unit_id == key["unit_id"],
            t.model == key["model"],
            t.prompt_hash == key["prompt_hash"],
            t.evidence_hash == key["evidence_hash"],
        )
    )
    conn.execute(
        insert(t).values(
            **key,
            status=res.status,
            attempts=res.attempts,
            output_json=res.output.model_dump_json(),
            raw_output=res.raw_output,
            validator_errors=json.dumps(res.errors) if res.errors else None,
            engine_version=engine_version,
            latency_ms=res.latency_ms or None,
            prompt_tokens=res.prompt_tokens or None,
            completion_tokens=res.completion_tokens or None,
        )
    )


def explain_units(
    engine: Engine,
    units: list[Unit],
    client: cl.ChatClient | None,
    model: str,
    engine_version: str,
    force: bool = False,
) -> Counter[str]:
    """Explain each unit (template only when `client` is None); returns counts by outcome."""
    phash = template_hash() if client is None else prompt_hash()
    counts: Counter[str] = Counter()
    for k, u in enumerate(units, start=1):
        key = {
            "unit_kind": u.kind,
            "unit_id": u.unit_id,
            "model": model,
            "prompt_hash": phash,
            "evidence_hash": u.packet.evidence_hash,
        }
        with engine.begin() as conn:
            if not force and _existing_status(conn, key) in CACHED:
                counts["cached"] += 1
                continue
        res = template_result(u.packet) if client is None else generate(u.packet, client)
        with engine.begin() as conn:
            store(conn, key, res, engine_version)
        counts[res.status] += 1
        if client is not None:
            print(
                f"[{k}/{len(units)}] {u.kind:8} {res.status:9} attempts {res.attempts} "
                f"{res.latency_ms / 1000:.1f}s",
                flush=True,
            )
    return counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--template", action="store_true", help="every high-tier unit, no model")
    ap.add_argument("--limit-t", type=int, default=40, help="tenders (0 = all)")
    ap.add_argument("--limit-e", type=int, default=20, help="suppliers (0 = all)")
    ap.add_argument("--model", default=None, help="override EXPLAIN_MODEL for this run")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    engine = get_engine()
    settings = get_settings()
    if args.model:
        settings = settings.model_copy(update={"explain_model": args.model})

    with engine.connect() as conn:
        if args.template:
            units = tender_units(conn) + supplier_units(conn)
        else:
            units = tender_units(conn, args.limit_t) + supplier_units(conn, args.limit_e)

    start = time.monotonic()
    if args.template:
        counts = explain_units(engine, units, None, TEMPLATE_MODEL, f"template v{TEMPLATE_VERSION}")
    else:
        tag = cl.ollama_tag(settings.explain_model)
        base = settings.explain_api_base
        if tag is not None:
            info = cl.ollama_model_info(base, tag)
            if info is None:
                raise SystemExit(
                    f"model {tag} is not pulled in Ollama at {base} (make ollama-check)"
                )
            version = cl.ollama_get(base, "/api/version").get("version", "?")
            model = f"{settings.explain_model}@{str(info.get('digest', ''))[:12]}"
            engine_version = f"ollama {version}; litellm {cl.litellm_version()}"
        else:
            model = settings.explain_model
            engine_version = f"litellm {cl.litellm_version()}"
        print(f"model {model}; {engine_version}; prompt {prompt_hash()}; {len(units)} units")
        try:
            counts = explain_units(
                engine, units, cl.LiteLLMClient(settings), model, engine_version, args.force
            )
        finally:
            if tag is not None:
                try:
                    cl.ollama_unload(base, tag)
                except Exception as exc:  # report, never mask the run's own error
                    print(f"warning: could not unload {tag}: {type(exc).__name__}")
    print(json.dumps(dict(sorted(counts.items()))), f"took {time.monotonic() - start:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
