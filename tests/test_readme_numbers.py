"""The README's numbers come from eval/reports/results.json, never from typing (ADR 0013)."""

from __future__ import annotations

import json

from scripts.readme_numbers import README, RESULTS, current_block, render


def test_readme_numbers_block_matches_results() -> None:
    block = render(json.loads(RESULTS.read_text(encoding="utf-8")))
    assert current_block(README.read_text(encoding="utf-8")) == block, "run make readme-numbers"


def test_block_reports_the_negative_headline_plainly() -> None:
    block = render(json.loads(RESULTS.read_text(encoding="utf-8")))
    assert "did not rank later-debarred suppliers above chance" in block
    assert "**not** beat chance" in block
