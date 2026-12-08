"""Summarise the explanation run (make explain-report). Run `make explain-template explain` first.

Two versions (docs/ethics.md §1): docs/explain-run.md is aggregate (status counts, pass rates,
error codes, latency, tokens, revalidation, fingerprints, one synthetic example); the private
data/reports/explain-run.md has every high-tier unit with its rendered explanation, companies by
tax ID and natural persons masked (`PF-...`), never by name. No label is read here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

from scripts.fingerprints import EXPECTED, live
from tenderwatch.db import get_engine
from tenderwatch.explain import client as cl
from tenderwatch.explain.evidence import WITHHELD
from tenderwatch.explain.prompt import FEWSHOT_ANSWER, FEWSHOT_PACKET, prompt_hash
from tenderwatch.explain.run import TEMPLATE_MODEL, Unit, supplier_units, tender_units
from tenderwatch.explain.schema import Explanation
from tenderwatch.explain.template import CAVEAT, render_markdown
from tenderwatch.explain.validate import VALIDATOR_VERSION, validate
from tenderwatch.privacy import display_identifier, write_reports
from tenderwatch.provenance import stamp
from tenderwatch.settings import get_settings

NAME = "explain-run.md"
STATUSES = ("validated", "fallback", "failed", "template")


@dataclass(frozen=True)
class Row:
    unit_kind: str
    unit_id: str
    model: str
    prompt_hash: str
    evidence_hash: str
    status: str
    attempts: int
    output_json: str
    validator_errors: str | None
    engine_version: str | None
    latency_ms: int | None
    prompt_tokens: int | None
    completion_tokens: int | None


def load_rows(conn: Connection) -> list[Row]:
    return [
        Row(*r)
        for r in conn.execute(
            text(
                "select unit_kind, unit_id, model, prompt_hash, evidence_hash, status, attempts, "
                "output_json, validator_errors, engine_version, latency_ms, prompt_tokens, "
                "completion_tokens from explanations order by unit_kind, unit_id, model"
            )
        )
    ]


def llm_models(rows: Sequence[Row]) -> list[str]:
    """Models with rows under the current prompt, most rows first."""
    ph = prompt_hash()
    c = Counter(r.model for r in rows if r.model != TEMPLATE_MODEL and r.prompt_hash == ph)
    return [m for m, _ in c.most_common()]


def pct(k: int, n: int) -> str:
    return f"{k:,} of {n:,} ({k / n:.0%})" if n else "0 of 0"


def quantile(xs: Sequence[float], q: float) -> float:
    s = sorted(xs)
    pos = (len(s) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def model_licence(model: str) -> str:
    tag = cl.ollama_tag(model.split("@")[0])
    if tag is None:
        return "hosted model: see the provider's terms"
    try:
        lic = str(cl.ollama_show(get_settings().explain_api_base, tag).get("license") or "")
    except Exception as exc:
        return f"not recorded (Ollama unreachable: {type(exc).__name__})"
    if not lic:
        return "none published in the model manifest"
    lines = [ln.strip() for ln in lic.splitlines() if ln.strip()]
    first = next((ln for ln in lines if "licen" in ln.lower()), lines[0] if lines else "")
    return f"{first[:80]} (licence text sha256 `{hashlib.sha256(lic.encode()).hexdigest()[:16]}`)"


def model_section(model: str, rows: Sequence[Row]) -> list[str]:
    mine = [r for r in rows if r.model == model and r.prompt_hash == prompt_hash()]
    n = len(mine)
    st = Counter(r.status for r in mine)
    first = sum(1 for r in mine if r.status == "validated" and r.attempts == 1)
    second = sum(1 for r in mine if r.status == "validated" and r.attempts == 2)
    n_tend = sum(1 for r in mine if r.unit_kind == "tender")
    engines = sorted({r.engine_version or "?" for r in mine})
    lines = [
        f"### `{model}`",
        "",
        f"- Engine: {'; '.join(engines)}. Model licence: {model_licence(model)}.",
        f"- Units: {n:,} ({n_tend:,} tenders, {n - n_tend:,} suppliers).",
        f"- Validated on the first attempt: {pct(first, n)}; after one retry: "
        f"{pct(first + second, n)}.",
        f"- Fallback to the template: {pct(st['fallback'], n)}; failed (transport, retried next "
        f"run): {pct(st['failed'], n)}.",
    ]
    attempt_codes: list[Counter[str]] = [Counter(), Counter()]
    for r in mine:
        for k, errs in enumerate(json.loads(r.validator_errors or "[]")[:2]):
            attempt_codes[k].update({e["code"] for e in errs})
    codes = sorted(set(attempt_codes[0]) | set(attempt_codes[1]))
    if codes:
        lines += ["", "| Error code | Units, attempt 1 | Units, attempt 2 |", "|---|---|---|"]
        lines += [f"| `{c}` | {attempt_codes[0][c]:,} | {attempt_codes[1][c]:,} |" for c in codes]
    lat = [r.latency_ms / 1000 for r in mine if r.latency_ms]
    if lat:
        lines += [
            "",
            f"- Latency per unit (all attempts): median {statistics.median(lat):.1f} s, p90 "
            f"{quantile(lat, 0.9):.1f} s, max {max(lat):.1f} s; total {sum(lat) / 60:.1f} min.",
        ]
    pt = [r.prompt_tokens for r in mine if r.prompt_tokens]
    ct = [r.completion_tokens for r in mine if r.completion_tokens]
    if pt and ct:
        lines.append(
            f"- Tokens per unit: prompt median {statistics.median(pt):,.0f}, completion median "
            f"{statistics.median(ct):,.0f}; total {sum(pt) + sum(ct):,}."
        )
    return lines


def revalidate(rows: Sequence[Row], units: dict[tuple[str, str], Unit]) -> tuple[int, int, int]:
    """(passed, checked, stale): every current row's output re-validated against a fresh packet."""
    ok = checked = stale = 0
    for r in rows:
        u = units.get((r.unit_kind, r.unit_id))
        if u is None or u.packet.evidence_hash != r.evidence_hash:
            stale += 1
            continue
        checked += 1
        ok += not validate(r.output_json, u.packet)[1]
    return ok, checked, stale


