from __future__ import annotations

from sqlalchemy import Engine, text

from tenderwatch.entities.resolve import R2, rebuild, table_fingerprint
from tenderwatch.ingest.loader import load_releases
from tests.releases import party, release


def _consortium_release() -> dict[str, object]:
    r = release("ocds-test-entities-1")
    r["parties"] = [
        *r["parties"],
        party("DNCP-000001", ["tenderer"], "CONSORCIO FICTICIO", "Consorcio"),
        party("80000010-1", ["tenderer"], "Consorcio Ficticio", "Consorcio"),
    ]
    r["tender"]["tenderers"] = [
        *r["tender"]["tenderers"],
        {"id": "PY-RUC-DNCP-000001"},
        {"id": "PY-RUC-80000010-1"},
    ]
    return r


def test_rebuild_merges_and_is_idempotent(engine: Engine) -> None:
    load_releases(engine, [_consortium_release()], source_key="test-entities")
    members = {
        "DNCP-000001": frozenset({"80000001-1", "80000002-2"}),
        "80000010-1": frozenset({"80000001-1", "80000002-2"}),
    }
    res = rebuild(engine, members)
    first = table_fingerprint(engine)
    rebuild(engine, members)
    assert table_fingerprint(engine) == first

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "select s.identifier, es.rule, es.entity_id = r.id as into_ruc "
                "from entity_suppliers es join suppliers s on s.id = es.supplier_id "
                "join suppliers r on r.identifier = '80000010-1' "
                "where s.identifier in ('DNCP-000001', '80000010-1') order by s.identifier"
            )
        ).all()
        n_suppliers = conn.execute(text("select count(*) from suppliers")).scalar_one()
        n_assigned = conn.execute(text("select count(*) from entity_suppliers")).scalar_one()
        members_linked = conn.execute(
            text("select count(member_supplier_id) from consortium_members")
        ).scalar_one()
    assert [tuple(r) for r in rows] == [
        ("80000010-1", "R1_tax_id", True),
        ("DNCP-000001", R2, True),
    ]
    assert n_assigned == n_suppliers == len(res.assignments)
    assert members_linked >= 2  # 80000001-1 is a supplier in the fixture, linked on both
