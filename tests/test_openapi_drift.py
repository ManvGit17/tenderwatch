"""The committed OpenAPI schema (the console's type source) matches the app."""

from __future__ import annotations

from scripts.export_openapi import OUT, schema_text


def test_committed_openapi_matches_the_app() -> None:
    assert OUT.read_text(encoding="utf-8") == schema_text(), "run `make console-types`"
