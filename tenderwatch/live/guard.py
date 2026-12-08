"""Refuse to run live code against anything but the live database (ADR 0012).

The evaluated database and its ten fingerprints must never change, so every live entry point calls
`require_live(engine)` before it writes: the database name must end in `_live` and differ from the
one `DATABASE_URL` names.
"""

from __future__ import annotations

from sqlalchemy import Engine
from sqlalchemy.engine import make_url

from tenderwatch.settings import get_settings

SUFFIX = "_live"


class NotLiveDatabase(RuntimeError):
    pass


def check_url(url: str, eval_url: str) -> None:
    name = make_url(url).database or ""
    eval_name = make_url(eval_url).database or ""
    if not name.endswith(SUFFIX):
        raise NotLiveDatabase(f"live code needs a database ending in {SUFFIX!r}, not {name!r}")
    if name == eval_name:
        raise NotLiveDatabase("the live database must not be the evaluated database")


def require_live(engine: Engine) -> None:
    check_url(engine.url.render_as_string(hide_password=True), get_settings().database_url)
