from __future__ import annotations

import pytest

from tenderwatch.entities.names import block_key, normalise_name


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Construcciones Ñandutí S.A.", "CONSTRUCCIONES NANDUTI"),
        ("CONSTRUCCIONES NANDUTI SA", "CONSTRUCCIONES NANDUTI"),
        ("Construcciones Ñandutí S. A.", "CONSTRUCCIONES NANDUTI"),
        ("Ejemplo Comercial S.A.E.C.A.", "EJEMPLO COMERCIAL"),
        ("Ejemplo Comercial Sociedad Anónima", "EJEMPLO COMERCIAL"),
        ("Servicios Ficticios S.R.L.", "SERVICIOS FICTICIOS"),
        ("Alfa & Beta Ltda.", "ALFA Y BETA"),
        ("Gamma Trading AG", "GAMMA TRADING"),
        ("  consorcio   del  norte  ", "CONSORCIO DEL NORTE"),
    ],
)
def test_normalise_name(raw: str, expected: str) -> None:
    assert normalise_name(raw) == expected


def test_consorcio_is_kept_so_consortium_and_company_differ() -> None:
    assert normalise_name("Consorcio Ficticio") != normalise_name("Ficticio S.A.")


def test_a_bare_legal_form_is_not_stripped_to_nothing() -> None:
    assert normalise_name("S.A.") == "SA"


def test_block_key_skips_stopwords_and_consorcio() -> None:
    assert block_key("Consorcio del Sur") == "SUR"
    assert block_key("La Constructora Ficticia S.A.") == "CONSTRUCTORA"
    assert block_key("S.A.") == "SA"
