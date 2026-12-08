"""Fetch DNCP's public register of supplier sanctions (ground truth for evaluation).

Source: https://www.contrataciones.gov.py/buscador/sanciones.html — the public search page of
Paraguay's procurement authority. robots.txt allows all agents; requests are rate-limited to 1/s.
The register is not part of the OCDS feed or the DNCP API, so it is read from the search pages.

Only what evaluation needs is stored: sanction id, supplier RUC (the same tax ID used in the OCDS
`parties[].identifier.id`), sanction type, start date, status and the kinds of resolutions filed.
**Supplier names and page slugs are deliberately not stored** (docs/ethics.md).

Sanction types: INHA = Inhabilitación (debarment), AMO = Amonestación (warning), MUL = Multa (fine).
A debarment whose status is "Revocada" was overturned and is not a positive label.
"""

from __future__ import annotations

import argparse
import csv
import math
from dataclasses import asdict, replace
from pathlib import Path

from tenderwatch.datasets import (
    ManifestEntry,
    PoliteClient,
    now_utc,
    save_manifest_entry,
    sha256_file,
)
from tenderwatch.sources.dncp_sanctions import (
    PAGE_SIZE,
    SEARCH_URL,
    TYPES,
    Sanction,
    normalise_id,
    parse_page,
    parse_total,
)  # moved to the package; re-exported

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "eval" / "data" / "manifest.json"
OUT = ROOT / "data" / "raw" / "dncp_sanctions.csv"
__all__ = [
    "PAGE_SIZE",
    "SEARCH_URL",
    "TYPES",
    "Sanction",
    "normalise_id",
    "parse_page",
    "parse_total",
]


# The site only sorts by non-unique keys, so a single paged pass can repeat an entry across a page
# boundary and skip another. Passes in several orders are unioned until the count matches the total.
ORDERS = ("ruc asc", "ruc desc", "fecha_hasta asc", "fecha_amonestacion desc", "razon_social asc")


def _key(s: Sanction) -> tuple[str, ...]:
    """Identity of a sanction: its id when the page links one, else RUC + date + type.

    Status is not part of the key: it can change between passes (e.g. a debarment ending).
    """
    if s.sanction_id:
        return (s.sanction_id,)
    return (s.ruc, s.start_date, s.sanction_type)


def fetch_pass(client: PoliteClient, sanction_type: str, order: str) -> tuple[list[Sanction], int]:
    params: dict[str, str | int] = {
        "tipo_sancion": sanction_type,
        "incluir_no_vigentes": 1,
        "order": order,
        "page": 1,
    }
    first = client.get(SEARCH_URL, params=params).text
    total = parse_total(first)
    found = parse_page(first)
    for page in range(2, math.ceil(total / PAGE_SIZE) + 1):
        params["page"] = page
        found += parse_page(client.get(SEARCH_URL, params=params).text)
    return found, total


def fetch_type(client: PoliteClient, sanction_type: str) -> tuple[list[Sanction], int, int]:
    """Return (unique sanctions, total the site reports, passes used)."""
    collected: dict[tuple[str, ...], Sanction] = {}
    total = 0
    for passes, order in enumerate(ORDERS, start=1):
        found, total = fetch_pass(client, sanction_type, order)
        for s in found:
            collected[_key(s)] = s
        if len(collected) >= total:
            return list(collected.values()), total, passes
    return list(collected.values()), total, len(ORDERS)


def write_csv(path: Path, sanctions: list[Sanction]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(Sanction.__dataclass_fields__)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for s in sorted(sanctions, key=lambda s: (s.ruc, s.start_date, s.sanction_id)):
            writer.writerow(asdict(s))


def read_csv(path: Path) -> list[Sanction]:
    with path.open(encoding="utf-8", newline="") as fh:
        return [Sanction(**row) for row in csv.DictReader(fh)]


def dedupe(sanctions: list[Sanction]) -> list[Sanction]:
    """Collapse repeated entries, normalising ids first (works on previously saved rows too)."""
    collected: dict[tuple[str, ...], Sanction] = {}
    for s in sanctions:
        s = replace(s, sanction_id=normalise_id(s.sanction_id)) if s.sanction_id else s
        collected[_key(s)] = s
    return list(collected.values())


def _record(notes: list[str]) -> None:
    save_manifest_entry(
        MANIFEST,
        ManifestEntry(
            key="dncp-sanctions",
            url=f"{SEARCH_URL}?tipo_sancion=<INHA|AMO|MUL>&incluir_no_vigentes=1&order=<several>",
            local_path=OUT.relative_to(ROOT).as_posix(),
            sha256=sha256_file(OUT),
            bytes=OUT.stat().st_size,
            retrieved_at=now_utc(),
            publisher="Dirección Nacional de Contrataciones Públicas (DNCP), Paraguay",
            licence="Public register on contrataciones.gov.py (DNCP open data is CC-BY-4.0)",
            notes="Parsed from the public search pages; names not stored. " + "; ".join(notes),
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dedupe-only",
        action="store_true",
        help="re-deduplicate the saved CSV without fetching (keeps the original retrieval notes)",
    )
    args = parser.parse_args()
    if args.dedupe_only:
        rows = dedupe(read_csv(OUT))
        write_csv(OUT, rows)
        counts = {
            t: sum(r.sanction_type == t for r in rows)
            for t in sorted({r.sanction_type for r in rows})
        }
        print(f"Deduplicated {OUT.relative_to(ROOT)}: {counts}")
        _record([f"re-deduplicated offline: {counts}"])
        return
    collected: dict[tuple[str, ...], Sanction] = {}
    notes = []
    with PoliteClient() as client:
        for sanction_type in TYPES:
            found, total, passes = fetch_type(client, sanction_type)
            for s in found:
                collected[_key(s)] = s
            notes.append(
                f"{sanction_type}: site reports {total}, unique {len(found)} ({passes} pass(es))"
            )
            print(notes[-1])
    write_csv(OUT, list(collected.values()))
    _record(notes)
    print(f"Wrote {OUT.relative_to(ROOT)} ({len(collected)} sanctions)")


if __name__ == "__main__":
    main()
