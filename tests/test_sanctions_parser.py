from pathlib import Path

from eval.groundtruth.coverage import label_sets
from eval.groundtruth.dncp_sanctions import Sanction, parse_page, parse_total, read_csv, write_csv

FIXTURE = Path(__file__).parent / "fixtures" / "sanctions_page.html"


def test_parse_total_reads_result_count() -> None:
    assert parse_total(FIXTURE.read_text(encoding="utf-8")) == 23


def test_parse_page_extracts_fields_without_names() -> None:
    rows = parse_page(FIXTURE.read_text(encoding="utf-8"))
    assert [r.ruc for r in rows] == ["80000001-1", "80000002-2", "80000003-3"]
    first, second, third = rows
    assert first.sanction_id == "AAA111="
    assert first.sanction_type == "Inhabilitacion"
    assert first.start_date == "2020-08-25"
    assert first.revoked
    assert first.resolutions == "INHABILITACION;RECONSIDERACION"
    assert not second.revoked and second.start_date == "2025-07-07"
    assert third.sanction_type == "Amonestacion" and third.start_date == "2010-03-04"
    assert third.sanction_id == ""
    # names never reach the stored record
    for row in rows:
        assert "FICTICIA" not in repr(row)


def test_parse_page_without_results_list() -> None:
    assert parse_page("<html><article>RUC</article></html>") == []


def test_csv_round_trip(tmp_path: Path) -> None:
    rows = parse_page(FIXTURE.read_text(encoding="utf-8"))
    path = tmp_path / "s.csv"
    write_csv(path, rows)
    assert sorted(read_csv(path), key=lambda s: s.ruc) == sorted(rows, key=lambda s: s.ruc)


def test_revoked_debarments_are_not_positive() -> None:
    rows = [
        Sanction("a", "1-1", "Inhabilitacion", "2020-01-01", "Inhabilitación Revocada", ""),
        Sanction("b", "2-2", "Inhabilitacion", "2025-01-01", "Inhabilitación creada", ""),
        Sanction("c", "3-3", "Inhabilitacion", "2019-01-01", "Inhabilitación Cumplida", ""),
        Sanction("", "4-4", "Amonestacion", "2010-01-01", "", ""),
    ]
    labels = label_sets(rows)
    assert labels["Debarment (not revoked), any date"] == {"2-2", "3-3"}
    assert labels["Debarment (not revoked), starting ≥ 2024-01-01"] == {"2-2"}
    assert labels["Debarment (not revoked), starting < 2024-01-01"] == {"3-3"}
    assert labels["Warning (amonestación), any date"] == {"4-4"}
    assert labels["Any sanction incl. revoked, any date"] == {"1-1", "2-2", "3-3", "4-4"}


def test_normalise_id_strips_encoding_and_stray_suffix() -> None:
    from eval.groundtruth.dncp_sanctions import normalise_id

    assert normalise_id("zKdVm9RbwuU%253D") == "zKdVm9RbwuU="
    assert normalise_id("zKdVm9RbwuU%253D%2560") == "zKdVm9RbwuU="
    assert normalise_id("xt6R%252BokNDAg%253D%252B") == "xt6R+okNDAg="


def test_dedupe_collapses_variant_ids_and_status_changes() -> None:
    from eval.groundtruth.dncp_sanctions import dedupe

    rows = [
        Sanction("abc%253D", "1-1", "Inhabilitacion", "2020-01-01", "Inhabilitado", ""),
        Sanction("abc%253D%2560", "1-1", "Inhabilitacion", "2020-01-01", "Cumplida", ""),
        Sanction("", "2-2", "Amonestacion", "2010-01-01", "", ""),
        Sanction("", "2-2", "Amonestacion", "2010-01-01", "", ""),
    ]
    assert len(dedupe(rows)) == 2