def build(conn: Connection, engine_fps: dict[str, str]) -> tuple[str, str]:
    rows = load_rows(conn)
    units = {(u.kind, u.unit_id): u for u in tender_units(conn) + supplier_units(conn)}
    models = llm_models(rows)
    tpl = [r for r in rows if r.model == TEMPLATE_MODEL]
    ok, checked, stale = revalidate(rows, units)
    n_t = sum(1 for k, _ in units if k == "tender")
    covered = {(r.unit_kind, r.unit_id) for r in tpl} & set(units)
    flag_items = [i for u in units.values() for i in u.packet.flag_items]
    n_items = len(flag_items)
    withheld = sum(1 for i in flag_items if i.facts == WITHHELD)

    lines = [
        "# Explanation run: LLM explainer",
        "",
        "Generated by `make explain-report` (`eval/explain/report.py`) after "
        "`make explain-template explain`. Do not edit by hand. Decisions: "
        "[ADR 0010](adr/0010-llm-explainer.md).",
        "",
        f"> {CAVEAT}",
        "",
        stamp(),
        "",
        "## Set-up",
        "",
        f"- Units: {len(units):,} high-tier units ({n_t:,} tenders, {len(units) - n_t:,} "
        "suppliers with wins).",
        f"- Template explanations: {pct(len(covered), len(units))} units.",
        f"- Evidence items withheld by the text check: {withheld:,} of {n_items:,}.",
        f"- Prompt hash `{prompt_hash()}`; validator version {VALIDATOR_VERSION}; litellm "
        f"{cl.litellm_version()} ({cl.litellm_licence()}).",
        "- The model sees only an identifier-free evidence packet: no ocid, supplier id, tax ID, "
        "name, title or anomaly output. Every stored explanation passes the validator; otherwise "
        "the template is stored.",
        "",
        "## Model runs (current prompt)",
        "",
    ]
    if not models:
        lines += ["No model run yet: every unit has the template only.", ""]
    for m in models:
        lines += [*model_section(m, rows), ""]
    lines += [
        "## Checks",
        "",
        f"- Revalidation of every stored explanation against a freshly built packet: "
        f"{ok:,} of {checked:,} pass; {stale:,} row(s) stale (the evidence changed since).",
        "- Flag, graph and score fingerprints (must equal the recorded values):",
        "",
        "| Table | Fingerprint | Expected |",
        "|---|---|---|",
    ]
    lines += [f"| {k} | `{engine_fps.get(k)}` | `{v}` |" for k, v in EXPECTED.items()]
    same = all(engine_fps.get(k) == v for k, v in EXPECTED.items())
    lines += ["", "All match." if same else "**Mismatch: the score tables changed.**", ""]
    example = Explanation.model_validate(FEWSHOT_ANSWER)
    lines += [
        "## Example (synthetic packet, not a real tender)",
        "",
        "```json",
        json.dumps(FEWSHOT_PACKET.to_json(), ensure_ascii=False, indent=1),
        "```",
        "",
        render_markdown(example, FEWSHOT_PACKET),
        "",
    ]
    public = "\n".join(lines)
    return public, private(conn, rows, units, models)


