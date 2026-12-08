"""Review cards and links on the live API (ADR 0012), on the synthetic ring plus a new release."""

from __future__ import annotations

import html
import re
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tenderwatch.api.app import create_app
from tenderwatch.api.console import LABEL
from tenderwatch.live import cards as cd
from tenderwatch.live import pipeline as pl
from tenderwatch.privacy import IDENTIFIER_PATTERN
from tenderwatch.settings import get_settings
from tests.db.test_live_pipeline import MEMBERS, URL, FakeRegistry, _new_release, _seed

SECRET = "test-review-secret-0123456789"


@pytest.fixture
def live(db: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    s = get_settings()
    monkeypatch.setattr(s, "review_secret", SECRET)
    monkeypatch.setattr(s, "review_cards_per_run", 2)
    monkeypatch.setattr(s, "mask_salt", "test-salt")
    model = _seed(db)
    pl.mark_seen(db)
    jid = pl.create_job(db, "check")
    pl.run_job(
        db,
        jid,
        client_factory=lambda: FakeRegistry(_new_release(), '"v1"'),
        sources={"dncp-ocds-2025": URL},
        data_dir=tmp_path,
        manifest=tmp_path / "m.json",
        frozen=model,
        members=MEMBERS,
    )
    assert (pl.job(db, jid) or {}).get("status") == "done"
    return TestClient(create_app(db, console_dist=tmp_path / "none", env="live"))


def _pending(db: Engine) -> list[tuple[int, str]]:
    with db.connect() as conn:
        rows = conn.execute(text("select id, ocid from review_cards where status = 'pending'"))
        return [(int(i), str(o)) for i, o in rows]


def _token(c: TestClient) -> tuple[int, str]:
    item = c.get("/live/cards/pending").json()["items"][0]
    m = re.search(r"/review/([\w.-]+)\"", item["text"])
    assert m
    return int(item["id"]), m.group(1)


def test_pending_cards_are_capped_tender_only_and_link_to_a_review(
    live: TestClient, db: Engine
) -> None:
    n = len(_pending(db))
    assert n > 2
    body = live.get("/live/cards/pending?limit=50").json()
    assert len(body["items"]) == 2 and body["waiting"] == n - 2
    with db.connect() as conn:
        names = cd.supplier_names(conn)
        data = {d.id: d for d in cd.load(conn, [i["id"] for i in body["items"]])}
        top = conn.execute(
            text(
                "select id from review_cards where status = 'pending' "
                "order by rule_score desc nulls last, ocid limit 2"
            )
        ).scalars()
        assert [i["id"] for i in body["items"]] == list(top)
    for item in body["items"]:
        t = item["text"]
        assert item["variant"] == "full"
        assert html.escape(LABEL) in t and "/review/" in t
        assert not IDENTIFIER_PATTERN.search(t.replace(item["ocid"], ""))
        assert "EMPRESA" not in t and "PY-RUC" not in t
        assert not cd.problems(t, data[item["id"]], names)


@pytest.mark.parametrize(
    "title", ["Provision de EMPRESA 80000909-1", "Lavado de vehiculos oficiales"]
)
def test_a_title_that_trips_the_validator_is_left_off_the_card(
    live: TestClient, db: Engine, title: str
) -> None:
    with db.begin() as conn:
        conn.execute(text("update tenders set title = :t"), {"t": title})
    for item in live.get("/live/cards/pending").json()["items"]:
        assert item["variant"] == "no_title"
        assert cd.TITLE_WITHHELD in html.unescape(item["text"])
        assert "80000909" not in item["text"] and "Lavado" not in item["text"]


def test_tokens_are_signed_and_expire() -> None:
    t = cd.make_token(7, SECRET, 14)
    assert cd.read_token(t, SECRET) == 7
    assert cd.read_token(t, "another-secret-0123456789") is None
    card, exp, sig = t.split(".")
    assert cd.read_token(f"8.{exp}.{sig}", SECRET) is None
    assert cd.read_token(f"{card}.{int(exp) + 1}.{sig}", SECRET) is None
    old = cd.make_token(7, SECRET, 14, now=time.time() - 15 * 86400)
    assert cd.read_token(old, SECRET) is None
    assert cd.read_token("../../etc", SECRET) is None
    with pytest.raises(RuntimeError):
        cd.make_token(7, "", 14)


def _reviews(db: Engine) -> list[Any]:
    with db.connect() as conn:
        return list(conn.execute(text("select card_id, decision, note from reviews")))


def test_get_changes_nothing_and_post_records_then_overwrites(live: TestClient, db: Engine) -> None:
    card_id, token = _token(live)
    r = live.get(f"/v1/review/{token}")
    assert r.status_code == 200
    page = r.json()
    assert page["label"] == LABEL and page["decision"] is None
    assert set(page["choices"]) == {"closer_look", "not_concern", "unsure"}
    assert "not about whether anyone did anything wrong" in page["question"]
    assert "EMPRESA" not in r.text and not IDENTIFIER_PATTERN.search(
        r.text.replace(page["ocid"], "")
    )
    assert _reviews(db) == []

    r = live.post(f"/v1/review/{token}", json={"decision": "closer_look", "note": " odd timing "})
    assert r.status_code == 200 and r.json()["decision"] == "closer_look"
    r = live.post(f"/v1/review/{token}", json={"decision": "unsure"})
    assert r.json()["decision"] == "unsure" and r.json()["decided_at"]
    assert [tuple(x) for x in _reviews(db)] == [(card_id, "unsure", None)]

    assert live.post(f"/v1/review/{token}", json={"decision": "guilty"}).status_code == 422
    long = {"decision": "unsure", "note": "x" * 501}
    assert live.post(f"/v1/review/{token}", json=long).status_code == 422


def test_bad_tokens_and_baseline_cards_are_404(live: TestClient, db: Engine) -> None:
    _, token = _token(live)
    card, exp, _sig = token.split(".")
    for bad in (f"{card}.{exp}.{'A' * 32}", "1.2.3", cd.make_token(999_999, SECRET, 14)):
        assert live.get(f"/v1/review/{bad}").status_code == 404
        assert live.post(f"/v1/review/{bad}", json={"decision": "unsure"}).status_code == 404
    with db.connect() as conn:
        baseline = conn.execute(
            text("select id from review_cards where status='baseline'")
        ).scalar()
    assert baseline is not None
    assert live.get(f"/v1/review/{cd.make_token(int(baseline), SECRET, 14)}").status_code == 404
    assert _reviews(db) == []


def test_marking_sent_moves_a_card_out_of_the_queue(live: TestClient, db: Engine) -> None:
    first = live.get("/live/cards/pending").json()["items"]
    for item in first:
        assert live.post(f"/live/cards/{item['id']}/sent").status_code == 200
        assert live.post(f"/live/cards/{item['id']}/sent").status_code == 404
    nxt = live.get("/live/cards/pending").json()["items"]
    assert not {i["id"] for i in first} & {i["id"] for i in nxt}
    with db.connect() as conn:
        assert conn.execute(
            text("select count(*) from review_cards where status='sent' and expires_at > now()")
        ).scalar() == len(first)


def test_live_meta_and_job_validation(live: TestClient) -> None:
    meta = live.get("/v1/meta").json()
    assert meta["environment"] == "live" and "frozen 2024 model" in meta["dataset"]
    assert live.post("/live/jobs", json={"kind": "backfill"}).status_code == 422
    assert live.post("/live/jobs", json={"kind": "seed"}).status_code == 422
    assert live.get("/live/jobs/424242").status_code == 404
    assert "/live/jobs" not in live.get("/openapi.json").json()["paths"]


def test_the_eval_api_has_no_live_or_review_routes(db: Engine, tmp_path: Path) -> None:
    c = TestClient(create_app(db, console_dist=tmp_path / "none", env="eval"))
    assert c.get("/live/cards/pending").status_code == 404
    assert c.get("/v1/review/1.2.3").status_code == 404
    assert c.get("/v1/meta").json()["environment"] == "eval"


def test_the_n8n_batch_is_the_capped_pending_list_with_the_chat_id(
    live: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "tw_telegram_chat_id", "-100000000001")
    batch = live.get("/live/cards/batch?limit=99").json()
    assert isinstance(batch, list) and len(batch) == 2
    assert {b["chat_id"] for b in batch} == {"-100000000001"}
    pending = live.get("/live/cards/pending").json()
    assert [b["id"] for b in batch] == [i["id"] for i in pending["items"]]
