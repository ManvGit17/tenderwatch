"""Synthetic OCDS releases shaped like DNCP's (no real names or tax IDs)."""

from __future__ import annotations

import copy
from typing import Any


def party(ruc: str, roles: list[str], name: str, detail: str = "S.A.") -> dict[str, Any]:
    return {
        "id": f"PY-RUC-{ruc}",
        "name": name,
        "identifier": {"scheme": "PY-RUC", "id": ruc, "legalName": name},
        "roles": roles,
        "details": {"legalEntityTypeDetail": detail},
    }


def release(ocid: str = "ocds-test-0001", **overrides: Any) -> dict[str, Any]:
    r: dict[str, Any] = {
        "ocid": ocid,
        "id": f"{ocid}-r1",
        "date": "2024-05-01T10:00:00-04:00",
        "tag": ["compiled"],
        "buyer": {"id": "DNCP-SICP-CODE-1", "name": "Municipalidad Ficticia"},
        "parties": [
            {"id": "DNCP-SICP-CODE-1", "name": "Municipalidad Ficticia", "roles": ["buyer"]},
            party("80000001-1", ["tenderer", "supplier"], "EMPRESA UNO S.A."),
            party(
                "1234567-8", ["tenderer"], "PERSONA FICTICIA", "Persona Física - Bienes y Servicios"
            ),
            party("80000009-9", ["tenderer"], "CONSORCIO FICTICIO", "Consorcio"),
        ],
        "tender": {
            "id": "T-1",
            "title": "Compra de insumos",
            "status": "complete",
            "procurementMethod": "open",
            "procurementMethodDetails": "Concurso de Ofertas",
            "mainProcurementCategory": "goods",
            "value": {"amount": 1000000, "currency": "PYG"},
            "datePublished": "2024-03-01T10:00:00-04:00",
            "tenderPeriod": {
                "startDate": "2024-03-01T10:00:00-04:00",
                "endDate": "2024-03-15T10:00:00-04:00",
            },
            "numberOfTenderers": 3,
            "tenderers": [
                {"id": "PY-RUC-80000001-1"},
                {"id": "PY-RUC-1234567-8"},
                {"id": "PY-RUC-80000009-9"},
                {"id": "PY-RUC-5555555-5"},  # referenced but absent from parties[]
            ],
            "lots": [
                {"id": "L1", "title": "Lote 1", "value": {"amount": 1000000, "currency": "PYG"}}
            ],
        },
        "bids": {
            "details": [
                {"id": "B1", "status": "valid", "tenderers": [{"id": "PY-RUC-80000001-1"}]},
            ]
        },
        "awards": [
            {
                "id": "A1",
                "status": "active",
                "date": "2024-04-01T10:00:00-04:00",
                "value": {"amount": 950000, "currency": "PYG"},
                "suppliers": [{"id": "PY-RUC-80000001-1"}],
            }
        ],
        "contracts": [
            {
                "id": "C1",
                "awardID": "A1",
                "status": "active",
                "value": {"amount": 950000, "currency": "PYG"},
                "amendments": [{"id": "M1", "amendsAmount": {"amount": 50000}}],
            }
        ],
        "complaints": [
            {"id": "Q1", "events": [{"type": "Escrito de Protesta", "status": "active"}]}
        ],
    }
    r.update(copy.deepcopy(overrides))
    return r
