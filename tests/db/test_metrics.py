"""Prometheus metrics (ADR 0013): route-template labels only, local callers only."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tenderwatch.api.app import create_app
from tenderwatch.api.metrics import step_seconds
from tenderwatch.privacy import IDENTIFIER_PATTERN
from tests.db.test_live_review import _token, live  # noqa: F401  (fixture)


def _labels(body: str) -> set[str]:
    return set(re.findall(r'route="([^"]*)"', body))


def test_review_token_is_never_a_label(live: TestClient) -> None:  # noqa: F811
    _, token = _token(live)
    assert live.get(f"/v1/review/{token}").status_code == 200
    assert live.get("/v1/review/not.a.token").status_code == 404
    body = live.get("/metrics").text
    assert token not in body
    assert "not.a.token" not in body
    assert "/v1/review/{token}" in _labels(body)
    assert all(not IDENTIFIER_PATTERN.search(lbl) for lbl in _labels(body))
    for line in body.splitlines():
        if line.startswith("tw_live_cards{"):
            assert re.fullmatch(r'tw_live_cards\{status="(pending|sent|baseline)"\} [\d.e+]+', line)
    assert "tw_live_last_job_status" in body
    assert "tw_db_up 1.0" in body


def test_metrics_refuses_non_local_callers(db: Engine) -> None:
    app = create_app(db, env="eval")
    assert TestClient(app).get("/metrics").status_code == 200
    outside = TestClient(app, client=("8.8.8.8", 50000))
    assert outside.get("/metrics").status_code == 403
    assert TestClient(app, client=("172.18.0.5", 50000)).get("/metrics").status_code == 200


def test_unmatched_paths_share_one_label(db: Engine) -> None:
    c = TestClient(create_app(db, env="eval"))
    c.get("/v1/nothing/PY-RUC-80012345-6")
    body = c.get("/metrics").text
    assert "PY-RUC" not in body
    assert "/metrics" not in _labels(body)


def test_step_seconds_folds_source_keys_into_their_step() -> None:
    counts = '{"ingest:a": {"seconds": 1.5}, "ingest:b": {"seconds": 2}, "cards": {"new": 3}}'
    assert step_seconds(counts) == {"ingest": 3.5}
    assert step_seconds("not json") == {}
    assert step_seconds(None) == {}


def test_console_pages_share_one_label(db: Engine, tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<title>console</title>", encoding="utf-8")
    c = TestClient(create_app(db, console_dist=tmp_path, env="eval"))
    assert c.get("/tenders/ocds-03ad3f-000001-1").status_code == 200
    labels = _labels(c.get("/metrics").text)
    assert "console" in labels
    assert not any("ocds-" in lbl or "{path" in lbl for lbl in labels)
