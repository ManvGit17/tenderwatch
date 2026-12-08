"""Download DNCP's open-data complaints ("protestas-denuncias") archive for one year.

Source: https://www.contrataciones.gov.py/datos/protestas-denuncias (CC BY 4.0).
The OCDS feed already carries `complaints[]` per process; this archive is kept as a cross-check
and records who filed each complaint, which the feed's summary fields do not always show.
"""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

from tenderwatch.datasets import ManifestEntry, PoliteClient, now_utc, save_manifest_entry

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "eval" / "data" / "manifest.json"
RAW_DIR = ROOT / "data" / "raw"
URL = "https://www.contrataciones.gov.py/images/opendata-v3/final/ocds/{year}/com-masivo.zip"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", default="2024")
    args = parser.parse_args()
    url = URL.format(year=args.year)
    dest = RAW_DIR / f"dncp-complaints-{args.year}.zip"
    with PoliteClient(timeout=300.0) as client:
        sha, size = client.stream_to_file(url, dest)
    with zipfile.ZipFile(dest) as zf:
        members = [f"{i.filename} ({i.file_size // 1024} KB)" for i in zf.infolist()]
    save_manifest_entry(
        MANIFEST,
        ManifestEntry(
            key=f"dncp-complaints-{args.year}",
            url=url,
            local_path=dest.relative_to(ROOT).as_posix(),
            sha256=sha,
            bytes=size,
            retrieved_at=now_utc(),
            publisher="Dirección Nacional de Contrataciones Públicas (DNCP), Paraguay",
            licence="CC-BY-4.0",
            notes="Complaints (protestas-denuncias) CSV archive. Members: " + ", ".join(members),
        ),
    )
    print(f"dncp-complaints-{args.year}: {size / 1e6:.1f} MB; {len(members)} files")
    for member in members:
        print("  ", member)


if __name__ == "__main__":
    main()
