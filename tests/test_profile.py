from typing import Any

from eval.data.profile_dncp import profile_records, render
from eval.groundtruth.coverage import collect


def _party(pid: str, roles: list[str], detail: str) -> dict[str, Any]:
    return {
        "id": f"PY-RUC-{pid}",
        "identifier": {"scheme": "PY-RUC", "id": pid},
        "roles": roles,
        "details": {"legalEntityTypeDetail": detail},
    }


RECORDS: list[dict[str, Any]] = [
    {
        "ocid": "ocds-test-1",
        "compiledRelease": {
            "ocid": "ocds-test-1",
            "buyer": {"id": "B1"},
            "tender": {
                "status": "complete",
                "datePublished": "2024-03-01T10:00:00-03:00",
                "procurementMethod": "open",
                "numberOfTenderers": 1,
                "value": {"amount": 100, "currency": "PYG"},
                "tenderers": [{"id": "PY-RUC-80000001-1"}],
            },
            "parties": [
                _party("80000001-1", ["tenderer", "supplier"], "S.A."),
            ],
            "awards": [{"status": "active", "suppliers": [{"id": "PY-RUC-80000001-1"}]}],
            "complaints": [{"id": "c1"}],
        },
    },
    {
        "ocid": "ocds-test-2",
        "compiledRelease": {
            "ocid": "ocds-test-2",
            "buyer": {"id": "B2"},
            "tender": {
                "status": "cancelled",
                "datePublished": "2023-12-31T10:00:00-03:00",
                "procurementMethod": "open",
                "numberOfTenderers": 2,
                "tenderers": [{"id": "PY-RUC-1234567-8"}, {"id": "PY-RUC-80000001-1"}],
            },
            "parties": [
                _party("1234567-8", ["tenderer"], "Persona Física - Bienes y Servicios"),
                _party("80000001-1", ["tenderer"], "S.A."),
            ],
        },
    },
]


def test_profile_counts() -> None:
    p = profile_records(RECORDS)
    assert p.records == 2
    assert (p.first_published, p.last_published) == ("2023-12-31", "2024-03-01")
    assert p.status == {"complete": 1, "cancelled": 1}
    assert p.buyers == {"B1", "B2"}
    assert p.natural_person_ids == {"PY-RUC-1234567-8"}
    assert p.complete_with_count == 1 and p.complete_single_bidder == 1
    assert p.field_present["complaints[]"] == 1
    assert p.field_present["tender.value.amount (estimate)"] == 1


def test_render_is_deterministic() -> None:
    source = {"key": "k", "url": "u", "sha256": "s", "licence": "l", "publisher": "p"}
    assert render(profile_records(RECORDS), source) == render(profile_records(RECORDS), source)


def test_collect_maps_winners_by_ruc() -> None:
    sp = collect(RECORDS)
    assert sp.tenderers == {"80000001-1", "1234567-8"}
    assert sp.winners == {"80000001-1"}
    assert sp.natural_persons == {"1234567-8"}
    assert sp.tender_winners == {"ocds-test-1": {"80000001-1"}}
    assert (sp.cancelled, sp.with_complaints) == (1, 1)
