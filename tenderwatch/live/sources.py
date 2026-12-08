"""Watch the OCP Data Registry for new DNCP release files and fetch them politely (ADR 0012).

Each run sends one HEAD per watched file. A file is downloaded only when its ETag or Last-Modified
changed, or when it has never been ingested. Every download is hashed and recorded in
`eval/data/live-manifest.json` (URL, sha256, bytes, licence), never in the eval manifest, and the
file itself goes to `data/live/` (git-ignored). A file whose bytes did not change is not ingested
again.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx
from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.postgresql import insert

from tenderwatch.datasets import ManifestEntry, now_utc, save_manifest_entry
from tenderwatch.model.tables import LiveSource
from tenderwatch.settings import ROOT

REGISTRY = "https://data.open-contracting.org/en/publication/63/download?name={year}.jsonl.gz"
WATCHED: dict[str, str] = {f"dncp-ocds-{y}": REGISTRY.format(year=y) for y in (2025, 2026)}
LIVE_MANIFEST = ROOT / "eval" / "data" / "live-manifest.json"
PUBLISHER = "Dirección Nacional de Contrataciones Públicas (DNCP), Paraguay"
LICENCE = "CC-BY-4.0"


class Fetcher(Protocol):
    def head(self, url: str) -> httpx.Response: ...
    def stream_to_file(self, url: str, dest: Path) -> tuple[str, int]: ...


@dataclass(frozen=True)
class Fetched:
    """A downloaded file whose bytes are new: to be ingested."""

    key: str
    path: Path
    sha256: str
    bytes: int


def key_for_year(year: int) -> str:
    key = f"dncp-ocds-{year}"
    if key not in WATCHED:
        raise KeyError(f"year {year} is not watched; watched: {sorted(WATCHED)}")
    return key


def check(
    engine: Engine,
    client: Fetcher,
    data_dir: Path,
    *,
    sources: Mapping[str, str] = WATCHED,
    force: frozenset[str] = frozenset(),
    manifest: Path = LIVE_MANIFEST,
) -> list[Fetched]:
    """HEAD every watched file; download the changed ones; return those with new bytes.

    `force` names keys to re-download and re-ingest even if nothing changed (manual backfill).
    """
    out: list[Fetched] = []
    for key, url in sources.items():
        head = client.head(url)
        etag = head.headers.get("etag")
        modified = head.headers.get("last-modified")
        now = datetime.now(UTC)
        with engine.begin() as conn:
            prev = conn.execute(select(LiveSource.__table__).where(LiveSource.key == key)).first()
            conn.execute(
                insert(LiveSource)
                .values(key=key, url=url, checked_at=now)
                .on_conflict_do_update(index_elements=["key"], set_={"url": url, "checked_at": now})
            )
        unchanged = (
            prev is not None
            and prev.ingested_at is not None
            and prev.etag == etag
            and prev.last_modified == modified
        )
        if unchanged and key not in force:
            continue
        dest = data_dir / f"{key}.jsonl.gz"
        sha, size = client.stream_to_file(url, dest)
        with engine.begin() as conn:
            conn.execute(
                update(LiveSource)
                .where(LiveSource.key == key)
                .values(etag=etag, last_modified=modified)
            )
        same_bytes = prev is not None and prev.ingested_at is not None and prev.sha256 == sha
        if same_bytes and key not in force:
            continue  # only the headers changed
        save_manifest_entry(
            manifest,
            ManifestEntry(
                key=key,
                url=url,
                local_path=_rel(dest),
                sha256=sha,
                bytes=size,
                retrieved_at=now_utc(),
                publisher=PUBLISHER,
                licence=LICENCE,
                notes="Live pipeline download (ADR 0012); OCDS compiled releases via the OCP "
                "Data Registry. Not part of the evaluated snapshot.",
            ),
        )
        with engine.begin() as conn:
            conn.execute(
                update(LiveSource)
                .where(LiveSource.key == key)
                .values(sha256=sha, bytes=size, local_path=_rel(dest), ingested_at=None)
            )
        out.append(Fetched(key, dest, sha, size))
    return out


def mark_ingested(engine: Engine, key: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(LiveSource).where(LiveSource.key == key).values(ingested_at=datetime.now(UTC))
        )


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()
