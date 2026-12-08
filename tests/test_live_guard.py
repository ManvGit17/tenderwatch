"""The live code refuses any database but the live one (ADR 0012)."""

from __future__ import annotations

import pytest

from tenderwatch.live.guard import NotLiveDatabase, check_url

EVAL = "postgresql+psycopg://u:p@127.0.0.1:5433/tenderwatch"


@pytest.mark.parametrize(
    "url",
    [
        EVAL,
        "postgresql+psycopg://u:p@127.0.0.1:5433/tenderwatch_test",
        "postgresql+psycopg://u:p@127.0.0.1:5433/tenderwatch_live_backup",
    ],
)
def test_refuses_non_live_databases(url: str) -> None:
    with pytest.raises(NotLiveDatabase):
        check_url(url, EVAL)


def test_accepts_the_live_database_and_refuses_it_as_eval() -> None:
    check_url("postgresql+psycopg://u:p@postgres:5432/tenderwatch_live", EVAL)
    with pytest.raises(NotLiveDatabase):
        check_url(
            "postgresql+psycopg://u:p@postgres:5432/x_live",
            "postgresql+psycopg://u:p@127.0.0.1:5433/x_live",
        )
