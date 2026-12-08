from __future__ import annotations

from pathlib import Path

import pytest

from tenderwatch.datasets import ManifestEntry, save_manifest_entry, sha256_file
from tenderwatch.entities import consortia
from tenderwatch.entities.consortia import MembershipRow, write_csv
from tenderwatch.entities.resolve import load_members


@pytest.fixture
def files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    out, manifest = tmp_path / "members.csv", tmp_path / "manifest.json"
    monkeypatch.setattr(consortia, "OUT", out)
    monkeypatch.setattr(consortia, "MANIFEST", manifest)
    return out, manifest


def _record(out: Path, manifest: Path) -> None:
    save_manifest_entry(
        manifest,
        ManifestEntry(
            key=consortia.MANIFEST_KEY,
            url="https://example.invalid",
            local_path="members.csv",
            sha256=sha256_file(out),
            bytes=out.stat().st_size,
            retrieved_at="2026-01-01T00:00:00+00:00",
            publisher="test",
            licence="test",
        ),
    )


def test_self_rows_are_dropped_and_self_only_pages_count_as_unknown(
    files: tuple[Path, Path],
) -> None:
    out, manifest = files
    write_csv(
        [
            MembershipRow("80000010-1", "found", "80000010-1"),
            MembershipRow("80000010-1", "found", "80000001-1"),
            MembershipRow("80000010-1", "found", "80000002-2"),
            MembershipRow("80000011-2", "found", "80000011-2"),
            MembershipRow("80000012-3", "no_members", ""),
        ],
        out,
    )
    _record(out, manifest)
    assert load_members() == {"80000010-1": frozenset({"80000001-1", "80000002-2"})}


def test_a_file_that_does_not_match_its_manifest_is_refused(files: tuple[Path, Path]) -> None:
    out, manifest = files
    write_csv([MembershipRow("80000010-1", "found", "80000001-1")], out)
    _record(out, manifest)
    out.write_text(out.read_text(encoding="utf-8") + "80000010-1,found,80000009-9\n", "utf-8")
    with pytest.raises(SystemExit):
        load_members()