def private(
    conn: Connection, rows: Sequence[Row], units: dict[tuple[str, str], Unit], models: list[str]
) -> str:
    labels = {
        str(i): f"{k}:{display_identifier(str(ident), is_natural_person=bool(person))}"
        for i, k, ident, person in conn.execute(
            text(
                "select e.id, e.kind, s.identifier, s.is_natural_person "
                "from entities e join suppliers s on s.id = e.id"
            )
        )
    }
    anomaly: dict[tuple[str, str], Any] = {}
    for o, a in conn.execute(text("select ocid, anomaly_score from tender_scores")):
        anomaly[("tender", str(o))] = a
    for e, a in conn.execute(text("select entity_id, anomaly_score from entity_scores")):
        anomaly[("supplier", str(e))] = a
    best: dict[tuple[str, str], Row] = {}
    rank = {m: k for k, m in enumerate([*models, TEMPLATE_MODEL])}
    for r in rows:
        key = (r.unit_kind, r.unit_id)
        u = units.get(key)
        if u is None or r.evidence_hash != u.packet.evidence_hash or r.model not in rank:
            continue
        if key not in best or rank[r.model] < rank[best[key].model]:
            best[key] = r
    lines = [
        "# Explanation run (analyst version, private)",
        "",
        "Not for publication (docs/ethics.md §1). Companies by tax ID; natural persons masked.",
        "",
        f"> {CAVEAT}",
        "",
    ]
    for (kind, uid), u in units.items():
        hit = best.get((kind, uid))
        who = uid if kind == "tender" else labels.get(uid, f"entity {uid}")
        a = anomaly.get((kind, uid))
        lines += [
            f"## {kind} {who}",
            "",
            f"- {u.packet.items[0].facts}",
            f"- Status: {hit.status if hit else 'none'}; model `{hit.model if hit else '-'}`.",
            f"- Anomaly percentile (tracks volume; not validated): "
            f"{'-' if a is None else f'{a:.0f}'}",
            "",
        ]
        if hit:
            exp = Explanation.model_validate_json(hit.output_json)
            lines += [render_markdown(exp, u.packet), ""]
    return "\n".join(lines)


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    engine = get_engine()
    fps = live(engine)
    with engine.connect() as conn:
        public, priv = build(conn, fps)
    pub_path, priv_path = write_reports(NAME, public, priv)
    print(f"wrote {pub_path} and {priv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
