from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tenderwatch.adapters import ocds_file
from tenderwatch.api.app import create_app
from tests.releases import release


class FakeAdapter:
    key = "dncp-ocds-test"

    def verify(self) -> None:
        return None

    def iter_releases(self):  # type: ignore[no-untyped-def]
        time.sleep(0.3)  # long enough for a concurrent POST to see it running
        return iter([release("ocds-test-0001"), release("ocds-test-0002")])


@pytest.fixture
def client(db: Engine, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    def fake_adapter_for(key: str, root: Path) -> FakeAdapter:
        if key != FakeAdapter.key:
            raise KeyError(key)
        return FakeAdapter()

    monkeypatch.setattr("tenderwatch.api.app.adapter_for", fake_adapter_for)
    assert ocds_file  # real module stays importable
    return TestClient(create_app(db))


def wait(client: TestClient, job_id: int) -> dict[str, object]:
    for _ in range(100):
        job = client.get(f"/ingest/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed"):
            return dict(job)
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_ingest_job_over_http(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    r = client.post("/ingest/jobs", json={"source_key": "dncp-ocds-test"})
    assert r.status_code == 202
    assert client.post("/ingest/jobs", json={"source_key": "dncp-ocds-test"}).status_code == 409
    job = wait(client, r.json()["id"])
    assert (job["status"], job["inserted"]) == ("succeeded", 2)
    assert client.get("/stats").json()["processes"] == 2
    again = wait(
        client, client.post("/ingest/jobs", json={"source_key": "dncp-ocds-test"}).json()["id"]
    )
    assert again["unchanged"] == 2
    assert [j["id"] for j in client.get("/ingest/jobs").json()] == [again["id"], job["id"]]


def test_unknown_source_and_job(client: TestClient) -> None:
    assert client.post("/ingest/jobs", json={"source_key": "nope"}).status_code == 404
    assert client.get("/ingest/jobs/999").status_code == 404


def test_console_is_served_with_spa_fallback(db: Engine, tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    client = TestClient(create_app(db, console_dist=tmp_path))
    assert "id=root" in client.get("/").text
    assert "id=root" in client.get("/tenders/ocds-x-1").text  # client-side route
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/v1/nope").status_code == 404  # API paths never fall back
    assert client.get("/health").json() == {"status": "ok"}
    assert "[project]" not in client.get("/%2e%2e/pyproject.toml").text
