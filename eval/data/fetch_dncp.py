"""Download the DNCP (Paraguay) OCDS snapshot for one year and record it in the manifest.

Source: OCP Data Registry, publication 63 (compiled releases, one contracting process per line).
Licence: CC BY 4.0 — attribution to DNCP is required wherever the data or derived results appear.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from tenderwatch.datasets import ManifestEntry, PoliteClient, now_utc, save_manifest_entry

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "eval" / "data" / "manifest.json"
RAW_DIR = ROOT / "data" / "raw"
REGISTRY_URL = "https://data.open-contracting.org/en/publication/63/download?name={name}.jsonl.gz"
PUBLISHER = "Dirección Nacional de Contrataciones Públicas (DNCP), Paraguay"
LICENCE = "CC-BY-4.0"
DEFAULT_YEAR = "2024"


def fetch(year: str) -> ManifestEntry:
    url = REGISTRY_URL.format(name=year)
    dest = RAW_DIR / f"dncp-{year}.jsonl.gz"
    with PoliteClient(timeout=600.0) as client:
        sha, size = client.stream_to_file(url, dest)
    entry = ManifestEntry(
        key=f"dncp-ocds-{year}",
        url=url,
        local_path=dest.relative_to(ROOT).as_posix(),
        sha256=sha,
        bytes=size,
        retrieved_at=now_utc(),
        publisher=PUBLISHER,
        licence=LICENCE,
        notes="OCDS compiled releases (JSON Lines, gzip) via the OCP Data Registry.",
    )
    save_manifest_entry(MANIFEST, entry)
    return entry


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", default=DEFAULT_YEAR, help="year file to fetch, or 'full'")
    args = parser.parse_args()
    entry = fetch(args.year)
    print(f"{entry.key}: {entry.bytes / 1e6:.1f} MB sha256={entry.sha256}")


if __name__ == "__main__":
    main()
