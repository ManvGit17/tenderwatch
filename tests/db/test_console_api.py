"""Console API (`/v1`) on the synthetic ring: pagination, detail, staleness, graph, privacy.

Synthetic data only. One natural-person bidder ("PERSONA FICTICIA DEMO") appears in one title, so
the redaction and masking are checked against a real response.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tenderwatch.api.app import create_app
from tenderwatch.api.display import WITHHELD
from tenderwatch.entities.resolve import rebuild as resolve
from tenderwatch.explain.run import TEMPLATE_MODEL, explain_units, supplier_units, tender_units
from tenderwatch.explain.store import best_explanation
from tenderwatch.explain.template import build_template
from tenderwatch.explain.validate import validate
from tenderwatch.flags.run import fingerprint as flags_fp
from tenderwatch.flags.run import rebuild as flags
from tenderwatch.graph.run import fingerprint as graph_fp
from tenderwatch.graph.run import rebuild as graph
from tenderwatch.ingest.loader import load_releases
from tenderwatch.score.run import fingerprint as score_fp
from tenderwatch.score.run import rebuild as score
from tenderwatch.settings import get_settings
from tests.db.test_graph_ring import (
    CONSORTIUM,
    COVER,
    MEMBER,
    OTHER_MEMBER,
    OUTSIDERS,
    RING,
    _market,
    _process,
)

PERSON_RUC = "4400123-5"
PERSON_NAME = "PERSONA FICTICIA DEMO"
PERSON_OCID = "ocds-test-ring-100"


def _releases() -> list[dict[str, Any]]:
    out = _market()
    r = _process(100, "DNCP-SICP-CODE-OTHER", [PERSON_RUC, OUTSIDERS[0]], PERSON_RUC)
    r["tender"]["title"] = f"Servicios de {PERSON_NAME} para la entidad"
    r["awards"][0]["id"] = "100-persona-ficticia-demo-1"  # DNCP award ids embed names
    for p in r["parties"]:
        if p["id"] == f"PY-RUC-{PERSON_RUC}":
            p["name"] = p["identifier"]["legalName"] = PERSON_NAME
            p["details"]["legalEntityTypeDetail"] = "Persona Física - Bienes y Servicios"
    return [*out, r]


@pytest.fixture
def client(db: Engine, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(get_settings(), "mask_salt", "test-salt")
    load_releases(db, _releases(), source_key="test-console")
    resolve(db, {CONSORTIUM: frozenset({MEMBER, OTHER_MEMBER})})
    flags(db)
    graph(db)
    score(db, "rules")
    with db.connect() as conn:
        units = tender_units(conn) + supplier_units(conn)
    explain_units(db, units, None, TEMPLATE_MODEL, "template v1")
    return TestClient(create_app(db))


def _fps(db: Engine) -> dict[str, Any]:
    return {"flags": flags_fp(db), **graph_fp(db), **score_fp(db)}


def _walk(c: TestClient, path: str, limit: int, **params: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cur = None
    for _ in range(1000):
        q = {**params, "limit": limit, **({"cursor": cur} if cur else {})}
        r = c.get(path, params=q)
        assert r.status_code == 200, r.text
        body = r.json()
        assert len(body["items"]) <= min(limit, 100)
        items += body["items"]
        cur = body["next_cursor"]
        if cur is None:
            return items
    raise AssertionError("pagination did not end")


def _eid(db: Engine, ruc: str) -> int:
    with db.connect() as conn:
        return int(
            conn.execute(
                text(
                    "select es.entity_id from entity_suppliers es join suppliers s "
                    "on s.id = es.supplier_id where s.identifier = :r"
                ),
                {"r": ruc},
            ).scalar_one()
        )


def test_keyset_pagination_returns_every_unit_once_in_order(db: Engine, client: TestClient) -> None:
    with db.connect() as conn:
        tenders = [
            str(o)
            for (o,) in conn.execute(
                text("select ocid from tender_scores order by coalesce(rule_score, -1) desc, ocid")
            )
        ]
        sups = [
            int(e)
            for (e,) in conn.execute(
                text(
                    "select entity_id from entity_scores where basis = 'wins' "
                    "order by coalesce(rule_score, -1) desc, entity_id"
                )
            )
        ]
    assert len(tenders) > 40 and len(sups) > 4
    for limit in (1, 3, 7, 25, 1000):
        assert [t["ocid"] for t in _walk(client, "/v1/tenders", limit)] == tenders
        assert [s["entity_id"] for s in _walk(client, "/v1/suppliers", limit)] == sups
        buyers = _walk(client, "/v1/buyers", limit)
        assert sorted(b["id"] for b in buyers) == sorted({b["id"] for b in buyers})
        assert [b["high_tier_tenders"] for b in buyers] == sorted(
            (b["high_tier_tenders"] for b in buyers), reverse=True
        )
    ring = _walk(client, "/v1/tenders", 5, buyer_id="DNCP-SICP-CODE-RING")
    assert len(ring) == 40
    won = _walk(client, "/v1/tenders", 4, supplier_id=_eid(db, RING[0]))
    assert len(won) == 10
    high = _walk(client, "/v1/tenders", 4, tier="high")
    assert high and all(t["tier"] == "high" and t["explanation"] for t in high)
    assert client.get("/v1/buyers", params={"q": "ficticia"}).json()["items"]
    assert not client.get("/v1/buyers", params={"q": "%"}).json()["items"]
    for bad in ("garbage", "e30", "eyJzIjoxfQ"):
        assert client.get("/v1/tenders", params={"cursor": bad}).status_code == 400
        assert client.get("/v1/suppliers", params={"cursor": bad}).status_code == 400
    assert len(client.get("/v1/tenders", params={"limit": 1000}).json()["items"]) <= 100


def test_tender_detail_has_all_flags_bidders_and_a_valid_explanation(
    db: Engine, client: TestClient
) -> None:
    high = client.get("/v1/tenders", params={"tier": "high", "limit": 1}).json()["items"][0]
    d = client.get(f"/v1/tenders/{high['ocid']}").json()
    assert len(d["flags"]) == 13
    assert {f["status"] for f in d["flags"]} <= {"fired", "clear", "not evaluable"}
    assert sum(f["status"] == "fired" for f in d["flags"]) == d["n_fired"]
    assert d["bidders"] and any(b["won"] for b in d["bidders"]) and d["awards"]
    exp = d["explanation"]
    assert exp["source"] == "template" and exp["caveat"].startswith("These are risk indicators")
    ids = {e["id"] for e in exp["evidence"]}
    cites = exp["summary_cites"] + [c for p in exp["points"] for c in p["cites"]]
    assert cites and all(c["id"] in ids for c in cites)
    fired = {f["flag"] for f in d["flags"] if f["status"] == "fired"}
    assert {i["cite"]["flag"] for i in exp["innocent"]} == fired
    with db.connect() as conn:
        served = best_explanation(conn, "tender", high["ocid"])
    assert served is not None and not validate(served.explanation.model_dump(), served.packet)[1]


def test_stale_or_invalid_rows_are_never_served(db: Engine, client: TestClient) -> None:
    ocid = client.get("/v1/tenders", params={"tier": "high", "limit": 1}).json()["items"][0]["ocid"]
    with db.connect() as conn:
        packet = tender_units(conn, ocid=ocid)[0].packet
    good = build_template(packet).model_dump()
    good["summary"] = good["summary"].replace("These are", "These may be")
    bad = {**good, "summary": "The supplier is guilty of fraud."}

    def put(model: str, evidence_hash: str, output: dict[str, Any]) -> None:
        with db.begin() as conn:
            conn.execute(
                text(
                    "insert into explanations (unit_kind, unit_id, model, prompt_hash, "
                    "evidence_hash, status, attempts, output_json) values "
                    "('tender', :u, :m, 'p', :h, 'validated', 1, :o)"
                ),
                {"u": ocid, "m": model, "h": evidence_hash, "o": json.dumps(output)},
            )

    put("fake/stale@1", "0" * 16, good)
    d = client.get(f"/v1/tenders/{ocid}").json()["explanation"]
    assert d["source"] == "template" and d["stale_rows_ignored"] == 1

    put("fake/bad@1", packet.evidence_hash, bad)
    d = client.get(f"/v1/tenders/{ocid}").json()["explanation"]
    assert d["source"] == "template" and "guilty" not in json.dumps(d)

    put("fake/good@1", packet.evidence_hash, good)
    d = client.get(f"/v1/tenders/{ocid}").json()["explanation"]
    assert d["source"] == "model" and d["model"] == "fake/good@1"
    assert d["summary"] == good["summary"]


def test_ego_graph_is_bounded_and_marks_the_consistent_loser(
    db: Engine, client: TestClient
) -> None:
    ring0, cover = _eid(db, RING[0]), _eid(db, COVER)
    for e in (ring0, cover):
        g = client.get(f"/v1/suppliers/{e}/graph").json()
        ids = {n["id"] for n in g["nodes"]}
        assert len(g["nodes"]) <= 41 and len(ids) == len(g["nodes"])
        assert all(x["source"] in ids and x["target"] in ids for x in g["edges"])
        assert {n["type"] for n in g["nodes"]} == {"focus", "buyer", "cobidder"}
        assert "not evidence of coordination" in g["caption"]
    g = client.get(f"/v1/suppliers/{ring0}/graph").json()
    assert any(x["consistent_loser"] == f"e{cover}" for x in g["edges"])
    assert next(n for n in g["nodes"] if n["type"] == "focus")["rotation_member"]
    d = client.get(f"/v1/suppliers/{cover}").json()
    assert d["graph"]["loser_pairs"] >= 1 and d["tenders_link"].endswith(f"={cover}")


def test_no_name_or_person_tax_id_leaves_the_api_and_nothing_is_written(
    db: Engine, client: TestClient
) -> None:
    before = _fps(db)
    bodies = [client.get("/v1/meta").text, client.get("/openapi.json").text]
    for path in ("/v1/buyers", "/v1/tenders", "/v1/suppliers"):
        r = client.get(path, params={"limit": 100})
        bodies.append(r.text)
    for t in _walk(client, "/v1/tenders", 100):
        bodies.append(client.get(f"/v1/tenders/{t['ocid']}").text)
    with db.connect() as conn:
        entities = [int(e) for (e,) in conn.execute(text("select id from entities"))]
    for e in entities:
        for path in (f"/v1/suppliers/{e}", f"/v1/suppliers/{e}/graph"):
            r = client.get(path)
            assert r.status_code in (200, 404)
            bodies.append(r.text)
    blob = "\n".join(bodies)
    assert "EMPRESA" not in blob.upper()
    assert PERSON_NAME not in blob.upper() and "FICTICIA" not in blob.upper().replace(
        "ENTIDAD FICTICIA", ""
    )
    assert PERSON_RUC not in blob and PERSON_RUC.split("-")[0] not in blob
    assert "person:PF-" in blob
    assert "anomaly" not in blob.lower() and "probabilit" not in blob.lower()
    title = client.get(f"/v1/tenders/{PERSON_OCID}").json()["title"]
    assert title == f"Servicios de {WITHHELD} para la entidad"
    assert _fps(db) == before


def test_unknown_units_are_404(client: TestClient) -> None:
    assert client.get("/v1/tenders/ocds-nope").status_code == 404
    assert client.get("/v1/suppliers/999999").status_code == 404
    assert client.get("/v1/suppliers/999999/graph").status_code == 404
    meta = client.get("/v1/meta").json()
    assert meta["label"].startswith("Risk indicators") and len(meta["flags"]) == 13
