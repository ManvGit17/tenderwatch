"""Count how often the console's title redaction fires on the loaded data (ADR 0011).

Prints aggregate counts only: titles scanned, titles changed by a known natural-person supplier
name, titles changed by the honorific rule. No title or name is printed.
"""

from __future__ import annotations

from sqlalchemy import text

from tenderwatch.api.console import _person_names
from tenderwatch.api.display import HONORIFIC_NAME, TitleRedactor
from tenderwatch.db import get_engine


def main() -> int:
    with get_engine().connect() as conn:
        names = _person_names(conn)
        titles = [str(t) for (t,) in conn.execute(text("select title from tenders")) if t]
    by_name = TitleRedactor(names)
    plain = TitleRedactor([])
    n_name = sum(1 for t in titles if by_name(t) != plain(t))
    n_hon = sum(1 for t in titles if HONORIFIC_NAME.search(t))
    print(
        f"titles {len(titles):,}; natural-person names usable {by_name.n_names:,} "
        f"(of {len(set(names)):,}); changed by a known name {n_name:,}; "
        f"changed by the honorific rule {n_hon:,}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
