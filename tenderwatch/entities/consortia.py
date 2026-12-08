"""Fetch consortium membership from DNCP's public supplier pages.

Consortium membership is not in the OCDS feed (`parties[].memberOf` only links procuring units to
their institution) and the DNCP API needs a registered token. Each consortium's public portal page
lists its members, so for every consortium supplier in the database:

1. search `/buscador/proveedores.html?proveedor=<identifier>` (works for RUCs and for DNCP's
   provisional `DNCP-00xxxx` ids) and take the result whose RUC field equals the identifier;
2. read `/proveedor/<slug>/miembros-consorcio.html` and keep the member RUCs.

robots.txt allows all agents; requests go through PoliteClient (1 request/s).
**Only RUCs are stored** — member names, trade names and page slugs are not (docs/ethics.md).
Output: data/raw/dncp_consortium_members.csv, recorded in eval/data/manifest.json.
"""

from __future__ import annotations

import argparse
import csv
import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, text

from tenderwatch.datasets import (
    ManifestEntry,
    PoliteClient,
    now_utc,
    save_manifest_entry,
    sha256_file,
)
from tenderwatch.db import get_engine

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "eval" / "data" / "manifest.json"
OUT = ROOT / "data" / "raw" / "dncp_consortium_members.csv"
BASE = "https://www.contrataciones.gov.py"
SEARCH_URL = f"{BASE}/buscador/proveedores.html"
MANIFEST_KEY = "dncp-consortium-members"

_ARTICLE = re.compile(r"<article.*?</article>", re.S)
_SLUG = re.compile(r'href="/proveedor/([^/"?#.]+)\.html"')
_RUC_FIELD = re.compile(r'<span class="info-label">\s*RUC\s*</span>\s*<em>\s*([^<\s]+)\s*</em>')
_TBODY = re.compile(r"<tbody>(.*?)</tbody>", re.S)
_ROW = re.compile(r"<tr>(.*?)</tr>", re.S)
_FIRST_CELL = re.compile(r"<td[^>]*>\s*([^<]*?)\s*</td>")
_RUC_SHAPE = re.compile(r"^[0-9A-Z]+(?:-[0-9A-Z]+)?$")

FOUND, NOT_FOUND, NO_MEMBERS = "found", "not_found", "no_members"


def find_slug(search_html: str, identifier: str) -> str | None:
    """Slug of the search result whose RUC field equals `identifier` (case-insensitive)."""
    wanted = identifier.strip().upper()
    for article in _ARTICLE.findall(search_html):
        ruc = _RUC_FIELD.search(article)
        slug = _SLUG.search(article)
        if ruc and slug and ruc.group(1).strip().upper() == wanted:
            return slug.group(1)
    return None


def parse_member_rucs(members_html: str) -> list[str]:
    """Member RUCs from a `miembros-consorcio` page, in page order, de-duplicated.

    Only the first cell (RUC) of each body row is read; names in the other cells are ignored.
    """
    body = _TBODY.search(members_html)
    if not body:
        return []
    rucs: list[str] = []
    for row in _ROW.findall(body.group(1)):
        cell = _FIRST_CELL.search(row)
        if cell:
            ruc = cell.group(1).strip().upper()
            if _RUC_SHAPE.match(ruc) and ruc not in rucs:
                rucs.append(ruc)
    return rucs


@dataclass(frozen=True)
class MembershipRow:
    consortium_identifier: str
    status: str  # found | not_found | no_members
    member_identifier: str  # "" unless status == found


def fetch_one(client: PoliteClient, identifier: str) -> list[MembershipRow]:
    search = client.get(SEARCH_URL, params={"proveedor": identifier})
    slug = find_slug(search.text, identifier)
    if slug is None:
        return [MembershipRow(identifier, NOT_FOUND, "")]
    page = client.get(f"{BASE}/proveedor/{slug}/miembros-consorcio.html")
    members = parse_member_rucs(page.text)
    if not members:
        return [MembershipRow(identifier, NO_MEMBERS, "")]
    return [MembershipRow(identifier, FOUND, m) for m in members]


def consortium_identifiers(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "select identifier from suppliers where is_consortium and scheme = 'PY-RUC' "
                "order by identifier"
            )
        )
        return [str(r[0]) for r in rows]


def write_csv(rows: list[MembershipRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(["consortium_identifier", "status", "member_identifier"])
        for r in sorted(rows, key=lambda r: (r.consortium_identifier, r.member_identifier)):
            writer.writerow([r.consortium_identifier, r.status, r.member_identifier])


def read_csv(path: Path) -> list[MembershipRow]:
    with path.open(encoding="utf-8", newline="") as fh:
        return [
            MembershipRow(r["consortium_identifier"], r["status"], r["member_identifier"])
            for r in csv.DictReader(fh)
        ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0, help="only the first N (for testing)")
    args = parser.parse_args()
    ids = consortium_identifiers(get_engine())
    if args.limit:
        ids = ids[: args.limit]
    rows: list[MembershipRow] = []
    with PoliteClient() as client:
        for i, identifier in enumerate(ids, 1):
            rows.extend(fetch_one(client, identifier))
            if i % 25 == 0 or i == len(ids):
                print(f"{i}/{len(ids)} consortia fetched", flush=True)
    write_csv(rows, OUT)
    save_manifest_entry(
        MANIFEST,
        ManifestEntry(
            key=MANIFEST_KEY,
            url=f"{BASE}/proveedor/<slug>/miembros-consorcio.html",
            local_path=OUT.relative_to(ROOT).as_posix(),
            sha256=sha256_file(OUT),
            bytes=OUT.stat().st_size,
            retrieved_at=now_utc(),
            publisher="DNCP Paraguay (public supplier pages)",
            licence="Public supplier pages on contrataciones.gov.py (DNCP open data is CC-BY-4.0)",
            notes=(
                f"{len(ids)} consortium suppliers from the loaded DB; member RUCs only, "
                "names not stored. Fetched at 1 request/s."
            ),
        ),
    )
    status: dict[str, str] = {r.consortium_identifier: r.status for r in rows}
    for s in (FOUND, NO_MEMBERS, NOT_FOUND):
        print(f"{s:11} {sum(1 for v in status.values() if v == s)}")
    print(f"member rows {sum(1 for r in rows if r.status == FOUND)}; wrote {OUT.as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
