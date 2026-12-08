"""Profile the DNCP OCDS snapshot: what is in it, and how complete are the fields the red flags need.

Writes docs/data-profile.md. Output is deterministic for a given input file, so rerunning it on
the same snapshot (same sha256) must reproduce the document byte for byte.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tenderwatch.datasets import iter_jsonl_gz, load_manifest

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "eval" / "data" / "manifest.json"
OUT = ROOT / "docs" / "data-profile.md"
DEFAULT_KEY = "dncp-ocds-2024"

# Field paths the red-flag catalogue (docs/redflags.md) depends on.
# Each is (label, getter); a getter returns True when the field is present and non-empty.
Getter = Any


def _get(obj: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def _present(value: Any) -> bool:
    return value not in (None, "", [], {})


def _any_list(items: Any, *path: str) -> bool:
    return isinstance(items, list) and any(_present(_get(i, *path)) for i in items)


FIELDS: list[tuple[str, Getter]] = [
    ("tender.procurementMethodDetails", lambda c: _present(_get(c, "tender", "procurementMethodDetails"))),
    ("tender.tenderPeriod.startDate", lambda c: _present(_get(c, "tender", "tenderPeriod", "startDate"))),
    ("tender.tenderPeriod.endDate", lambda c: _present(_get(c, "tender", "tenderPeriod", "endDate"))),
    ("tender.value.amount (estimate)", lambda c: _present(_get(c, "tender", "value", "amount"))),
    ("tender.numberOfTenderers", lambda c: _present(_get(c, "tender", "numberOfTenderers"))),
    ("tender.tenderers[]", lambda c: _any_list(_get(c, "tender", "tenderers"), "id")),
    ("tender.lots[]", lambda c: _any_list(_get(c, "tender", "lots"), "id")),
    ("awards[].suppliers[]", lambda c: any(_any_list(a.get("suppliers"), "id") for a in c.get("awards") or [])),
    ("awards[].value.amount", lambda c: _any_list(c.get("awards"), "value", "amount")),
    ("awards[].date", lambda c: _any_list(c.get("awards"), "date")),
    ("contracts[].value.amount", lambda c: _any_list(c.get("contracts"), "value", "amount")),
    ("contracts[].amendments[]", lambda c: any(_present(x.get("amendments")) for x in c.get("contracts") or [])),
    ("bids.details[] (losing bids, bid status)", lambda c: _any_list(_get(c, "bids", "details"), "id")),
    ("auctions[] (e-reverse auction bids)", lambda c: _any_list(c.get("auctions"), "id")),
    ("complaints[]", lambda c: _any_list(c.get("complaints"), "id")),
    ("relatedProcesses[]", lambda c: _any_list(c.get("relatedProcesses"), "id")),
]

NATURAL_PERSON_PREFIX = "Persona F"  # legalEntityTypeDetail: "Persona Física - …"


def is_natural_person(party: dict[str, Any]) -> bool:
    detail = _get(party, "details", "legalEntityTypeDetail")
    return isinstance(detail, str) and detail.startswith(NATURAL_PERSON_PREFIX)


@dataclass
class Profile:
    records: int = 0
    first_published: str | None = None
    last_published: str | None = None
    status: Counter[str] = field(default_factory=Counter)
    method: Counter[str] = field(default_factory=Counter)
    method_details: Counter[str] = field(default_factory=Counter)
    category: Counter[str] = field(default_factory=Counter)
    currency: Counter[str] = field(default_factory=Counter)
    n_tenderers: Counter[str] = field(default_factory=Counter)
    field_present: Counter[str] = field(default_factory=Counter)
    buyers: set[str] = field(default_factory=set)
    tenderer_ids: set[str] = field(default_factory=set)
    supplier_ids: set[str] = field(default_factory=set)
    natural_person_ids: set[str] = field(default_factory=set)
    consortium_ids: set[str] = field(default_factory=set)
    non_ruc_party_ids: set[str] = field(default_factory=set)
    complete_with_count: int = 0
    complete_single_bidder: int = 0


def _bucket(n: int) -> str:
    return str(n) if n < 5 else "5+"


def profile_records(records: Iterable[dict[str, Any]]) -> Profile:
    p = Profile()
    for record in records:
        c = record.get("compiledRelease", record)
        p.records += 1
        tender = c.get("tender") or {}
        published = tender.get("datePublished")
        if isinstance(published, str):
            day = published[:10]
            p.first_published = min(p.first_published or day, day)
            p.last_published = max(p.last_published or day, day)
        p.status[str(tender.get("status"))] += 1
        p.method[str(tender.get("procurementMethod"))] += 1
        p.method_details[str(tender.get("procurementMethodDetails"))] += 1
        p.category[str(tender.get("mainProcurementCategory"))] += 1
        p.currency[str(_get(tender, "value", "currency"))] += 1
        count = tender.get("numberOfTenderers")
        p.n_tenderers["missing" if count is None else _bucket(int(count))] += 1
        if tender.get("status") == "complete" and count is not None:
            p.complete_with_count += 1
            p.complete_single_bidder += int(count) == 1
        for label, getter in FIELDS:
            p.field_present[label] += bool(getter(c))
        buyer_id = _get(c, "buyer", "id")
        if buyer_id:
            p.buyers.add(str(buyer_id))
        for party in c.get("parties") or []:
            roles = party.get("roles") or []
            pid = str(party.get("id"))
            if "tenderer" in roles:
                p.tenderer_ids.add(pid)
            if "supplier" in roles:
                p.supplier_ids.add(pid)
            if "tenderer" in roles or "supplier" in roles:
                if is_natural_person(party):
                    p.natural_person_ids.add(pid)
                if _get(party, "details", "legalEntityTypeDetail") == "Consorcio":
                    p.consortium_ids.add(pid)
                if _get(party, "identifier", "scheme") != "PY-RUC":
                    p.non_ruc_party_ids.add(pid)
    return p


def _pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "n/a"


def _table(counter: Counter[str], total: int, top: int = 12) -> list[str]:
    rows = ["| Value | Count | Share |", "|---|---:|---:|"]
    for value, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:top]:
        rows.append(f"| {value} | {n:,} | {_pct(n, total)} |")
    return rows


def render(p: Profile, source: dict[str, str]) -> str:
    n = p.records
    bidders = p.tenderer_ids | p.supplier_ids
    lines = [
        "# DNCP data profile",
        "",
        "Generated by `make profile` (`eval/data/profile_dncp.py`). Do not edit by hand.",
        "",
        f"- Snapshot: `{source['key']}` — {source['url']}",
        f"- sha256: `{source['sha256']}`",
        f"- Licence: {source['licence']} — © {source['publisher']}",
        f"- Contracting processes (records): **{n:,}**",
        f"- tender.datePublished range: {p.first_published} → {p.last_published}",
        f"- Distinct buyers: {len(p.buyers):,}",
        f"- Distinct tenderers or suppliers: {len(bidders):,} "
        f"(award winners: {len(p.supplier_ids):,})",
        f"- Of those, natural persons (`legalEntityTypeDetail` = Persona Física…): "
        f"{len(p.natural_person_ids & bidders):,} ({_pct(len(p.natural_person_ids & bidders), len(bidders))})"
        " — **masked in all outputs** (docs/ethics.md)",
        f"- Consortia: {len(p.consortium_ids):,}; parties without a PY-RUC identifier: "
        f"{len(p.non_ruc_party_ids):,}",
        f"- Single bidder among completed tenders with a bidder count: "
        f"**{p.complete_single_bidder:,} / {p.complete_with_count:,} "
        f"({_pct(p.complete_single_bidder, p.complete_with_count)})**",
        "",
        "## Field coverage (fields the red flags need)",
        "",
        "| Field | Records with it | Share |",
        "|---|---:|---:|",
    ]
    for label, _ in FIELDS:
        k = p.field_present[label]
        lines.append(f"| `{label}` | {k:,} | {_pct(k, n)} |")
    sections: list[tuple[str, Counter[str]]] = [
        ("tender.status", p.status),
        ("tender.procurementMethod", p.method),
        ("tender.procurementMethodDetails", p.method_details),
        ("tender.mainProcurementCategory", p.category),
        ("tender.value.currency", p.currency),
        ("tender.numberOfTenderers", p.n_tenderers),
    ]
    for title, counter in sections:
        lines += ["", f"## {title}", "", *_table(counter, n)]
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", default=DEFAULT_KEY, help="manifest key of the snapshot")
    args = parser.parse_args()
    entry = load_manifest(MANIFEST)[args.key]
    profile = profile_records(iter_jsonl_gz(ROOT / entry.local_path))
    OUT.write_text(render(profile, entry.model_dump()), encoding="utf-8", newline="\n")
    print(f"Wrote {OUT.relative_to(ROOT)} ({profile.records:,} records)")


if __name__ == "__main__":
    main()
