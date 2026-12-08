from decimal import Decimal

import pytest

from tenderwatch.normalise.dncp import SupplierKey, content_hash, key_from_party_id, normalise
from tests.releases import release


def test_normalise_maps_tables() -> None:
    b = normalise(release())
    assert b.ocid == "ocds-test-0001"
    assert b.buyer_id == "DNCP-SICP-CODE-1"
    assert b.tender is not None and b.tender.value_amount == Decimal("1000000")
    assert b.tender.number_of_tenderers == 3
    assert [lot.lot_id for lot in b.lots] == ["L1"]
    assert [a.award_id for a in b.awards] == ["A1"]
    assert b.awards[0].suppliers == [SupplierKey("PY-RUC", "80000001-1")]
    assert b.contracts[0].amendments_count == 1
    assert b.contracts[0].amendments_amount == Decimal("50000")
    assert b.complaints[0].last_event_type == "Escrito de Protesta"


def test_supplier_flags_and_keys() -> None:
    b = normalise(release())
    person = b.suppliers[SupplierKey("PY-RUC", "1234567-8")]
    assert person.is_natural_person and not person.is_consortium
    assert b.suppliers[SupplierKey("PY-RUC", "80000009-9")].is_consortium
    # buyers are not suppliers
    assert all(k.scheme == "PY-RUC" for k in b.suppliers)


def test_reference_missing_from_parties_resolves_to_tax_id() -> None:
    b = normalise(release())
    missing = SupplierKey("PY-RUC", "5555555-5")
    assert missing in b.tenderers
    assert b.suppliers[missing].name is None


def test_key_from_party_id() -> None:
    assert key_from_party_id("PY-RUC-80000001-1") == SupplierKey("PY-RUC", "80000001-1")
    assert key_from_party_id("trafigura-pte") == SupplierKey("party-id", "trafigura-pte")
    assert key_from_party_id("PY-RUC-") == SupplierKey("party-id", "PY-RUC-")


def test_optional_blocks_missing() -> None:
    r = release()
    for key in ("bids", "awards", "contracts", "complaints"):
        r.pop(key)
    b = normalise(r)
    assert (b.bids, b.awards, b.contracts, b.complaints) == ([], [], [], [])


def test_multi_supplier_award_and_duplicate_ids() -> None:
    r = release(
        awards=[
            {"id": "A1", "suppliers": [{"id": "PY-RUC-80000001-1"}, {"id": "PY-RUC-80000009-9"}]},
            {"id": "A1", "suppliers": [{"id": "PY-RUC-80000001-1"}]},  # duplicate id ignored
        ]
    )
    b = normalise(r)
    assert len(b.awards) == 1 and len(b.awards[0].suppliers) == 2


def test_wrapped_release_and_missing_ocid() -> None:
    assert normalise({"compiledRelease": release()}).ocid == "ocds-test-0001"
    with pytest.raises(ValueError, match="ocid"):
        normalise({"tender": {}})


def test_content_hash_ignores_key_order() -> None:
    a = {"ocid": "x", "tender": {"a": 1, "b": 2}}
    b = {"tender": {"b": 2, "a": 1}, "ocid": "x"}
    assert content_hash(a) == content_hash(b)
    assert content_hash(a) != content_hash({"ocid": "x", "tender": {"a": 1, "b": 3}})
