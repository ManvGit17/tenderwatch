"""Live pipeline end to end on synthetic data (ADR 0012).

Seed with the planted ring, freeze its model, mark every high-tier tender as seen; then a fake
registry publishes a new file. The job must download it once, ingest it, rescore with the frozen
model, and card only tenders that newly reached the high tier. A second check with unchanged
headers must do nothing.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import Engine, text

from tenderwatch.datasets import load_manifest
from tenderwatch.entities.resolve import rebuild as resolve
from tenderwatch.flags.run import rebuild as flags
from tenderwatch.graph.run import rebuild as graph
from tenderwatch.ingest.loader import load_releases
from tenderwatch.live import pipeline as pl
from tenderwatch.score.run import fingerprint, freeze, rebuild
from tests.db.test_graph_ring import (
    CONSORTIUM,
    COVER,
    MEMBER,
    OTHER_MEMBER,
    RING,
    _market,
    _process,
)

URL = "https://registry.example.test/2025.jsonl.gz"
MEMBERS = {CONSORTIUM: frozenset({MEMBER, OTHER_MEMBER})}


class FakeRegistry:
    """HEAD and download for one file; counts calls."""

    def __init__(self, releases: list[dict[str, Any]], etag: str) -> None:
        self.releases, self.etag = releases, etag
        self.heads = self.downloads = 0

    def __enter__(self) -> FakeRegistry:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def head(self, url: str) -> httpx.Response:
        self.heads += 1
        return httpx.Response(200, headers={"ETag": self.etag, "Last-Modified": "Thu, 20 Aug"})

    def stream_to_file(self, url: str, dest: Path) -> tuple[str, int]:
        import hashlib

        self.downloads += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        body = "".join(json.dumps(r) + "\n" for r in self.releases).encode()
        data = gzip.compress(body, mtime=0)
        dest.write_bytes(data)
        return hashlib.sha256(data).hexdigest(), len(data)


NEW_G05 = {f"ocds-test-ring-{300 + i}" for i in range(3)}


def _new_release() -> list[dict[str, Any]]:
    # The ring keeps winning (27 processes), and a consortium bids against its own member three
    # more times (G05, high under the frozen cut-offs).
    ring = [
        _process(200 + i, "DNCP-SICP-CODE-RING", [*RING, COVER], RING[i % 4]) for i in range(27)
    ]
    g05 = [
        _process(300 + i, "DNCP-SICP-CODE-OTHER", [CONSORTIUM, MEMBER], CONSORTIUM)
        for i in range(3)
    ]
    return ring + g05


def _seed(db: Engine) -> Any:
    load_releases(db, _market(), source_key="test-live-seed")
    resolve(db, MEMBERS)
    flags(db)
    graph(db)
    rebuild(db, "rules")
    with db.connect() as conn:
        model = freeze(conn)
    rebuild(db, "live", model)
    return model


def _cards(db: Engine) -> dict[str, str]:
    with db.connect() as conn:
        rows = conn.execute(text("select ocid, status from review_cards"))
        return {str(o): str(s) for o, s in rows}


def test_a_new_release_is_ingested_rescored_and_only_new_high_tenders_are_carded(
    db: Engine, tmp_path: Path
) -> None:
    model = _seed(db)
    baseline = pl.mark_seen(db)
    assert baseline >= 1
    seen = set(_cards(db))
    weights_fp = fingerprint(db)["score_weights"]

    reg = FakeRegistry(_new_release(), etag='"v1"')
    kw: dict[str, Any] = {
        "client_factory": lambda: reg,
        "sources": {"dncp-ocds-2025": URL},
        "data_dir": tmp_path / "live",
        "manifest": tmp_path / "live-manifest.json",
        "frozen": model,
        "members": MEMBERS,
    }
    jid = pl.create_job(db, "check")
    pl.run_job(db, jid, **kw)
    info = pl.job(db, jid)
    assert info is not None and info["status"] == "done", info
    assert info["counts"]["ingest:dncp-ocds-2025"]["inserted"] == 30
    assert reg.downloads == 1
    entry = load_manifest(tmp_path / "live-manifest.json")["dncp-ocds-2025"]
    assert entry.licence == "CC-BY-4.0" and entry.url == URL

    cards = _cards(db)
    with db.connect() as conn:
        rows = conn.execute(text("select ocid from tender_scores where tier = 'high'"))
        high = {str(o) for (o,) in rows}
    pending = {o for o, s in cards.items() if s == "pending"}
    assert pending >= NEW_G05
    assert pending == high - seen
    assert {o for o, s in cards.items() if s == "baseline"} == seen
    assert fingerprint(db)["score_weights"] == weights_fp  # frozen weights, not refitted

    # Unchanged headers: one HEAD, no download, no new cards.
    jid2 = pl.create_job(db, "check")
    pl.run_job(db, jid2, **kw)
    info2 = pl.job(db, jid2)
    assert info2 is not None and info2["status"] == "done"
    assert "ingest:dncp-ocds-2025" not in info2["counts"]
    assert reg.downloads == 1 and reg.heads == 2
    assert _cards(db) == cards


def test_one_job_at_a_time_and_failures_are_recorded(db: Engine, tmp_path: Path) -> None:
    import pytest

    jid = pl.create_job(db, "check")
    with pytest.raises(pl.JobRunning):
        pl.create_job(db, "check")

    class Broken(FakeRegistry):
        def head(self, url: str) -> httpx.Response:
            raise httpx.ConnectError("registry unreachable")

    pl.run_job(
        db,
        jid,
        client_factory=lambda: Broken([], "x"),
        sources={"dncp-ocds-2025": URL},
        data_dir=tmp_path,
        manifest=tmp_path / "m.json",
    )
    info = pl.job(db, jid)
    assert info is not None and info["status"] == "failed" and info["step"] == "check"
    assert "registry unreachable" in (info["error"] or "")
    assert pl.create_job(db, "check") > jid  # the failed job no longer blocks


def test_unknown_kinds_and_unwatched_years_are_refused(db: Engine) -> None:
    import pytest

    with pytest.raises(ValueError):
        pl.create_job(db, "drop-everything")
    from tenderwatch.live.sources import key_for_year

    with pytest.raises(KeyError):
        key_for_year(1999)


def test_new_headers_with_the_same_bytes_are_not_ingested_but_a_backfill_is(
    db: Engine, tmp_path: Path
) -> None:
    from tenderwatch.live import sources as src

    reg = FakeRegistry(_new_release(), etag='"v1"')
    kw: dict[str, Any] = {
        "sources": {"dncp-ocds-2025": URL},
        "manifest": tmp_path / "m.json",
    }
    first = src.check(db, reg, tmp_path, **kw)
    assert [f.key for f in first] == ["dncp-ocds-2025"]
    src.mark_ingested(db, "dncp-ocds-2025")

    reg.etag = '"v2"'  # re-published, same bytes
    assert src.check(db, reg, tmp_path, **kw) == []
    assert reg.downloads == 2
    assert src.check(db, reg, tmp_path, **kw) == []  # headers now recorded: no download
    assert reg.downloads == 2

    forced = src.check(db, reg, tmp_path, force=frozenset({"dncp-ocds-2025"}), **kw)
    assert [f.key for f in forced] == ["dncp-ocds-2025"] and reg.downloads == 3
