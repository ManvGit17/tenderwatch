"""Daily watch and digest on the live API (ADR 0012): synthetic sanctions page, synthetic ring."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tenderwatch.live import pipeline as pl
from tenderwatch.privacy import IDENTIFIER_PATTERN
from tests.db.test_graph_ring import RING
from tests.db.test_live_review import live  # noqa: F401 - fixture

PAGE = (Path(__file__).parents[1] / "fixtures" / "sanctions_page.html").read_text(encoding="utf-8")


class FakeSanctions:
    """Newest first: page 1 holds three debarments (one of a ring firm), later pages repeat."""

    def __init__(self) -> None:
        self.pages: list[int] = []

    def __enter__(self) -> FakeSanctions:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        assert params and params["tipo_sancion"] == "INHA"
        self.pages.append(int(params["page"]))
        return httpx.Response(200, text=PAGE.replace("80000002-2", RING[0]))


def _watch(db: Engine, reg: FakeSanctions) -> dict[str, Any]:
    jid = pl.create_job(db, "watch")
    pl.run_job(db, jid, client_factory=lambda: reg)
    info = pl.job(db, jid)
    assert info is not None and info["status"] == "done", info
    return dict(info["counts"]["watch"])


def test_watch_stops_at_a_seen_page_matches_by_ruc_and_digests_once(
    live: TestClient,  # noqa: F811
    db: Engine,
) -> None:
    reg = FakeSanctions()
    first = _watch(db, reg)
    assert first["new"] == 3 and first["matched"] == 1 and reg.pages == [1, 2]
    again = _watch(db, reg)
    assert again["new"] == 0 and reg.pages == [1, 2, 1]

    page = live.get("/v1/watch/debarments").json()
    assert len(page["items"]) == 1 and RING[0] in page["items"][0]["label"]
    assert "public administrative record" in page["caveat"]
    assert "FICTICIA" not in str(page)

    d = live.post("/live/digest").json()
    assert d["debarments_matched"] == 1 and d["new_high"] >= 3 and d["waiting"] == d["new_high"]
    body = d["text"]
    ocids = re.findall(r"ocds-test-ring-\d+", body)
    assert len(ocids) == 5
    stripped = body
    for o in ocids:
        stripped = stripped.replace(o, "")
    assert not IDENTIFIER_PATTERN.search(stripped) and RING[0] not in body
    assert "EMPRESA" not in body and "/watch" in body

    d2 = live.post("/live/digest").json()
    assert d2["new_high"] == 0 and d2["debarments_matched"] == 0


def test_the_watch_never_touches_the_eval_sanctions_file(live: TestClient, db: Engine) -> None:  # noqa: F811
    from eval.groundtruth.dncp_sanctions import OUT

    before = OUT.stat().st_mtime if OUT.exists() else None
    _watch(db, FakeSanctions())
    assert (OUT.stat().st_mtime if OUT.exists() else None) == before
    with db.connect() as conn:
        assert conn.execute(text("select count(*) from sanction_watch")).scalar() == 3
