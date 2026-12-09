"""Public docs never carry a supplier identifier (docs/ethics.md §1, tenderwatch/privacy.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tenderwatch.privacy import IDENTIFIER_PATTERN, write_reports

ROOT = Path(__file__).resolve().parents[1]


PUBLIC = sorted(
    [ROOT / "README.md", *(ROOT / "docs").rglob("*.md"), *(ROOT / "eval" / "reports").glob("*.md")]
)


@pytest.mark.parametrize("path", PUBLIC, ids=lambda p: p.name)
def test_public_doc_has_no_identifier(path: Path) -> None:
    hit = IDENTIFIER_PATTERN.search(path.read_text(encoding="utf-8"))
    assert hit is None, f"{path.name} contains {hit.group() if hit else ''}"


def test_pattern_catches_rucs_provisional_ids_and_masks() -> None:
    for text in ("80000001-1", "1234567-8", "DNCP-000123", "PF-0a1b2c3d"):
        assert IDENTIFIER_PATTERN.search(f"| {text} |")
    for text in ("2026-12-06", "sha256 9884f54dee5dd1dc", "10,786", "PF-…"):
        assert not IDENTIFIER_PATTERN.search(text)


def test_write_reports_refuses_an_identifier_in_the_public_version() -> None:
    with pytest.raises(ValueError):
        write_reports("never-written.md", "company:80000001-1", "private")
