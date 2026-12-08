"""Console display rules: supplier labels, title redaction and cursors (synthetic names only)."""

from __future__ import annotations

import pytest

from tenderwatch.api import cursor
from tenderwatch.api.display import WITHHELD, TitleRedactor, entity_label

SALT = "test-salt"


@pytest.fixture(autouse=True)
def _salt(monkeypatch: pytest.MonkeyPatch) -> None:
    from tenderwatch.settings import get_settings

    monkeypatch.setattr(get_settings(), "mask_salt", SALT)


def test_labels_show_tax_id_for_firms_and_masks_for_persons_and_foreign() -> None:
    assert entity_label("company", "80000001-1", is_natural_person=False) == "company:80000001-1"
    assert entity_label("consortium", "80000909-1", is_natural_person=False).endswith("80000909-1")
    person = entity_label("person", "1234567-8", is_natural_person=True)
    assert person.startswith("person:PF-") and "1234567" not in person
    # a person flagged on the supplier row is masked even if the entity kind says company
    assert entity_label("company", "1234567-8", is_natural_person=True).startswith("person:PF-")
    foreign = entity_label("foreign", "empresa-ficticia-sa", is_natural_person=False)
    assert foreign.startswith("foreign:FX-") and "ficticia" not in foreign
    assert entity_label("foreign", "empresa-ficticia-sa", is_natural_person=False) == foreign


NAMES = ["PERSONA FICTICIA UNO", "José Ñandú Ejemplo", "ANA", "AB CD"]


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Servicios de PERSONA FICTICIA UNO para obras", f"Servicios de {WITHHELD} para obras"),
        ("servicios de persona  ficticia uno", f"servicios de {WITHHELD}"),
        ("Pago a JOSE NANDU EJEMPLO.", f"Pago a {WITHHELD}."),
        ("Compra de PERSONA FICTICIA UNOS", "Compra de PERSONA FICTICIA UNOS"),  # no partial word
        ("Compra de insumos para ANA", "Compra de insumos para ANA"),  # one word: not matched
        ("Honorarios Sr. Juan Ficticio", f"Honorarios Sr. {WITHHELD}"),
        ("HONORARIOS DRA. MARIA FICTICIA PEREZ", f"HONORARIOS DRA. {WITHHELD}"),
        ("Asesoría Lic Pedro Ficticio", f"Asesoría Lic {WITHHELD}"),
        ("Adquisición de cubiertas", "Adquisición de cubiertas"),
        (None, None),
    ],
)
def test_title_redaction(title: str | None, expected: str | None) -> None:
    assert TitleRedactor(NAMES)(title) == expected


def test_redactor_skips_short_and_single_word_names() -> None:
    assert TitleRedactor(NAMES).n_names == 2
    assert TitleRedactor([])("Sin nombres") == "Sin nombres"


def test_cursor_round_trip_and_rejects_garbage() -> None:
    c = cursor.encode(73.25, "ocds-x-1")
    assert cursor.decode(c) == (73.25, "ocds-x-1")
    assert cursor.decode(cursor.encode(4, 17)) == (4.0, 17)
    for bad in ("", "!!!", "e30", cursor.encode(1, 2)[:-3] + "zz", "eyJzIjp0cnVlLCJrIjoxfQ"):
        with pytest.raises(cursor.BadCursor):
            cursor.decode(bad)
