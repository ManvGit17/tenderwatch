"""Daily watch: new DNCP debarments and the digest of new high-tier tenders (ADR 0012).

Debarments (INHA) are read from DNCP's public sanctions search, whose default order is newest
start date first (checked 2026-12-07). The watch reads page 1, 2, … at 1 request per second and
stops at the first page with nothing new, or after `MAX_PAGES`. What it finds goes to
`sanction_watch` only: never to `data/raw/dncp_sanctions.csv` (the eval ground truth), never to
weights or tiers. A debarment matches by RUC to a supplier, and through it to an entity in the
live graph.

The digest is tender-only, like the cards: counts, the top new high-tier tenders (ocid, redacted
title, buyer, score, indicators), the number of cards waiting, and how many new debarments match
a supplier in the graph, with a link to the local console's `/watch` page. No tax ID is in it.
"""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
from sqlalchemy import Engine, text

from tenderwatch.api.console import LABEL
from tenderwatch.live import cards as cd
from tenderwatch.sources.dncp_sanctions import SEARCH_URL, Sanction, parse_page

MAX_PAGES = 5
TOP = 5


class Getter(Protocol):
    def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response: ...


def key_of(s: Sanction) -> str:
    return s.sanction_id or f"{s.ruc}|{s.start_date}|{s.sanction_type}"


def fetch_debarments(engine: Engine, client: Getter, max_pages: int = MAX_PAGES) -> dict[str, Any]:
    pages = new = 0
    for page in range(1, max_pages + 1):
        params = {"tipo_sancion": "INHA", "incluir_no_vigentes": 1, "page": page}
        rows = parse_page(client.get(SEARCH_URL, params=params).text)
        pages += 1
        if not rows:
            break
        with engine.begin() as conn:
            added = 0
            for s in rows:
                added += conn.execute(
                    text(
                        "insert into sanction_watch (key, ruc, sanction_type, start_date, status) "
                        "values (:k, :r, :t, :d, :s) on conflict (key) do nothing"
                    ),
                    {
                        "k": key_of(s)[:200],
                        "r": s.ruc,
                        "t": "INHA",  # only debarments are requested
                        "d": s.start_date or None,
                        "s": s.status[:120] or None,
                    },
                ).rowcount
        new += added
        if not added:
            break
    return {"pages": pages, "new": new, "matched": match(engine)}


def match(engine: Engine) -> int:
    """(Re)match every watched debarment to the current live entities; returns matched count."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "update sanction_watch w set matched_entity_id = ("
                "select min(es.entity_id) from suppliers s "
                "join entity_suppliers es on es.supplier_id = s.id "
                "where s.identifier = w.ruc)"
            )
        )
        return int(
            conn.execute(
                text("select count(*) from sanction_watch where matched_entity_id is not null")
            ).scalar_one()
        )


def _last_digest(engine: Engine) -> datetime | None:
    with engine.connect() as conn:
        v = conn.execute(
            text("select max(finished_at) from pipeline_jobs where kind = 'digest'")
        ).scalar()
    return v if isinstance(v, datetime) else None


def digest(engine: Engine, console_url: str) -> dict[str, Any]:
    """Build the digest text and record it (marks the debarments it counted as digested)."""
    since = _last_digest(engine)
    now = datetime.now(UTC)
    since_arg = since or datetime(1970, 1, 1, tzinfo=UTC)
    with engine.connect() as conn:
        new_ids = [
            int(i)
            for (i,) in conn.execute(
                text(
                    "select id from review_cards where status <> 'baseline' and created_at > :s "
                    "order by rule_score desc nulls last, ocid"
                ),
                {"s": since_arg},
            )
        ]
        top = cd.load(conn, new_ids[:TOP])
        names = cd.supplier_names(conn) if top else []
        waiting = cd.counts(conn).get("pending", 0)
        debarred = int(
            conn.execute(
                text(
                    "select count(*) from sanction_watch where matched_entity_id is not null "
                    "and digested_at is null and coalesce(status, '') not ilike '%revocada%'"
                )
            ).scalar_one()
        )
    e = html.escape
    base = console_url.rstrip("/")
    lines = [f"<b>{e(LABEL)}</b>", "<b>TenderWatch daily digest</b>"]
    lines.append(
        f"New high-tier tenders since the last digest: {len(new_ids)}"
        + ("" if since else " (first digest)")
    )
    for d in top:
        t = cd.render(d, f"{base}/tenders/{d.ocid}")
        if cd.problems(t, d, names):
            t = cd.render(d, f"{base}/tenders/{d.ocid}", with_title=False)
        if cd.problems(t, d, names):
            t = cd.render(d, f"{base}/tenders/{d.ocid}", minimal=True)
        # one compact line per tender: drop the card's label and note lines
        body = [ln for ln in t.split("\n")[1:] if ln not in (e(cd.NOTE),)]
        lines.append("• " + " | ".join(body[:-1]))
    lines.append(f"Review cards waiting to be sent: {waiting}")
    lines.append(
        f"New debarments matching a supplier in the live graph: {debarred} "
        f'(<a href="{e(base)}/watch">open the watch page</a>; a debarment is a public '
        "administrative record and says nothing about any tender listed here)"
    )
    body_text = "\n".join(lines)
    with engine.begin() as conn:
        conn.execute(
            text(
                "update sanction_watch set digested_at = :now where matched_entity_id is not null "
                "and digested_at is null"
            ),
            {"now": now},
        )
        conn.execute(
            text(
                "insert into pipeline_jobs (kind, status, counts, started_at, finished_at, "
                "heartbeat_at) values ('digest', 'done', :c, :now, :now, :now)"
            ),
            {
                "c": json.dumps(
                    {"new_high": len(new_ids), "waiting": waiting, "debarments": debarred}
                ),
                "now": now,
            },
        )
    return {
        "text": body_text,
        "new_high": len(new_ids),
        "waiting": waiting,
        "debarments_matched": debarred,
    }
