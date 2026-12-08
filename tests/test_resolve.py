"""Entity-resolution rules, including guards against over-merging distinct firms.

All names and tax IDs are synthetic.
"""

from __future__ import annotations

from tenderwatch.entities.resolve import (
    COMPANY,
    CONSORTIUM,
    FOREIGN,
    FOREIGN_NAME,
    PERSON,
    R1,
    R2,
    SAME_NAME,
    SIMILAR,
    Resolution,
    SupplierRec,
    kind_of,
    resolve,
)


def rec(id: int, identifier: str, kind: str, *names: str, scheme: str = "PY-RUC") -> SupplierRec:
    return SupplierRec(id=id, scheme=scheme, identifier=identifier, kind=kind, names=names)


def relations(res: Resolution) -> set[tuple[int, int, str]]:
    return {(r.a, r.b, r.relation) for r in res.relations}


MEMBERS_AB = frozenset({"80000001-1", "80000002-2"})
MEMBERS_CD = frozenset({"80000003-3", "80000004-4"})


def test_every_supplier_is_its_own_entity_by_default() -> None:
    res = resolve([rec(1, "80000001-1", COMPANY, "UNO S.A."), rec(2, "80000002-2", COMPANY)], {})
    assert res.assignments[1].entity_id == 1 and res.assignments[1].rule == R1
    assert res.assignments[2].entity_id == 2 and res.assignments[2].confidence == 1.0
    assert res.entity_kinds == {1: COMPANY, 2: COMPANY}


def test_provisional_consortium_merges_into_ruc_with_same_name_and_members() -> None:
    recs = [
        rec(1, "DNCP-000001", CONSORTIUM, "Consorcio Ficticio"),
        rec(2, "80000010-1", CONSORTIUM, "CONSORCIO FICTICIO"),
    ]
    members = {"DNCP-000001": MEMBERS_AB, "80000010-1": MEMBERS_AB}
    res = resolve(recs, members)
    assert res.merged(1, 2)
    assert res.assignments[1].rule == R2 and res.assignments[1].entity_id == 2
    assert res.assignments[1].confidence == 0.95
    assert set(res.entity_kinds) == {2}
    assert res.relations == []


# ------------------------------------------------------------------ over-merge guards


def test_same_name_consortia_with_different_members_stay_separate() -> None:
    recs = [
        rec(1, "DNCP-000001", CONSORTIUM, "Consorcio del Norte"),
        rec(2, "80000010-1", CONSORTIUM, "CONSORCIO DEL NORTE"),
    ]
    res = resolve(recs, {"DNCP-000001": MEMBERS_AB, "80000010-1": MEMBERS_CD})
    assert not res.merged(1, 2)
    assert relations(res) == {(1, 2, SAME_NAME)}
    assert "member sets differ" in (res.relations[0].evidence or "")


def test_same_name_consortia_with_unknown_members_stay_separate() -> None:
    recs = [
        rec(1, "DNCP-000001", CONSORTIUM, "Consorcio Sur"),
        rec(2, "80000010-1", CONSORTIUM, "Consorcio Sur"),
    ]
    assert not resolve(recs, {}).merged(1, 2)


def test_ambiguous_provisional_consortium_is_not_merged() -> None:
    recs = [
        rec(1, "DNCP-000001", CONSORTIUM, "Consorcio Sur"),
        rec(2, "80000010-1", CONSORTIUM, "Consorcio Sur"),
        rec(3, "80000011-2", CONSORTIUM, "Consorcio Sur"),
    ]
    members = {k: MEMBERS_AB for k in ("DNCP-000001", "80000010-1", "80000011-2")}
    res = resolve(recs, members)
    assert not res.merged(1, 2) and not res.merged(1, 3)


def test_two_ruc_consortia_are_never_merged_even_with_identical_members() -> None:
    recs = [
        rec(1, "80000010-1", CONSORTIUM, "Consorcio Sur"),
        rec(2, "80000011-2", CONSORTIUM, "Consorcio Sur"),
    ]
    res = resolve(recs, {"80000010-1": MEMBERS_AB, "80000011-2": MEMBERS_AB})
    assert not res.merged(1, 2)


def test_same_name_companies_with_different_tax_ids_stay_separate() -> None:
    recs = [
        rec(1, "80000001-1", COMPANY, "Ficticia S.A."),
        rec(2, "80000002-2", COMPANY, "FICTICIA SRL"),
    ]
    res = resolve(recs, {})
    assert not res.merged(1, 2)
    assert relations(res) == {(1, 2, SAME_NAME)}


def test_related_foreign_firms_stay_separate() -> None:
    recs = [
        rec(1, "gamma-ag", FOREIGN, "GAMMA AG", scheme="party-id"),
        rec(2, "gamma-international-ag", FOREIGN, "GAMMA INTERNATIONAL AG", scheme="party-id"),
        rec(3, "gamma-ag-2", FOREIGN, "Gamma AG", scheme="party-id"),
    ]
    res = resolve(recs, {})
    assert len(set(res.entity_kinds)) == 3
    assert relations(res) == {(1, 3, FOREIGN_NAME)}  # exact name only; not 1-2 or 2-3


def test_natural_persons_with_identical_names_are_never_merged_or_related() -> None:
    recs = [
        rec(1, "1111111-1", PERSON, "NOMBRE FICTICIO APELLIDO"),
        rec(2, "2222222-2", PERSON, "NOMBRE FICTICIO APELLIDO"),
        rec(3, "80000001-1", COMPANY, "Nombre Ficticio Apellido S.A."),
    ]
    res = resolve(recs, {})
    assert not res.merged(1, 2) and not res.merged(1, 3)
    assert res.relations == []


def test_similar_company_names_become_a_relation_not_a_merge() -> None:
    recs = [
        rec(1, "80000001-1", COMPANY, "Constructora Ficticia del Este S.A."),
        rec(2, "80000002-2", COMPANY, "Constructora Ficticia Este S.R.L."),
        rec(3, "80000003-3", COMPANY, "Constructora Otra Cosa S.A."),
    ]
    res = resolve(recs, {})
    assert not res.merged(1, 2)
    assert relations(res) == {(1, 2, SIMILAR)}
    assert (res.relations[0].score or 0) >= 92


def test_single_token_names_are_not_fuzzy_related() -> None:
    recs = [
        rec(1, "80000001-1", COMPANY, "Servicios S.A."),
        rec(2, "80000002-2", COMPANY, "Servicios Generales Ficticios S.A."),
    ]
    assert resolve(recs, {}).relations == []


def test_resolution_is_deterministic_regardless_of_input_order() -> None:
    recs = [
        rec(3, "80000002-2", COMPANY, "Ficticia S.A."),
        rec(1, "DNCP-000001", CONSORTIUM, "Consorcio Ficticio"),
        rec(2, "80000010-1", CONSORTIUM, "Consorcio Ficticio"),
        rec(4, "80000003-3", COMPANY, "Ficticia SRL"),
    ]
    members = {"DNCP-000001": MEMBERS_AB, "80000010-1": MEMBERS_AB}
    a, b = resolve(recs, members), resolve(list(reversed(recs)), members)
    assert a.assignments == b.assignments and a.relations == b.relations


def test_co_insurance_groupings_are_treated_like_consortia() -> None:
    def company(legal_entity_type: str) -> str:
        return kind_of(
            scheme="PY-RUC",
            is_natural_person=False,
            is_consortium=False,
            legal_entity_type=legal_entity_type,
        )

    assert company("Coaseguro") == CONSORTIUM
    assert company("S.A.") == COMPANY
    assert kind_of(scheme="party-id", is_natural_person=False, is_consortium=False) == FOREIGN
    assert kind_of(scheme="PY-RUC", is_natural_person=True, is_consortium=False) == PERSON
